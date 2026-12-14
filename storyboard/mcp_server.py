#!/usr/bin/env python3
"""Penguin Movie Studio for AI apps: an MCP server over the app's own web API.

Any app that speaks MCP, the Model Context Protocol (Claude Desktop, Claude Code, Cursor and others), can make movies
with Penguin Movie Studio through this one file. It is a thin layer over the web API the app already serves on this
computer (http://127.0.0.1:8777): every picture, video, song and voice still goes through the app's queue, one heavy
job at a time, exactly as when the buttons on the page are pressed.

It speaks MCP over its standard input and output, one JSON-RPC 2.0 message per line. It opens no network port of its
own and writes its notes to standard error only. Standard library only: it runs on the Python that runs the app.

Two settings, both optional (environment variables):
  STORYBOARD_URL    where the app answers (default http://127.0.0.1:8777, or that address with STORYBOARD_PORT)
  STORYBOARD_DATA   the app's data folder, used only to say where finished files are (default: data/ beside this file)

Safety:
  - It talks to the app only, never to ComfyUI or Ollama.
  - Before it starts heavy work it asks the app whether ComfyUI is busy with work that is not the app's own (a film
    kit, for example), looks for other programs at work (Blender rendering, a kit script from the demos, a second ComfyUI),
    reads the end of the app's ComfyUI log for a recent crash, and looks at this computer's memory. It refuses, with
    the reason, when any of them says that something else is at work.
    Work that only waits in the queue (paused, or night mode before the night) needs no check.
  - Nothing is deleted without confirm: true in the call. A deleted movie goes to the app's trash folder.

    python storyboard/mcp_server.py --self-test     tries the protocol without the app (the Windows check runs it)
"""
import base64
import io
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

SERVER = {"name": "penguin-movie-studio", "title": "Penguin Movie Studio", "version": "1.0.0"}
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")   # the MCP versions this server speaks, newest first
HERE = Path(__file__).resolve().parent
APP_URL = (os.environ.get("STORYBOARD_URL") or f"http://127.0.0.1:{os.environ.get('STORYBOARD_PORT') or 8777}").rstrip("/")
DATA = Path(os.environ.get("STORYBOARD_DATA") or HERE / "data").resolve()
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # straight to this computer, never via a proxy

# The choices the app knows (app.py). The app checks them too; these give a plainer answer and fill the tool lists.
KINDS = ("movie", "story", "book", "commercial", "music", "other")
SHAPES = ("wide", "tall", "square")
SECONDS = (1, 2, 3, 4, 5, 10, 15)
STARTS = ("picture", "previous", "text")
CAMERAS = ("auto", "still", "push", "pull", "pan_left", "pan_right", "tilt_up", "tilt_down", "track", "handheld",
           "crane_up", "crane_down", "orbit")
MUSIC_STYLES = ("film", "orchestra", "strings", "quartet", "piano", "chamber", "brass", "choir", "jazz", "rock", "pop",
                "electronic", "lofi", "latin", "folk", "world", "auto", "song")
LEVELS = ("quiet", "medium", "loud")
CAPTION_STYLES, CAPTION_SIZES, CAPTION_PLACES = ("clean", "box", "bold"), ("small", "medium", "large"), ("bottom", "top")
AUDIO_EXT = (".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".heic")
PICTURE_SIZES = {"small": 512, "medium": 768, "large": 1024}
CAST_TAG = "cast:"   # a line spoken in a character's own voice is "cast:<character id>" in the app
OTHERS_QUIET = 1800  # seconds: work of others in ComfyUI that ended more recently than this may be a film kit between clips
CRASH_QUIET = 1800   # seconds: after ComfyUI crashed, whatever made it crash may still be at work, and cannot be seen
CRASH_WORDS = ("Fatal Python error", "Segmentation fault", "Bus error", "Illegal instruction")
STARTED_WORDS = ("Starting server", "To see the GUI go to")   # what ComfyUI writes to its log when it starts
SONG_TOOLS = HERE.parent / "song-engine" / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
# For mcp_check.py only, which runs the app on a stand-in engine: what to take the memory pressure to be. Never set it
# in an AI app's settings: it would hide the real memory from the safety check.
TEST_MEMORY = os.environ.get("STORYBOARD_MCP_TEST_MEMORY", "").strip().lower()
# Also for mcp_check.py only: the programs to take as running ("pid command line" a line; empty for none), so its
# stand-in world does not depend on what else runs on the computer. Never set it in an AI app's settings either.
TEST_PROGRAMS = os.environ.get("STORYBOARD_MCP_TEST_PROGRAMS")

INSTRUCTIONS = """Penguin Movie Studio makes short films on this computer: pictures (Qwen-Image), videos (Wan 2.2 or \
LTX 2.5), music, sounds and narration, joined into one finished movie. All work goes through the app's queue, one job \
at a time. A picture takes a few minutes and a 5-second video 5 to 20 minutes or more, so a whole movie takes hours.

Start with studio_status. A usual way through: make_movie_from_idea (or create_movie, writing the shots yourself), \
get_movie to read the script, change_shot and change_character to improve it, make what="pictures", look_at_picture \
to check them, make what="videos", then make what="finished_movie" (or make what="everything" for all of it at once), \
and finished_movie to find the file. Tools that start work return at once: follow progress with studio_status.

Heavy work is refused while something else uses ComfyUI or the graphics chip (a film kit, Blender rendering, a \
second ComfyUI, or shortly after ComfyUI crashed) or while memory is under pressure: tell the user why and wait. Nothing is deleted without confirm=true, so ask the user first. \
Never set user_says_nothing_else_is_running unless the user has said so in this conversation."""


class ToolError(Exception):
    """A plain sentence for the AI and the person when a tool cannot do what was asked."""


class NotFound(ToolError):
    """The app answered 404."""


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def log(*a):
    print(datetime.now().strftime("%H:%M:%S"), "penguin-mcp:", *a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- talking to the app

def call_app(method, path, body=None, data=None, headers=None, timeout=60, raw=False):
    """One request to the app. JSON in and out unless `data` (bytes to send) or `raw` (bytes back) is given."""
    hdrs = {}
    if method == "POST":
        hdrs["X-Storyboard"] = "1"   # the app answers a POST only with this (another web site cannot send it)
        if data is None:
            data = json.dumps(body or {}).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        else:
            hdrs["Content-Type"] = "application/octet-stream"
    hdrs.update(headers or {})
    req = urllib.request.Request(APP_URL + path, data=data if method == "POST" else None, headers=hdrs, method=method)
    try:
        with OPENER.open(req, timeout=timeout) as r:
            payload = r.read()
            if raw:
                return payload, r.headers.get("Content-Type", "")
            return json.loads(payload.decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(text).get("error") or text
        except (ValueError, AttributeError):
            msg = text
        msg = str(msg).strip()[:800]
        if e.code == 403:
            raise ToolError("The app refused the request. It only answers on 127.0.0.1 or localhost: check STORYBOARD_URL.")
        if e.code == 404:
            raise NotFound(msg or "Not found.")
        raise ToolError(msg or f"The app answered with error {e.code}.")
    except TimeoutError:
        raise ToolError(f"The app did not answer within {timeout} seconds. It may be busy: try again in a minute.")
    except (urllib.error.URLError, OSError) as e:
        why = getattr(e, "reason", None) or e
        if isinstance(why, TimeoutError):
            raise ToolError(f"The app did not answer within {timeout} seconds. It may be busy: try again in a minute.")
        raise ToolError(f"Penguin Movie Studio is not answering at {APP_URL} ({why}). Ask the user to start the app "
                        "(Start Storyboard), then try again. This server never starts or stops the app itself.")


def get(path, **kw):
    return call_app("GET", path, **kw)


def post(path, body=None, **kw):
    return call_app("POST", path, body=body, **kw)


def state():
    return get("/api/state", timeout=30)


def upload(path, file, kinds, most, what, headers=None):
    """Send a file on this computer to the app (a picture, a song, a recording)."""
    f = Path(str(file or "")).expanduser()
    if not str(file or "").strip():
        raise ToolError(f"Give the full path of the {what} on this computer.")
    if not f.is_file():
        raise ToolError(f"There is no file at {f}. Give the full path of the {what} on this computer.")
    if f.suffix.lower() not in kinds:
        raise ToolError(f"Use a {what} file: " + ", ".join(kinds) + ".")
    size = f.stat().st_size
    if not size:
        raise ToolError(f"{f.name} is empty.")
    if size > most:
        raise ToolError(f"{f.name} is too big ({size / 1e6:.0f} MB, the most is {most / 1e6:.0f} MB).")
    head = {"X-Filename": urllib.parse.quote(f.name), **(headers or {})}
    return post(path, data=f.read_bytes(), headers=head, timeout=600)


def media_url(pid, name):
    return f"{APP_URL}/media/{pid}/{urllib.parse.quote(name)}" if name else None


def export_url(pid, name):
    return f"{APP_URL}/movie/{pid}/{urllib.parse.quote(name)}" if name else None


# ---------------------------------------------------------------- finding movies, shots and characters

def find_movie(st, ref):
    ref = str(ref or "").strip()
    if not ref:
        raise ToolError("Say which movie: its id (like p1a2b3c4d) or its name. list_movies shows them all.")
    movies = st.get("projects") or []
    for p in movies:
        if p["id"] == ref:
            return p
    low = ref.lower()
    same = [p for p in movies if (p.get("name") or "").strip().lower() == low]
    if len(same) == 1:
        return same[0]
    near = same or [p for p in movies if low in (p.get("name") or "").lower()]
    if len(near) == 1:
        return near[0]
    if near:
        raise ToolError(f"{len(near)} movies match {ref!r}: " + "; ".join(f"{p['id']} ({p.get('name')})" for p in near[:8])
                        + ". Use the id.")
    raise ToolError(f"There is no movie called {ref!r}. list_movies shows every movie with its id.")


def shot_of(p, ref):
    """(number, shot) for a shot number (1 = the first) or a shot id."""
    shots = p.get("shots") or []
    text = str(ref if ref is not None else "").strip().lstrip("#")
    if not text:
        raise ToolError("Say which shot: its number (1 is the first) or its id. get_movie lists them.")
    if re.fullmatch(r"\d+", text):
        n = int(text)
        if 1 <= n <= len(shots):
            return n, shots[n - 1]
        raise ToolError(f"{p.get('name')} has {len(shots)} shots, so there is no shot {n}.")
    for n, s in enumerate(shots, 1):
        if s["id"] == text:
            return n, s
    raise ToolError(f"There is no shot {text!r} in {p.get('name')}. Use a number from 1 to {len(shots)}, or a shot id.")


def character_of(p, ref, missing_ok=False):
    text = str(ref or "").strip()
    for c in p.get("cast") or []:
        if c.get("id") == text or (c.get("name") or "").strip().lower() == text.lower():
            return c
    if missing_ok:
        return None
    names = ", ".join(c.get("name") or "?" for c in p.get("cast") or []) or "none yet"
    raise ToolError(f"{p.get('name')} has no character called {text!r}. Its characters: {names}.")


def numbers(spec, count):
    """Shot numbers from "3", "2-6", "1,4,9", [1, 4] or "all"."""
    if spec in (None, "", "all"):
        return list(range(1, count + 1))
    items = spec if isinstance(spec, list) else re.split(r"[,\s]+", str(spec).strip())
    out = []
    for item in items:
        m = re.fullmatch(r"(\d+)\s*-\s*(\d+)", str(item).strip())
        if m:
            out += range(int(m.group(1)), int(m.group(2)) + 1)
        elif str(item).strip().isdigit():
            out.append(int(str(item).strip()))
        elif str(item).strip():
            raise ToolError(f"{item!r} is not a shot number. Use numbers like 3, 2-6 or 1,4,9.")
    return sorted({n for n in out if 1 <= n <= count})


# ---------------------------------------------------------------- plain words for times and jobs

def span(seconds):
    s = int(round(seconds or 0))
    if s < 60:
        return f"{s} s"
    m = round(s / 60)
    if m < 60:
        return f"about {m} min"
    h, m = divmod(m, 60)
    return f"about {h} h {m} min" if m else f"about {h} h"


def clock(ts):
    if not ts:
        return None
    t = datetime.fromtimestamp(ts)
    return t.strftime("%H:%M") if t.date() == datetime.now().date() else t.strftime("%a %d %b %H:%M")


def job_line(j):
    out = {"id": j["id"], "what": j.get("label"), "status": j["status"]}
    if j["status"] == "running":
        out["progress"] = f"{round(100 * float(j.get('progress') or 0))}%"
        if j.get("phase"):
            out["step"] = j["phase"]
        if j.get("remaining") is not None:
            out["time_left"] = span(j["remaining"])
    elif j["status"] == "waiting":
        out["takes"] = span(j.get("estimate"))
        if j.get("note"):
            out["note"] = j["note"]
    if j.get("error"):
        out["error"] = j["error"]
    return out


# ---------------------------------------------------------------- is it safe to start heavy work?

def _sysctl(name):
    try:
        return subprocess.run(["/usr/sbin/sysctl", "-n", name], capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def memory():
    """How this computer's memory is doing: {"pressure": normal|warning|critical|unknown, "text": ...}."""
    if TEST_MEMORY in ("normal", "warning", "critical"):   # mcp_check.py's stand-in world only
        return {"pressure": TEST_MEMORY, "text": f"pressure {TEST_MEMORY} (set by STORYBOARD_MCP_TEST_MEMORY for a test)"}
    out = {"pressure": "unknown"}
    try:
        if sys.platform == "darwin":
            # the kernel's own memory pressure: 1 normal, 2 warning, 4 critical (the film kits' memory guard reads it too)
            out["pressure"] = {"1": "normal", "2": "warning", "4": "critical"}.get(_sysctl("kern.memorystatus_vm_pressure_level"), "unknown")
            free = _sysctl("kern.memorystatus_level")
            if free.isdigit():
                out["free_percent"] = int(free)
            m = re.search(r"used = ([\d.]+)([KMG])", _sysctl("vm.swapusage"))
            if m:
                out["swap_used_gb"] = round(float(m.group(1)) / {"K": 1048576, "M": 1024, "G": 1}[m.group(2)], 1)
        elif os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "page_total", "page_avail", "virt_total",
                                                       "virt_avail", "ext_avail")]
            ms = Status()
            ms.dwLength = ctypes.sizeof(Status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
                load = int(ms.dwMemoryLoad)
                out["pressure"] = "critical" if load >= 97 else "warning" if load >= 90 else "normal"
                out["free_percent"] = 100 - load
        else:
            info = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                k, _, v = line.partition(":")
                info[k] = int(v.split()[0]) if v.split() else 0
            avail = info.get("MemAvailable", 0) / max(1, info.get("MemTotal", 1))
            out["pressure"] = "critical" if avail < 0.05 else "warning" if avail < 0.10 else "normal"
            out["free_percent"] = round(100 * avail)
            out["swap_used_gb"] = round((info.get("SwapTotal", 0) - info.get("SwapFree", 0)) / 1048576, 1)
    except Exception as e:
        log("could not read the memory:", e)
    words = [f"pressure {out['pressure']}"]
    if "free_percent" in out:
        words.append(f"{out['free_percent']}% free")
    if out.get("swap_used_gb") is not None:
        words.append(f"{out['swap_used_gb']} GB of swap in use")
    out["text"] = ", ".join(words)
    return out


def comfy_crash(path=None, now=None):
    """When the app's ComfyUI log (comfyui.log in its data folder) ends in a crash: {"ago": seconds since, "what": the
    crash's first line}. None when it does not, or when ComfyUI started again after it. A crash often means that
    something else was using ComfyUI or the graphics chip, and ComfyUI's memory of that work went with it."""
    f = Path(path) if path else DATA / "comfyui.log"
    try:
        info = f.stat()
        with open(f, "rb") as fh:
            fh.seek(max(0, info.st_size - 65536))
            tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    at = max(tail.rfind(w) for w in CRASH_WORDS)
    if at < 0 or max(tail.rfind(w) for w in STARTED_WORDS) > at:
        return None
    line = tail[tail.rfind("\n", 0, at) + 1:].splitlines()[0].strip()
    return {"ago": max(0.0, (now or time.time()) - info.st_mtime), "what": line[:120]}


_BLENDER = re.compile(r"(?:\S*[/\\])?blender(?:\.exe)?(?=\s|$)|.*?\.app/Contents/MacOS/Blender(?=\s|$)", re.I)
_SCRIPT = re.compile(r"(?:^|\s)(\S+\.(?:sh|py|command))(?=\s|$)")


def _program_lines():
    """"pid command line" for each program running now (on Windows "pid image name"); [] when it cannot be read."""
    if TEST_PROGRAMS is not None:
        return [line for line in TEST_PROGRAMS.splitlines() if line.strip()]
    try:
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace",
                                 timeout=15).stdout
            rows = []
            for line in out.splitlines():
                cells = [c.strip().strip('"') for c in line.split('","')]
                if len(cells) > 1 and cells[1].isdigit():
                    rows.append(f"{cells[1]} {cells[0]}")
            return rows
        out = subprocess.run(["ps", "axww", "-o", "pid=,args="], capture_output=True, text=True, errors="replace",
                             timeout=15).stdout
        return [line.strip() for line in out.splitlines() if line.strip()]
    except (OSError, subprocess.TimeoutExpired) as e:
        log("could not list the programs running:", e)
        return []


def _folders(pids):
    """{pid: the folder it runs in} for these programs (Mac and Linux)."""
    out = {}
    if not pids or os.name == "nt":
        return out
    if Path("/proc").is_dir():
        for pid in pids:
            try:
                out[pid] = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                pass
        return out
    try:
        text = subprocess.run(["/usr/sbin/lsof", "-a", "-d", "cwd", "-p", ",".join(map(str, pids)), "-Fpn"],
                              capture_output=True, text=True, errors="replace", timeout=15).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        log("could not read where programs run:", e)
        return out
    pid = None
    for line in text.splitlines():
        if line[:1] == "p" and line[1:].isdigit():
            pid = int(line[1:])
        elif line[:1] == "n" and pid is not None:
            out[pid] = line[1:]
    return out


def other_programs(comfy_state=None, lines=None, folders=None):
    """Programs at work now beside the app that use the graphics chip or steer ComfyUI: [{"what", "pid", "hard"}].

    hard: plainly at work: Blender rendering without a window, a kit script (a film kit's or a test's, run from the
    data folder's demos; one that only serves files, serve*.py or http*.py, is left out), a ComfyUI beside the one the
    app uses. Not hard: Blender open with a window, which may be idle.
    Mac and Linux read each program's command line, and the folder it runs in when it was started by a short name;
    Windows can only see that Blender is open. comfy_state: the app's ComfyUI (up, starting or down). lines and
    folders are for the self-test."""
    lines = _program_lines() if lines is None else lines
    demos = os.path.realpath(DATA / "demos")
    me, found, comfies, ask = os.getpid(), [], [], {}

    def kit(path):   # the script's name under demos when it is a kit script at work, else None
        name = None
        if os.path.isabs(path):
            full = os.path.realpath(path)
            if full.startswith(demos + os.sep):
                name = os.path.relpath(full, demos).replace(os.sep, "/")
        if name is None:
            m = re.search(r"(?:^|/)data/demos/(.+)$", path.replace("\\", "/"))
            name = m.group(1) if m else None
        return None if name is None or name.rsplit("/", 1)[-1].lower().startswith(("serve", "http")) else name

    for line in lines:
        pid, _, args = line.strip().partition(" ")
        args = args.strip()
        if not pid.isdigit() or int(pid) == me or not args:
            continue
        pid, exe = int(pid), re.split(r"[/\\]", args.split()[0])[-1].lower()
        if _BLENDER.match(args):
            rendering = bool(re.search(r"\s(?:-b|--background)(?=\s|$)", args))
            found.append({"pid": pid, "hard": rendering, "what": f"Blender rendering without a window (pid {pid})"
                          if rendering else f"Blender, open (pid {pid}), which may be rendering"})
        elif re.search(r"(?:^|\s)main\.py(?=\s|$)", args):
            if "comfyui" in args.lower():
                comfies.append((pid, args))
            else:
                ask[pid] = ("comfy", args)
        else:
            scripts = _SCRIPT.findall(args)
            name = next((n for n in map(kit, scripts) if n), None)
            if name:
                found.append({"pid": pid, "hard": True, "what": f"the kit script demos/{name} (pid {pid})"})
            elif scripts and not os.path.isabs(scripts[0]) and (exe in ("sh", "bash", "zsh", "dash")
                                                                 or exe.startswith("python")):
                ask[pid] = ("script", scripts[0])
    if ask:
        folders = _folders(sorted(ask)) if folders is None else folders
        for pid, (kind, what) in ask.items():
            where = folders.get(pid)
            if not where:
                continue
            if kind == "comfy":
                if "comfyui" in where.lower():
                    comfies.append((pid, what))
            elif kit(os.path.join(where, what)):
                found.append({"pid": pid, "hard": True,
                              "what": f"the kit script demos/{kit(os.path.join(where, what))} (pid {pid})"})
    if len(comfies) > (1 if comfy_state in ("up", "starting") else 0):
        pids = ", ".join(str(p) for p, _ in comfies)
        ports = ", ".join(m.group(1) for _, a in comfies for m in [re.search(r"--port[ =](\d+)", a)] if m)
        where = f"pid{'s' if len(comfies) > 1 else ''} {pids}" + (f", port{'s' if ',' in ports else ''} {ports}"
                                                                  if ports else "")
        found.append({"pid": [p for p, _ in comfies], "hard": True,
                      "what": (f"a second ComfyUI beside the app's ({where})" if comfy_state in ("up", "starting")
                               else f"a ComfyUI the app does not use ({where})")})
    return found


def seen_now(st):
    """What the heavy-work check looks at besides the app's state: a recent ComfyUI crash, and other programs at work."""
    return {"crash": comfy_crash(), "programs": other_programs(st.get("comfy"))}


def heavy_check(st, starts_now, user_says=False, seen=None):
    """None when heavy work may start now, else the plain reason why not.

    starts_now: would the work start at once (the queue runs now), or only wait in the queue (paused, or night mode
    before the night)? Work that waits needs no check. user_says: the user said nothing else is using ComfyUI or the
    graphics chip; it stands in only for what cannot be seen (work that ended, a crash, a Blender window that may be
    idle), never for work, programs or memory pressure that can be seen. seen: seen_now(st), when already read."""
    if not starts_now:
        return None
    seen = seen if seen is not None else seen_now(st)
    hard = [p["what"] for p in seen["programs"] if p["hard"]]
    if hard:
        return (f"Another program is at work on this computer: {'; '.join(hard)}. It uses ComfyUI or the graphics "
                "chip, so starting heavy work now could freeze or crash this computer. Wait until it is done "
                "(studio_status lists what runs), or ask the user.")
    if "comfy_queue" not in st:
        if not user_says:
            return ("This copy of the app is older than the MCP server, so it cannot say whether ComfyUI is busy with "
                    "work that is not its own (a film kit, for example). Ask the user to restart the app on the latest "
                    "version. If the user tells you that nothing else is using ComfyUI or the graphics chip right now, "
                    "call again with user_says_nothing_else_is_running set to true.")
    else:
        cq = st.get("comfy_queue")
        if cq is None and st.get("comfy") == "up" and not user_says:
            return "The app could not read ComfyUI's queue just now, so it is not known what else runs there. Try again in a few seconds."
        if cq and cq.get("others"):
            n = cq["others"]
            return (f"ComfyUI is busy with {n} piece{'s' if n != 1 else ''} of work that {'are' if n != 1 else 'is'} "
                    "not the app's own: most likely a film kit filming outside the app, or someone using ComfyUI's own "
                    "page. Starting more now could freeze or crash this computer. Wait until it is done "
                    "(studio_status shows it), or ask the user.")
        ago = (cq or {}).get("others_ended")
        if ago is not None and ago < OTHERS_QUIET and not user_says:
            return (f"ComfyUI finished work that was not the app's own {span(ago)} ago. A film kit pauses between its "
                    "clips while the memory settles, so one may still be filming: starting work now could freeze or "
                    f"crash this computer. Wait until nothing else has used ComfyUI for {OTHERS_QUIET // 60} minutes, "
                    "or ask the user. If the user tells you that nothing else is filming or using ComfyUI, call again "
                    "with user_says_nothing_else_is_running set to true.")
    crash = seen["crash"]
    if crash and crash["ago"] < CRASH_QUIET and not user_says:
        return (f"ComfyUI stopped with a crash {span(crash['ago'])} ago ({crash['what']}). A crash like that often "
                "means that something else was using ComfyUI or the graphics chip, and what it was cannot be seen any "
                f"more. Wait until {CRASH_QUIET // 60} minutes have passed since the crash, or ask the user. If the "
                "user tells you that nothing else is using ComfyUI or the graphics chip, call again with "
                "user_says_nothing_else_is_running set to true (the app starts ComfyUI again by itself).")
    soft = [p["what"] for p in seen["programs"] if not p["hard"]]
    if soft and not user_says:
        return (f"{'; '.join(soft)}. If it is rendering, starting heavy work now could freeze or crash this computer. "
                "Ask the user. If they tell you that it is not rendering and nothing else is using the graphics chip, "
                "call again with user_says_nothing_else_is_running set to true.")
    app_busy = any(j.get("status") == "running" for j in st.get("jobs") or [])
    mem = memory()
    if mem["pressure"] in ("warning", "critical") and not app_busy:
        return (f"Memory on this computer is already under pressure ({mem['text']}) and the app is not making "
                "anything itself, so another program is using it (a film kit, perhaps). Starting work now could "
                "freeze or crash this computer. Wait, or ask the user what is running.")
    return None


def refuse_unless_safe(st, starts_now, args):
    why = heavy_check(st, starts_now, bool(args.get("user_says_nothing_else_is_running")))
    if why:
        raise ToolError(why)


def queue_note(st):
    """What happens to work that is queued now, in words."""
    mode = st["settings"]["mode"]
    if mode == "paused":
        return "The queue is paused, so this waits until the queue is set to now (set_queue_mode) or night."
    if mode == "night" and not st.get("running"):
        starts = (st.get("night") or {}).get("starts_in")
        return (f"Night mode: this starts at {st['settings']['night_start']}"
                + (f" (in {span(starts)})" if starts else "") + ", one job after another.")
    return "It starts as soon as the jobs before it are done."


def in_night_window(start, end):
    def minutes(s):
        m = re.match(r"^(\d{1,2}):(\d{2})$", str(s))
        return (int(m.group(1)) % 24) * 60 + int(m.group(2)) % 60 if m else 0
    now = datetime.now()
    s, e, t = minutes(start), minutes(end), now.hour * 60 + now.minute
    if s == e:
        return True
    return s <= t < e if s < e else (t >= s or t < e)


# ---------------------------------------------------------------- pictures as small JPEGs

def ffmpeg_path():
    places = [shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"]
    if os.name == "nt":   # an MCP client may start this with an older PATH than the one setup left (see models.py)
        if os.environ.get("LOCALAPPDATA"):
            places.append(str(Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"))
        try:
            import winreg
            for hive, where in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                                (winreg.HKEY_CURRENT_USER, "Environment")):
                try:
                    with winreg.OpenKey(hive, where) as k:
                        for d in str(winreg.QueryValueEx(k, "Path")[0]).split(";"):
                            if d.strip():
                                places.append(str(Path(os.path.expandvars(d.strip().strip('"'))) / "ffmpeg.exe"))
                except OSError:
                    pass
        except ImportError:
            pass
    return next((str(c) for c in places if c and Path(c).is_file()), None)


def picture_type(data):
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def small_jpeg(data, longest=768):
    """(bytes, mime type) of the picture made at most `longest` pixels on its long side, as a JPEG. Pillow first (the
    engine's Python has it), then ffmpeg, then the Mac's own sips. A small picture is passed on as it is; None if none
    of them can read it."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.load()
        im = im.convert("RGB")
        im.thumbnail((longest, longest))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        return buf.getvalue(), "image/jpeg"
    except ImportError:
        pass
    except Exception as e:
        log("Pillow could not read the picture:", e)
    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(picture_type(data), ".img")
    with tempfile.TemporaryDirectory(prefix="penguin-mcp-") as tmp:
        src, dst = Path(tmp) / ("in" + ext), Path(tmp) / "out.jpg"
        src.write_bytes(data)
        ff = ffmpeg_path()
        tries = []
        if ff:
            tries.append([ff, "-v", "error", "-y", "-i", str(src), "-frames:v", "1", "-vf",
                          f"scale='min(iw,{longest})':'min(ih,{longest})':force_original_aspect_ratio=decrease",
                          "-q:v", "4", str(dst)])
        if sys.platform == "darwin" and Path("/usr/bin/sips").exists():
            tries.append(["/usr/bin/sips", "-s", "format", "jpeg", "-s", "formatOptions", "80", "-Z", str(longest),
                          str(src), "--out", str(dst)])
        for cmd in tries:
            try:
                r = subprocess.run(cmd, capture_output=True, timeout=60)
                if r.returncode == 0 and dst.is_file() and dst.stat().st_size:
                    return dst.read_bytes(), "image/jpeg"
            except (OSError, subprocess.TimeoutExpired) as e:
                log("could not shrink the picture with", Path(cmd[0]).name, e)
    kind = picture_type(data)
    if kind and len(data) <= 900_000:
        return data, kind
    return None, None


def video_frames(data, times, longest):
    """JPEGs of a video at the given seconds ("end" = its last frame). Needs ffmpeg."""
    ff = ffmpeg_path()
    if not ff:
        raise ToolError("Looking inside a video needs ffmpeg, and it was not found on this computer.")
    out = []
    with tempfile.TemporaryDirectory(prefix="penguin-mcp-") as tmp:
        clip = Path(tmp) / "clip.mp4"
        clip.write_bytes(data)
        for n, t in enumerate(times):
            dst = Path(tmp) / f"frame{n}.jpg"
            seek = ["-sseof", "-0.3"] if t == "end" else ["-ss", f"{max(0.0, float(t)):.2f}"]
            r = subprocess.run([ff, "-v", "error", "-y", *seek, "-i", str(clip), "-frames:v", "1", "-vf",
                                f"scale='min(iw,{longest})':'min(ih,{longest})':force_original_aspect_ratio=decrease",
                                "-q:v", "4", str(dst)], capture_output=True, timeout=120)
            if r.returncode == 0 and dst.is_file() and dst.stat().st_size:
                out.append((t, dst.read_bytes()))
    return out


class Blocks(list):
    """A tool result made of several MCP content blocks (text and pictures)."""


def picture_block(data, mime):
    return {"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": mime}


# ---------------------------------------------------------------- views of the app's data

def voice_label(p, v, names=None):
    """A voice choice as the app stores it, in words: a character's own voice shows the character's name, one of the
    user's own voices ("mine:v1a2b3c4d") its name."""
    v = str(v or "")
    if v.startswith(CAST_TAG):
        c = next((c for c in p.get("cast") or [] if c.get("id") == v[len(CAST_TAG):]), None)
        return f"{c.get('name')} (their own voice)" if c else "(a removed character)"
    return (names or {}).get(v, v)


def own_voice_names(st):
    return {m.get("id"): m.get("name") for m in (st.get("narrator") or {}).get("mine") or []}


def tidy(d):
    """Leave out what is empty, so a long movie stays readable (false is kept: it says something)."""
    return {k: v for k, v in d.items() if v is False or v not in (None, "", [], {})}


def shot_view(p, n, s, jobs, names=None):
    pid = p["id"]
    mine = [job_line(j) for j in jobs if j.get("project") == pid and j.get("shot") == s["id"]
            and j["status"] in ("waiting", "running", "failed")]
    v = {
        "number": n, "id": s["id"], "picture": s.get("text") or "", "who": s.get("who") or [],
        "motion": s.get("motion") or "", "sounds": s.get("sound") or "", "narration": s.get("caption") or "",
        "title": s.get("title") or "", "spoken_by": voice_label(p, s.get("speaker"), names),
        "said_by": s.get("line_by") or "", "reply": s.get("reply") or "",
        "reply_spoken_by": voice_label(p, s.get("reply_speaker"), names) if s.get("reply") else "",
        "reply_by": s.get("reply_by") or "", "seconds": s.get("seconds"),
        "camera": s.get("camera") or "", "starts_from": s.get("start_from") or "picture",
        "lip_sync": "off" if s.get("lips") is False else "", "keep_light": "off" if s.get("steady") is False else "",
        "picture_made": bool(s.get("image")), "video_made": bool(s.get("video")),
    }
    if s.get("image"):
        imgs = s.get("images") or []
        v["picture_file"] = s["image"]
        v["picture_link"] = media_url(pid, s["image"])
        if len(imgs) > 1:
            v["picture_version"] = f"{imgs.index(s['image']) + 1 if s['image'] in imgs else len(imgs)} of {len(imgs)}"
    if s.get("video"):
        vids = s.get("videos") or []
        v["video_file"] = s["video"]
        v["video_link"] = media_url(pid, s["video"])
        if len(vids) > 1:
            v["video_version"] = f"{vids.index(s['video']) + 1 if s['video'] in vids else len(vids)} of {len(vids)}"
    if s.get("voice"):
        v["spoken_line_file"] = s["voice"]
    if s.get("own"):
        v["own_recording"] = s.get("own_from") or s["own"]
    if s.get("sfx"):
        v["sound_file"] = s["sfx"]
    if mine:
        v["jobs"] = mine
    return tidy(v)


def character_view(p, c):
    refs = c.get("refs") or []
    v = {"id": c.get("id"), "name": c.get("name") or "", "description": c.get("look") or "",
         "picture": media_url(p["id"], c.get("ref")) if c.get("ref") else None,
         "picture_version": (f"{refs.index(c['ref']) + 1 if c.get('ref') in refs else len(refs)} of {len(refs)}"
                             if c.get("ref") and len(refs) > 1 else None),
         "picture_chosen_by_hand": True if c.get("ref_own") else None, "voice": c.get("voice") or "",
         "pitch": c.get("pitch") if c.get("voice") and c.get("pitch") not in (None, 1, 1.0) else None,
         "picture_from": (c.get("ref_from") or {}).get("movie")}
    return tidy(v)


def finished_view(p):
    name = p.get("movie")
    if not name:
        return None
    f = DATA / "projects" / p["id"] / "exports" / name
    v = {"file": name, "link": export_url(p["id"], name)}
    if f.is_file():
        v["path"] = str(f)
        v["megabytes"] = round(f.stat().st_size / 1e6, 1)
        v["made"] = clock(f.stat().st_mtime)
    else:
        v["where"] = f"in the app's data folder, projects/{p['id']}/exports/{name}"
    return v


def counts(p):
    shots = p.get("shots") or []
    return len(shots), sum(1 for s in shots if s.get("image")), sum(1 for s in shots if s.get("video"))


# ---------------------------------------------------------------- the tools

def t_studio_status(a):
    st = state()
    jobs = st.get("jobs") or []
    p = find_movie(st, a["movie"]) if a.get("movie") else None
    if p:
        jobs = [j for j in jobs if j.get("project") == p["id"]]
    running = [j for j in jobs if j["status"] == "running"]
    waiting = [j for j in jobs if j["status"] == "waiting"]
    failed = [j for j in jobs if j["status"] == "failed"]
    s = st["settings"]
    if "comfy_queue" not in st:
        cq = "not reported (the app is older than this server)"
    elif st.get("comfy_queue") is None:
        cq = "not read just now"
    else:
        q = st["comfy_queue"]
        cq = {"running": q.get("running"), "waiting": q.get("waiting"), "not_the_apps_own": q.get("others"),
              "work_of_others_ended": f"{span(q['others_ended'])} ago" if q.get("others_ended") is not None else "not lately"}
    seen = seen_now(st)
    why = heavy_check(st, True, seen=seen)
    nar = st.get("narrator") or {}
    left = sum(j.get("remaining", j.get("estimate") or 0) if j["status"] == "running" else j.get("estimate") or 0
               for j in running + waiting)
    words = []
    if running:
        r = job_line(running[0])
        words.append(f"Making {r['what']} ({r.get('progress', '?')}, {r.get('time_left', 'time unknown')} left).")
    else:
        words.append("Nothing is being made right now.")
    if waiting:
        words.append(f"{len(waiting)} job{'s' if len(waiting) != 1 else ''} waiting; all done in {span(left)}.")
    words.append({"now": "The queue works now.", "paused": "The queue is paused.",
                  "night": f"Night mode ({s['night_start']} to {s['night_end']})."}.get(s["mode"], ""))
    if failed:
        words.append(f"{len(failed)} job{'s' if len(failed) != 1 else ''} failed (see failed).")
    words.append("Heavy work may start now." if not why else "Heavy work may not start now: " + why)
    out = {
        "summary": " ".join(words),
        "queue": {"mode": s["mode"], "night_hours": f"{s['night_start']} to {s['night_end']}",
                  "works_now": bool(st.get("running")),
                  "night_starts_in": span((st.get("night") or {}).get("starts_in")) if (st.get("night") or {}).get("starts_in") else None},
        "now_making": [job_line(j) for j in running],
        "waiting": {"count": len(waiting), "next": [job_line(j) for j in waiting[:10]]},
        "time_left": span(left) if left else None,
        "all_done_at": clock(st.get("finish_at")) if not p else None,
        "failed": [job_line(j) for j in failed[-10:]],
        "comfyui": {"state": st.get("comfy"), "queue": cq,
                    "last_crash": f"{span(seen['crash']['ago'])} ago: {seen['crash']['what']}" if seen["crash"] else None},
        "other_programs": [p["what"] for p in seen["programs"]],
        "memory": memory(),
        "heavy_work_may_start": why is None,
        "why_not": why,
        "installed": {
            "video_model": {"wan": "Wan 2.2 5B", "ltx": "LTX 2.5 (can lip-sync)", "wan14": "Wan 2.2 A14B"}.get(st.get("video_engine"), st.get("video_engine")),
            "kits": st.get("kits"),
            "character_pictures": bool(st.get("refs")),
            "script_writer": {"ollama": st.get("ollama"), "models": [m.get("name") for m in st.get("text_models") or []],
                              "default": st.get("text_model")},
            "music_composer": (st.get("music") or {}).get("ready"), "music_why_not": (st.get("music") or {}).get("why") or None,
            "songs": bool(st.get("songs")), "shot_sounds": bool(st.get("sounds")),
            "narrator": {"ready": bool(nar.get("ready")), "why_not": nar.get("why") or None,
                         "voices": len(nar.get("voices") or []), "your_voices": len(nar.get("mine") or []),
                         "voice_maker": bool((nar.get("maker") or {}).get("ready"))},
            "captions": bool((st.get("captions") or {}).get("ready")),
        },
        "movies": len(st.get("projects") or []),
        "app": {"address": APP_URL, "system": st.get("system")},
    }
    if p:
        out["movie"] = {"id": p["id"], "name": p.get("name")}
    return out


def t_set_queue_mode(a):
    mode = a.get("mode")
    if mode not in ("now", "night", "paused"):
        raise ToolError('mode must be "now", "night" or "paused".')
    body = {"mode": mode}
    for k in ("night_start", "night_end"):
        if a.get(k):
            if not re.match(r"^\d{1,2}:\d{2}$", str(a[k])):
                raise ToolError(f"{k} must be a time like 22:00.")
            body[k] = str(a[k])
    st = state()
    s = st["settings"]
    waiting = any(j["status"] == "waiting" for j in st.get("jobs") or [])
    starts = waiting and (mode == "now" or (mode == "night" and in_night_window(body.get("night_start", s["night_start"]),
                                                                                   body.get("night_end", s["night_end"]))))
    refuse_unless_safe(st, starts, a)
    post("/api/settings", body)
    st = state()
    s = st["settings"]
    said = {"now": "The queue works now: waiting jobs start one after another.",
            "paused": "The queue is paused: nothing new starts (a job already running finishes).",
            "night": f"Night mode: jobs run only between {s['night_start']} and {s['night_end']}."}[mode]
    return {"summary": said, "mode": s["mode"], "night_hours": f"{s['night_start']} to {s['night_end']}",
            "works_now": bool(st.get("running")),
            "jobs_waiting": sum(1 for j in st.get("jobs") or [] if j["status"] == "waiting")}


def t_list_movies(a):
    st = state()
    jobs = st.get("jobs") or []
    look = str(a.get("search") or "").strip().lower()
    rows = []
    for p in sorted(st.get("projects") or [], key=lambda p: -(p.get("created") or 0)):
        if look and look not in (p.get("name") or "").lower() and look not in (p.get("idea") or "").lower():
            continue
        n, pics, vids = counts(p)
        rows.append(tidy({
            "id": p["id"], "name": p.get("name"), "kind": p.get("kind"), "shape": p.get("shape"),
            "shots": n, "pictures_made": pics, "videos_made": vids, "finished_movie": p.get("movie") or None,
            "writing_script": True if p.get("writing") else None, "script_error": p.get("script_error"),
            "jobs_waiting": sum(1 for j in jobs if j.get("project") == p["id"] and j["status"] == "waiting") or None,
            "job_running": True if any(j.get("project") == p["id"] and j["status"] == "running" for j in jobs) else None,
            "created": clock(p.get("created")),
        }))
    total = len(st.get("projects") or [])
    return {"summary": f"{len(rows)} of {total} movies" + (f" match {look!r}." if look else "."), "movies": rows}


def t_get_movie(a):
    st = state()
    p = find_movie(st, a.get("movie"))
    jobs = st.get("jobs") or []
    shots = p.get("shots") or []
    wanted = numbers(a.get("shots"), len(shots))
    n, pics, vids = counts(p)
    mine = [j for j in jobs if j.get("project") == p["id"]]
    words = [f"{p.get('name')}: {n} shots, {pics} pictures and {vids} videos made."]
    if p.get("writing"):
        words.append("The script writer is still writing the script: call get_movie again in a minute.")
    if p.get("script_error"):
        words.append("The script could not be written: " + p["script_error"])
    busy = [j for j in mine if j["status"] in ("waiting", "running")]
    if busy:
        words.append(f"{len(busy)} job{'s' if len(busy) != 1 else ''} in the queue.")
    fin = finished_view(p)
    words.append(f"Finished movie: {fin['file']}." if fin else "No finished movie yet.")
    nar, mus = p.get("narrator") or {}, p.get("music") or {}
    out = {
        "summary": " ".join(words),
        "id": p["id"], "name": p.get("name"), "kind": p.get("kind"), "shape": p.get("shape"),
        "idea": p.get("idea") or None, "look": p.get("style") or None,
        "writing_script": bool(p.get("writing")), "script_error": p.get("script_error"),
        "begin_error": p.get("begin_error"),
        "settings": tidy({
            "make_videos": p.get("make_videos", True) is not False,
            "speed": p.get("speed") or "fast",
            "character_pictures": p.get("refs", True) is not False,
            "music": tidy({"on": bool(mus.get("on")), "style": mus.get("style"), "note": mus.get("note"),
                           "in_use": mus.get("current")}),
            "sounds": p.get("sounds"), "narrator": tidy({"on": bool(nar.get("on")), "voice": nar.get("voice"),
                                                         "music": nar.get("music")}),
            "captions": p.get("captions"), "say_it_like_this": p.get("say"),
            "soundtrack": p.get("soundtrack_name"), "song": (p.get("song") or {}).get("name"),
        }),
        "characters": [character_view(p, c) for c in p.get("cast") or []],
        "shots": [shot_view(p, k, shots[k - 1], jobs, own_voice_names(st)) for k in wanted],
        "jobs": [job_line(j) for j in mine if j["status"] in ("waiting", "running", "failed")],
        "finished_movie": fin,
    }
    if len(wanted) < len(shots):
        out["shots_shown"] = f"{len(wanted)} of {len(shots)}"
    return tidy(out)


def t_make_movie_from_idea(a):
    idea = str(a.get("idea") or "").strip()
    if not idea:
        raise ToolError("Say what the movie is about in idea.")
    kind, shape = a.get("kind") or "movie", a.get("shape") or "wide"
    if kind not in KINDS:
        raise ToolError("kind must be one of " + ", ".join(KINDS) + ".")
    if shape not in SHAPES:
        raise ToolError("shape must be wide, tall or square.")
    shot_seconds = int(a.get("shot_seconds") or 5)
    if shot_seconds not in SECONDS:
        raise ToolError("shot_seconds must be one of 1, 2, 3, 4, 5, 10 or 15.")
    seconds = int(a.get("seconds") or 30)
    if not 1 <= seconds <= 600:
        raise ToolError("seconds is the whole movie's length: up to 600 (ten minutes).")
    music = a.get("music") or ""
    if music in ("none", "off"):
        music = ""
    if music and music not in MUSIC_STYLES:
        raise ToolError("music must be one of " + ", ".join(MUSIC_STYLES) + ', or "none".')
    st = state()
    if a.get("song_file"):
        return movie_from_song(st, idea, a)
    if not st.get("text_models") and not a.get("writer_model"):
        raise ToolError("The app has no writing model yet, so it cannot write a script (Ollama: "
                        f"{st.get('ollama')}). The user can download the Script writer on the Models page. Or write "
                        "the shots yourself with create_movie.")
    # the script writer starts at once whatever the queue mode (it waits only for the app's own job in progress)
    refuse_unless_safe(st, True, a)
    r = post("/api/idea", {"idea": idea, "kind": kind, "shape": shape, "seconds": seconds, "shot_seconds": shot_seconds,
                           "model": str(a.get("writer_model") or ""), "music": music, "begin": bool(a.get("begin"))})
    pid = r.get("id")
    writer = a.get("writer_model") or st.get("text_model") or "the default writing model"
    said = (f"Started a new movie ({pid}). The script writer ({writer}) is writing {r.get('shots')} shots of "
            f"{shot_seconds} seconds now; that takes a few minutes. Call get_movie with movie=\"{pid}\" until "
            "writing_script is false.")
    if a.get("begin"):
        said += " Then every picture and video and the finished movie are queued by themselves. " + queue_note(st)
    return {"summary": said, "movie": pid, "shots_being_written": r.get("shots")}


def song_tools_missing():
    if not SONG_TOOLS.exists():
        raise ToolError("The song tools are not set up on this computer yet. Setting them up downloads about 2 GB "
                        "once (their Python parts, about 300 MB; Demucs htdemucs, 84 MB, from Meta; Whisper "
                        "large-v3-turbo, 1.6 GB, from Hugging Face; both MIT-licensed), and this server downloads "
                        "nothing. Tell the user: adding a song once on a movie's page in the app sets them up. For "
                        "music under a movie without cutting it into shots, use the soundtrack tool's use_file.")


def movie_from_song(st, idea, a):
    """A music video (or a commercial) cut to the user's own song: the app listens to it in the queue, cuts it into
    shots on the words and has the script writer fill them in."""
    kind = a.get("kind") if a.get("kind") in ("music", "commercial") else "music"
    song_tools_missing()
    f = Path(str(a["song_file"])).expanduser()
    if not f.is_file() or f.suffix.lower() not in AUDIO_EXT:
        raise ToolError(f"There is no sound file at {f}. Give the full path of an mp3, m4a, wav, aac, flac or ogg file.")
    refuse_unless_safe(st, bool(st.get("running")), a)   # listening is a job in the queue
    r = post("/api/idea", {"idea": idea, "kind": kind, "shape": a.get("shape") or "wide", "from_song": True,
                           "model": str(a.get("writer_model") or "")})
    pid = r.get("id")
    head = {"X-Begin": "1" if a.get("begin") else "0"}
    if a.get("language"):
        head["X-Language"] = str(a["language"])[:3]
    try:
        upload(f"/api/project/{pid}/song", f, AUDIO_EXT, 300_000_000, "song", headers=head)
    except ToolError as e:
        raise ToolError(f"The movie {pid} was made, but the song could not be added: {e}")
    return {"summary": (f"Started a music video ({pid}) from {f.name}. Listening to the song is the next job in the "
                        "queue: it cuts the song into shots on the words and has the script writer fill them in. "
                        + queue_note(st) + f" Call get_movie with movie=\"{pid}\" to follow it."
                        + (" Then everything is made by itself." if a.get("begin") else "")), "movie": pid}


def voice_choice(st, p, value):
    """A voice for a line as the app takes it: "" for the narrator, "cast:<id>" for a character's own voice, or a
    voice's own name (a narrator voice, or one of the user's own voices by id)."""
    v = str(value if value is not None else "").strip()
    if not v or v.lower() in ("narrator", "the narrator", "none"):
        return ""
    if v.startswith(CAST_TAG):
        return v
    c = character_of(p, v, missing_ok=True)
    if c is not None:   # until they have a voice of their own (change_character), the narrator's voice reads it
        return CAST_TAG + c["id"]
    return plain_voice(st, v, "There is no voice or character called")


def plain_voice(st, value, missing="There is no voice called"):
    """A voice for the narrator or a character: a narrator voice's name, or one of the user's own (by id or name)."""
    v = str(value or "").strip()
    if not v:
        return ""
    nar = st.get("narrator") or {}
    for m in nar.get("mine") or []:
        if v in (m.get("id"), m.get("name")) or v.lower() == str(m.get("name") or "").lower():
            return m["id"]
    for name in nar.get("voices") or []:
        if v.lower() == name.lower():
            return name
    have = ", ".join((nar.get("voices") or [])[:12]) or "none (the Narrator voices kit is not installed)"
    raise ToolError(f"{missing} {v!r}. Voices here: {have}. The voices tool lists them all.")


SHOT_FIELDS = {   # this server's name: the app's name
    "picture": "text", "who": "who", "motion": "motion", "sounds": "sound", "narration": "caption", "title": "title",
    "spoken_by": "speaker", "said_by": "line_by", "lip_sync": "lips", "reply": "reply",
    "reply_spoken_by": "reply_speaker", "reply_by": "reply_by", "seconds": "seconds", "camera": "camera",
    "starts_from": "start_from", "keep_light": "steady",
}


def shot_body(st, p, a):
    """The app's request body for the shot fields given in `a`."""
    body = {}
    for mine, theirs in SHOT_FIELDS.items():
        if mine not in a or a[mine] is None:
            continue
        v = a[mine]
        if mine == "who":
            items = v if isinstance(v, list) else str(v).split(",")
            v = [str(x).strip() for x in items if str(x).strip()]
        elif mine in ("spoken_by", "reply_spoken_by"):
            v = voice_choice(st, p, v)
        elif mine in ("said_by", "reply_by"):
            v = str(v).strip()
            if v:
                v = character_of(p, v)["name"]
        elif mine == "seconds":
            try:
                v = int(v)
            except (TypeError, ValueError):
                v = 0
            if v not in SECONDS:
                raise ToolError("seconds must be one of 1, 2, 3, 4, 5, 10 or 15 (longer ones are made in 5-second parts).")
        elif mine == "camera":
            v = "" if str(v).strip() in ("", "auto") else str(v).strip()
            if v and v not in CAMERAS:
                raise ToolError("camera must be one of " + ", ".join(CAMERAS) + ".")
        elif mine == "starts_from":
            if v not in STARTS:
                raise ToolError('starts_from must be "picture", "previous" or "text".')
        elif mine in ("lip_sync", "keep_light"):
            v = bool(v)
        else:
            v = str(v)
        body[theirs] = v
    return body


def set_character_voice(st, pid, c, a):
    body = {}
    if "voice" in a and a["voice"] is not None:
        body["voice"] = plain_voice(st, a["voice"])
    if a.get("pitch") is not None:
        try:
            body["pitch"] = float(a["pitch"])
        except (TypeError, ValueError):
            raise ToolError("pitch is a number from 0.7 (lower) to 1.8 (higher); 1 is the voice as it is.")
    if body:
        post(f"/api/project/{pid}/cast/{c['id']}/voice", body)


def t_create_movie(a):
    name = str(a.get("name") or "").strip()
    if not name:
        raise ToolError("Give the movie a name.")
    kind, shape = a.get("kind") or "movie", a.get("shape") or "wide"
    if kind not in KINDS:
        raise ToolError("kind must be one of " + ", ".join(KINDS) + ".")
    if shape not in SHAPES:
        raise ToolError("shape must be wide, tall or square.")
    chars, shots = a.get("characters") or [], a.get("shots") or []
    if not isinstance(chars, list) or not isinstance(shots, list):
        raise ToolError("characters and shots are lists.")
    if len(chars) > 20:
        raise ToolError("A movie can have at most 20 characters.")
    if len(shots) > 200:
        raise ToolError("That is a lot of shots: at most 200 in one go.")
    pid = post("/api/projects", {"name": name, "kind": kind, "shape": shape})["id"]
    fields = {}
    if a.get("look"):
        fields["style"] = str(a["look"])
    if a.get("idea"):
        fields["idea"] = str(a["idea"])
    if chars:
        fields["cast"] = [{"name": str((c or {}).get("name") or "").strip(), "look": str((c or {}).get("description") or "").strip()}
                          for c in chars if str((c or {}).get("name") or "").strip()]
    if fields:
        post(f"/api/project/{pid}", fields)
    st = state()
    p = find_movie(st, pid)
    for spec in chars:
        if (spec or {}).get("voice") or (spec or {}).get("pitch") is not None:
            set_character_voice(st, pid, character_of(p, spec.get("name")), spec)
    problems = []
    if shots:
        st = state()
        p = find_movie(st, pid)
        blank = [s["id"] for s in p.get("shots") or []]   # the three empty shots a new movie starts with
        last = None
        for k, spec in enumerate(shots, 1):
            if not isinstance(spec, dict):
                problems.append(f"shot {k}: not an object")
                continue
            sid = blank.pop(0) if blank else post(f"/api/project/{pid}/add_shot", {"after": last})["id"]
            try:
                post(f"/api/project/{pid}/shot/{sid}", shot_body(st, p, spec))
            except ToolError as e:
                problems.append(f"shot {k}: {e}")
            last = sid
        for sid in blank:   # empty shots this call made itself and did not need
            post(f"/api/project/{pid}/shot/{sid}/delete")
    p = find_movie(state(), pid)
    n, _, _ = counts(p)
    said = f"Made the movie {p.get('name')} ({pid}) with {n} shots and {len(p.get('cast') or [])} characters. Nothing is made yet: use make next."
    if problems:
        said += " Some shots were not filled in as asked: " + "; ".join(problems)
    return {"summary": said, "movie": pid, "shots": n, "problems": problems or None}


def t_change_movie(a):
    st = state()
    p = find_movie(st, a.get("movie"))
    body = {}
    if a.get("name"):
        body["name"] = str(a["name"])
    if a.get("look") is not None:
        body["style"] = str(a["look"])
    if a.get("idea") is not None:
        body["idea"] = str(a["idea"])
    if a.get("shape"):
        if a["shape"] not in SHAPES:
            raise ToolError("shape must be wide, tall or square.")
        body["shape"] = a["shape"]
    if a.get("make_videos") is not None:
        body["make_videos"] = bool(a["make_videos"])
    if a.get("speed"):
        if a["speed"] not in ("fast", "best"):
            raise ToolError('speed must be "fast" or "best".')
        body["speed"] = a["speed"]
    if a.get("character_pictures") is not None:
        body["refs"] = bool(a["character_pictures"])
    m = a.get("music")
    if isinstance(m, dict):
        if m.get("style") and m["style"] not in MUSIC_STYLES:
            raise ToolError("music style must be one of " + ", ".join(MUSIC_STYLES) + ".")
        body["music"] = {k: m[k] for k in ("on", "style", "note") if k in m}
    so = a.get("sounds")
    if isinstance(so, dict):
        if so.get("level") and so["level"] not in LEVELS:
            raise ToolError("sounds level must be quiet, medium or loud.")
        body["sounds"] = {k: so[k] for k in ("on", "level") if k in so}
    nar = a.get("narrator")
    if isinstance(nar, dict):
        if nar.get("music") and nar["music"] not in LEVELS:
            raise ToolError("narrator music (how far the music dips under the voice) must be quiet, medium or loud.")
        body["narrator"] = {k: nar[k] for k in ("on", "music") if k in nar}
        if "voice" in nar:
            body["narrator"]["voice"] = plain_voice(st, nar["voice"])
    cap = a.get("captions")
    if isinstance(cap, dict):
        for key, allowed in (("style", CAPTION_STYLES), ("size", CAPTION_SIZES), ("place", CAPTION_PLACES)):
            if cap.get(key) and cap[key] not in allowed:
                raise ToolError(f"captions {key} must be one of " + ", ".join(allowed) + ".")
        body["captions"] = {k: cap[k] for k in ("on", "style", "size", "place") if k in cap}
    say = a.get("say_it_like_this")
    if isinstance(say, dict):
        words = dict(p.get("say") or {})
        for k, v in say.items():
            if str(v or "").strip():
                words[str(k)] = str(v)
            else:
                words.pop(str(k), None)
        body["say"] = words
    if not body:
        raise ToolError("Nothing to change: give at least one setting.")
    post(f"/api/project/{p['id']}", body)
    p = find_movie(state(), p["id"])
    plain = {"style": "look", "refs": "character_pictures", "say": "say_it_like_this"}
    return {"summary": f"Changed {', '.join(sorted(plain.get(k, k) for k in body))} of {p.get('name')}.", "movie": p["id"],
            "now": tidy({"name": p.get("name"), "look": p.get("style"), "shape": p.get("shape"),
                         "music": p.get("music"), "sounds": p.get("sounds"), "narrator": p.get("narrator"),
                         "captions": p.get("captions"), "say_it_like_this": p.get("say")})}


def t_change_shot(a):
    st = state()
    p = find_movie(st, a.get("movie"))
    pid = p["id"]
    action = a.get("action") or "update"
    if action == "add":
        after = shot_of(p, a["shot"])[1]["id"] if a.get("shot") not in (None, "") else (p["shots"][-1]["id"] if p.get("shots") else None)
        sid = post(f"/api/project/{pid}/add_shot", {"after": after})["id"]
    elif action == "continue_scene":
        sid = post(f"/api/project/{pid}/shot/{shot_of(p, a.get('shot'))[1]['id']}/continue")["id"]
    else:
        n, s = shot_of(p, a.get("shot"))
        sid = s["id"]
        if action in ("move_earlier", "move_later"):
            if action == "move_earlier" and n == 1 or action == "move_later" and n == len(p["shots"]):
                raise ToolError(f"Shot {n} is already the {'first' if n == 1 else 'last'} one.")
            post(f"/api/project/{pid}/shot/{sid}/move", {"dir": -1 if action == "move_earlier" else 1})
            k = n - 1 if action == "move_earlier" else n + 1
            return {"summary": f"Shot {n} is now shot {k}.", "shot": k, "id": sid}
        if action in ("older_picture", "newer_picture", "older_video", "newer_video"):
            kind = "image" if action.endswith("picture") else "video"
            have = s.get("images" if kind == "image" else "videos") or []
            if len(have) < 2:
                raise ToolError(f"Shot {n} has {len(have) or 'no'} {'picture' if kind == 'image' else 'video'}"
                                f"{'' if len(have) == 1 else 's'}, so there is nothing to switch to.")
            post(f"/api/project/{pid}/shot/{sid}/pick", {"kind": kind, "dir": -1 if action.startswith("older") else 1})
            s2 = shot_of(find_movie(state(), pid), sid)[1]
            cur = s2.get("image" if kind == "image" else "video")
            return {"summary": f"Shot {n} now uses {cur}, version {have.index(cur) + 1 if cur in have else '?'} of {len(have)}.",
                    "file": cur}
        if action == "delete":
            if a.get("confirm") is not True:
                raise ToolError(f"Deleting shot {n} needs confirm=true. Ask the user first: its picture and video are "
                                "no longer used by the movie.")
            post(f"/api/project/{pid}/shot/{sid}/delete")
            return {"summary": f"Shot {n} was deleted. The shots after it moved up by one.", "shots_left": len(p["shots"]) - 1}
        if action != "update":
            raise ToolError("action must be update, add, continue_scene, move_earlier, move_later, older_picture, "
                            "newer_picture, older_video, newer_video or delete.")
    body = shot_body(st, find_movie(state(), pid), a)
    if action == "update" and not body:
        raise ToolError("Nothing to change: give at least one field, like picture, motion or narration.")
    if body:
        post(f"/api/project/{pid}/shot/{sid}", body)
    p = find_movie(state(), pid)
    n, s = shot_of(p, sid)
    said = {"add": f"Added shot {n}.", "continue_scene": f"Added shot {n}: its video starts on the last frame of shot {n - 1}'s "
            "video (once that is made), so the scene carries on. Say what happens next in its motion, then make its video.",
            "update": f"Changed shot {n}."}[action]
    if action == "update" and (s.get("image") or s.get("video")) and {"text", "who"} & set(body):
        said += " Its picture and video are as before: to see the change, make them again (make with shots=[" + str(n) + "])."
    st = state()
    speaker = str(s.get("speaker") or "")
    if speaker.startswith(CAST_TAG) and not (character_of(p, speaker[len(CAST_TAG):], True) or {}).get("voice"):
        said += " The character speaking has no voice of their own yet, so the narrator's voice reads the line until change_character gives them one."
    return {"summary": said, "shot": shot_view(p, n, s, st.get("jobs") or [], own_voice_names(st))}


def t_change_character(a):
    st = state()
    p = find_movie(st, a.get("movie"))
    pid = p["id"]
    action = a.get("action") or "update"
    cast = [dict(c) for c in p.get("cast") or []]
    rows = lambda items: [{"id": c["id"], "name": c.get("name") or "", "look": c.get("look") or ""} if c.get("id")
                          else {"name": c["name"], "look": c.get("look") or ""} for c in items]
    if action == "add":
        name = str(a.get("name") or a.get("character") or "").strip()
        if not name:
            raise ToolError("Give the new character a name.")
        if character_of(p, name, missing_ok=True):
            raise ToolError(f"{p.get('name')} has a character called {name} already. Use action update to change it.")
        if len(cast) >= 20:
            raise ToolError("This movie has 20 characters, the most it can have. Remove one first.")
        cast.append({"name": name, "look": str(a.get("description") or "").strip()})
        post(f"/api/project/{pid}", {"cast": rows(cast)})
        p = find_movie(state(), pid)
        c = character_of(p, name)
    else:
        c = character_of(p, a.get("character"))
    cid = c["id"]
    if action == "remove":
        if a.get("confirm") is not True:
            raise ToolError(f"Taking {c.get('name')} out of the movie needs confirm=true. Ask the user first.")
        post(f"/api/project/{pid}", {"cast": rows([x for x in cast if x.get("id") != cid])})
        return {"summary": f"{c.get('name')} is no longer in {p.get('name')}. Shots that name them still say the name."}
    if action == "remove_picture":
        if a.get("confirm") is not True:
            raise ToolError(f"Taking away {c.get('name')}'s picture needs confirm=true. Ask the user first.")
        post(f"/api/project/{pid}/cast/{cid}/remove_picture")
        return {"summary": f"{c.get('name')} has no picture now. Earlier versions stay in the movie's folder."}
    if action in ("older_picture", "newer_picture"):
        if len(c.get("refs") or []) < 2:
            raise ToolError(f"{c.get('name')} has {len(c.get('refs') or []) or 'no'} picture"
                            f"{'' if len(c.get('refs') or []) == 1 else 's'}, so there is nothing to switch to.")
        post(f"/api/project/{pid}/cast/{cid}/pick", {"dir": -1 if action == "older_picture" else 1})
        return {"summary": f"{c.get('name')}'s picture was switched.",
                "character": character_view(find_movie(state(), pid), character_of(find_movie(state(), pid), cid))}
    if action == "make_picture":
        refuse_unless_safe(st, bool(st.get("running")), a)
        post(f"/api/project/{pid}/cast/{cid}/make")
        return {"summary": f"A new picture of {c.get('name')} is queued. " + queue_note(st)}
    if action not in ("update", "add"):
        raise ToolError("action must be update, add, make_picture, older_picture, newer_picture, remove_picture or remove.")
    changed = []
    if action == "update":
        new_name = str(a.get("name") or "").strip()
        if new_name and new_name.lower() != (c.get("name") or "").lower() and character_of(p, new_name, missing_ok=True):
            raise ToolError(f"{p.get('name')} has another character called {new_name} already.")
        for x in cast:
            if x.get("id") == cid:
                if new_name:
                    x["name"] = new_name
                    changed.append("name")
                if a.get("description") is not None:
                    x["look"] = str(a["description"]).strip()
                    changed.append("description")
        if changed:
            post(f"/api/project/{pid}", {"cast": rows(cast)})
    if a.get("voice") is not None or a.get("pitch") is not None:
        set_character_voice(st, pid, c, a)
        changed.append("voice")
    if a.get("picture_file"):
        upload(f"/api/project/{pid}/cast/{cid}/picture", a["picture_file"], IMAGE_EXT, 60_000_000, "picture")
        changed.append("picture")
    if action == "update" and not changed:
        raise ToolError("Nothing to change: give name, description, voice, pitch or picture_file.")
    p = find_movie(state(), pid)
    c = character_of(p, cid)
    said = f"Added {c.get('name')}." if action == "add" else f"Changed {', '.join(changed)} of {c.get('name')}."
    if action == "add" and not c.get("look"):
        said += " Give them a description too: without one no picture can be made of them."
    elif "description" in changed and c.get("ref") and not c.get("ref_own"):
        said += " Their picture is as before: make_picture draws a new one from the new description."
    return {"summary": said, "character": character_view(p, c)}


MAKE_WHATS = ("everything", "pictures", "videos", "character_pictures", "narration", "sounds", "music",
              "finished_movie", "remake")


def t_make(a):
    what = a.get("what")
    if what not in MAKE_WHATS:
        raise ToolError("what must be one of " + ", ".join(MAKE_WHATS) + ".")
    st = state()
    p = find_movie(st, a.get("movie"))
    pid = p["id"]
    if p.get("writing"):
        raise ToolError("The script is still being written. Wait until get_movie shows writing_script false.")
    shots = p.get("shots") or []
    jobs = st.get("jobs") or []
    pending = lambda sid, kind: any(j.get("project") == pid and j.get("shot") == sid and j.get("kind") == kind
                                    and j["status"] in ("waiting", "running") for j in jobs)
    chosen = [shot_of(p, x) for x in a.get("shots") or []] if a.get("shots") else None
    if what == "remake" and a.get("confirm") is not True:
        plan = post(f"/api/project/{pid}/remake", {"preview": True})
        return {"summary": (f"A remake would make {plan.get('characters', 0)} character pictures, {plan.get('pictures', 0)} "
                            f"shot pictures and {plan.get('videos', 0)} videos again ({span(plan.get('seconds'))}). "
                            "The pictures and videos it has now stay as earlier versions. To do it, call again with "
                            "confirm=true (ask the user first)."), "plan": plan}
    if what != "finished_movie":   # joining the clips is ffmpeg on the processor, not the graphics chip
        refuse_unless_safe(st, bool(st.get("running")), a)
    before = {j["id"] for j in jobs}
    problems, base = [], f"/api/project/{pid}"

    def each(items, body):
        for n, s in items:
            try:
                post(f"{base}/shot/{s['id']}/make", body)
            except ToolError as e:
                problems.append(f"shot {n}: {e}")

    if what == "everything":
        post(f"{base}/begin")
    elif what == "pictures":
        items = chosen if chosen is not None else [
            (n, s) for n, s in enumerate(shots, 1) if (s.get("text") or "").strip() and not s.get("image")
            and not pending(s["id"], "image") and ((s.get("start_from") or "picture") == "picture" or p.get("kind") in ("book", "story"))]
        if not items:
            raise ToolError("Every shot that starts from a picture has one already (or is waiting for it). To make a "
                            "new picture for a shot, name it in shots.")
        each(items, {"what": "image"})
    elif what == "videos":
        items = chosen if chosen is not None else [
            (n, s) for n, s in enumerate(shots, 1) if (s.get("text") or "").strip() and not s.get("video")
            and not pending(s["id"], "video")]
        if not items:
            raise ToolError("Every shot has a video already (or is waiting for one). To film a shot again, name it in shots.")
        each(items, {"what": "video"})
    elif what == "character_pictures":
        if a.get("characters"):
            cs = [character_of(p, x) for x in a["characters"]]
        else:
            cs = [c for c in p.get("cast") or [] if not c.get("ref") and (c.get("look") or "").strip()]
            if not cs:
                raise ToolError("Every character with a description has a picture already. To draw one again, name it in characters.")
        for c in cs:
            try:
                post(f"{base}/cast/{c['id']}/make")
            except ToolError as e:
                problems.append(f"{c.get('name')}: {e}")
    elif what == "narration":
        if chosen is not None:
            each(chosen, {"what": "voice"})
        else:
            post(f"{base}/narrator/make", {"again": bool(a.get("again"))})
    elif what == "sounds":
        if chosen is not None:
            each(chosen, {"what": "sound"})
        else:
            post(f"{base}/sounds/make", {"again": bool(a.get("again"))})
    elif what == "music":
        post(f"{base}/music/make")
    elif what == "finished_movie":
        post(f"{base}/captions/make")
    elif what == "remake":
        post(f"{base}/remake", {"preview": False})
    after = state()
    new = [j for j in after.get("jobs") or [] if j["id"] not in before]
    if not new and problems:
        raise ToolError("Nothing was queued. " + "; ".join(problems))
    took = sum(j.get("estimate") or 0 for j in new)
    said = f"Queued {len(new)} job{'s' if len(new) != 1 else ''} for {p.get('name')}" + (f", {span(took)} of work." if took else ".")
    said += " " + queue_note(after) + " Follow it with studio_status."
    if problems:
        said += " Not queued: " + "; ".join(problems)
    return {"summary": said, "queued": [job_line(j) for j in new], "problems": problems or None}


def t_manage_queue(a):
    action = a.get("action")
    st = state()
    jobs = st.get("jobs") or []
    if action in ("cancel", "retry", "move_to_front"):
        jid = str(a.get("job") or "").strip()
        j = next((x for x in jobs if x["id"] == jid), None)
        if j is None:
            raise ToolError(f"There is no job {jid!r} in the queue. studio_status lists the jobs with their ids.")
        if action == "retry":
            if j["status"] not in ("failed", "cancelled"):
                raise ToolError(f"That job is {j['status']}: only a failed or cancelled job can be retried.")
            refuse_unless_safe(st, bool(st.get("running")), a)
        if action == "move_to_front" and j["status"] != "waiting":
            raise ToolError(f"That job is {j['status']}: only a waiting job can be moved to the front.")
        verb = {"cancel": "cancel", "retry": "retry", "move_to_front": "first"}[action]
        post(f"/api/job/{jid}/{verb}")
        said = {"cancel": ("Stopping it: the job in progress is interrupted." if j["status"] == "running" else
                           "Cancelled it." if j["status"] == "waiting" else "Took it off the list."),
                "retry": "It is back in the queue. " + queue_note(st),
                "move_to_front": "It is the next job now."}[action]
        return {"summary": f"{j.get('label')}: {said}"}
    if action in ("cancel_movie", "retry_movie"):
        p = find_movie(st, a.get("movie"))
        if action == "cancel_movie":
            mine = [j for j in jobs if j.get("project") == p["id"] and j["status"] in ("waiting", "running")]
        else:
            mine = [j for j in jobs if j.get("project") == p["id"] and j["status"] in ("failed", "cancelled")]
            if mine:
                refuse_unless_safe(st, bool(st.get("running")), a)
        if not mine:
            raise ToolError(f"{p.get('name')} has no {'waiting or running' if action == 'cancel_movie' else 'failed or cancelled'} jobs.")
        for j in mine:
            post(f"/api/job/{j['id']}/{'cancel' if action == 'cancel_movie' else 'retry'}")
        return {"summary": f"{'Cancelled' if action == 'cancel_movie' else 'Retried'} {len(mine)} job{'s' if len(mine) != 1 else ''} "
                           f"of {p.get('name')}." + ("" if action == "cancel_movie" else " " + queue_note(st))}
    raise ToolError("action must be cancel, retry, move_to_front, cancel_movie or retry_movie.")


def t_look_at_picture(a):
    st = state()
    p = find_movie(st, a.get("movie"))
    pid = p["id"]
    longest = PICTURE_SIZES.get(a.get("size") or "medium", 768)
    kind = a.get("kind") or "picture"
    if a.get("character"):
        c = character_of(p, a["character"])
        if not c.get("ref"):
            raise ToolError(f"{c.get('name')} has no picture yet: change_character with action make_picture draws one.")
        data, _ = get(f"/media/{pid}/{urllib.parse.quote(c['ref'])}", raw=True)
        pic, mime = small_jpeg(data, longest)
        caption = f"{c.get('name')}, a character of {p.get('name')}: {c.get('look') or '(no description)'}"
        return Blocks([{"type": "text", "text": caption}] + ([picture_block(pic, mime)] if pic else
                                                             [{"type": "text", "text": "(the picture could not be read)"}]))
    n, s = shot_of(p, a.get("shot"))
    head = f"Shot {n} of {p.get('name')}: {s.get('text') or '(no picture words yet)'}"
    if kind == "picture":
        if not s.get("image"):
            raise ToolError(f"Shot {n} has no picture yet: make with what=\"pictures\" and shots=[{n}].")
        data, _ = get(f"/media/{pid}/{urllib.parse.quote(s['image'])}", raw=True)
        imgs = s.get("images") or []
        head += f" (picture {s['image']}, version {imgs.index(s['image']) + 1 if s['image'] in imgs else '?'} of {len(imgs)})"
    elif kind in ("start_frame", "with_words"):
        try:
            data, _ = get(f"/api/project/{pid}/shot/{s['id']}/{'start' if kind == 'start_frame' else 'words'}.jpg", raw=True)
        except NotFound:
            raise ToolError(f"Shot {n} does not carry on from the shot before it, or that shot has no video yet, so it has "
                            "no start frame." if kind == "start_frame" else f"Shot {n} cannot be shown with its words.")
        head += " (the frame its video starts from)" if kind == "start_frame" else " (with its narration and title as in the movie)"
    elif kind == "video":
        if not s.get("video"):
            raise ToolError(f"Shot {n} has no video yet: make with what=\"videos\" and shots=[{n}].")
        data, _ = get(f"/media/{pid}/{urllib.parse.quote(s['video'])}", raw=True, timeout=120)
        length = float(s.get("song_len") or s.get("seconds") or 3)
        times = [a["at_seconds"]] if a.get("at_seconds") is not None else [0.0, length / 2, "end"]
        frames = video_frames(data, times, min(longest, 640) if len(times) > 1 else longest)
        if not frames:
            raise ToolError(f"No frame could be read from shot {n}'s video ({s['video']}).")
        out = Blocks([{"type": "text", "text": head + f" (video {s['video']})"}])
        for t, jpg in frames:
            out.append({"type": "text", "text": "Last frame:" if t == "end" else f"At {float(t):.1f} s:"})
            out.append(picture_block(jpg, "image/jpeg"))
        return out
    else:
        raise ToolError('kind must be "picture", "start_frame", "with_words" or "video".')
    pic, mime = small_jpeg(data, longest)
    if not pic:
        raise ToolError("The picture could not be made small enough to show (no Pillow, ffmpeg or sips found).")
    return Blocks([{"type": "text", "text": head}, picture_block(pic, mime)])


def t_characters_gallery(a):
    action = a.get("action") or "search"
    try:
        g = get("/api/gallery")
    except NotFound:
        raise ToolError("This copy of the app has no Characters gallery yet. The user can update the app to get it.")
    cards = g.get("cards") or []
    if action == "search":
        words = str(a.get("search") or "").lower().split()
        hits = [c for c in cards if all(w in " ".join([c.get("name") or "", c.get("look") or "",
                                                       *[m.get("name") or "" for m in c.get("movies") or []]]).lower()
                                        for w in words)]
        limit = max(1, min(100, int(a.get("limit") or 30)))
        return {"summary": f"{len(hits)} character{'s' if len(hits) != 1 else ''}" + (f" match {a.get('search')!r}" if words else " in the gallery")
                           + (f"; the first {limit} are shown." if len(hits) > limit else "."),
                "characters": [tidy({"card": c["id"], "name": c.get("name"), "description": c.get("look"),
                                     "picture": f"{APP_URL}{c['picture']}" if c.get("picture") else None,
                                     "in_movies": [m.get("name") for m in c.get("movies") or []],
                                     "voice": c.get("voice_name") or None, "star": bool(c.get("star"))}) for c in hits[:limit]]}
    card = next((c for c in cards if c["id"] == str(a.get("card") or "").strip()), None)
    if card is None:
        raise ToolError("Give the card id of a character (from action search) in card.")
    if action == "look":
        data, _ = get(card["picture"], raw=True)
        pic, mime = small_jpeg(data, PICTURE_SIZES.get(a.get("size") or "medium", 768))
        text = f"{card.get('name')}: {card.get('look')}"
        return Blocks([{"type": "text", "text": text}] + ([picture_block(pic, mime)] if pic else []))
    if action in ("star", "unstar"):
        post("/api/gallery/star", {"id": card["id"], "on": action == "star"})
        return {"summary": f"{card.get('name')} is {'starred: it stays at the top' if action == 'star' else 'no longer starred'}."}
    if action == "add_to_movie":
        p = find_movie(state(), a.get("movie"))
        r = post("/api/gallery/add", {"project": p["id"], "id": card["id"], "replace": bool(a.get("replace"))})
        return {"summary": (f"{r.get('name')} is in {r.get('movie')} now, with their description, picture and voice"
                            + (" (the movie's own character of that name took them over)." if r.get("replaced") else ".")
                            + " Name them in a shot's who or picture to draw them there.")}
    raise ToolError("action must be search, look, add_to_movie, star or unstar.")


def t_voices(a):
    action = a.get("action") or "list"
    if action == "list":
        st = state()
        nar = st.get("narrator") or {}
        maker = nar.get("maker") or {}
        return {"summary": (f"{len(nar.get('voices') or [])} narrator voices" + ("" if nar.get("ready") else f" ({nar.get('why')})")
                            + f", {len(nar.get('mine') or [])} of the user's own voices; the voice maker is "
                            + ("ready." if maker.get("ready") else f"not ready ({maker.get('why')}).")),
                "narrator_ready": bool(nar.get("ready")), "narrator_voices": nar.get("voices") or [],
                "your_voices": [tidy({"id": m.get("id"), "name": m.get("name"), "seconds": m.get("seconds"),
                                      "pitch_hz": m.get("pitch")}) for m in nar.get("mine") or []],
                "voice_maker_ready": bool(maker.get("ready")),
                "how_to_use": ("Narrator: change_movie narrator={on: true, voice: NAME}. A character's own voice: "
                               "change_character voice=NAME (and pitch). One line: change_shot spoken_by=NAME or a "
                               "character's name. Your own voices speak only when the voice maker is ready.")}
    if action == "make":
        if a.get("consent") not in ("my own voice", "the speaker said yes"):
            raise ToolError('A voice may only be made from the user\'s own voice, or from someone who has said yes to it. '
                            'Set consent to "my own voice" or "the speaker said yes", and only when that is true. Never '
                            'make a voice of a famous person, or from a film, a song or a recording found online.')
        name = str(a.get("name") or "").strip()
        if not name:
            raise ToolError("Give the new voice a name.")
        v = upload("/api/voices/make", a.get("recording_file"), AUDIO_EXT + (".mp4", ".mov", ".webm", ".aiff", ".aif"),
                   200_000_000, "recording", headers={"X-Consent": "yes", "X-Voice-Name": urllib.parse.quote(name)})
        return {"summary": f"Made the voice {v.get('name')} from {v.get('seconds')} seconds of the recording. Use it by its name.",
                "voice": tidy({"id": v.get("id"), "name": v.get("name"), "seconds": v.get("seconds"), "pitch_hz": v.get("pitch")})}
    if action in ("rename", "remove"):
        nar = state().get("narrator") or {}
        ref = str(a.get("voice") or "").strip()
        m = next((m for m in nar.get("mine") or [] if ref in (m.get("id"), m.get("name"))
                  or ref.lower() == str(m.get("name") or "").lower()), None)
        if m is None:
            raise ToolError(f"The user has no voice called {ref!r}. Only the user's own voices can be renamed or removed.")
        vid = m["id"].split(":", 1)[1]
        if action == "rename":
            if not str(a.get("name") or "").strip():
                raise ToolError("Give the new name in name.")
            post(f"/api/voices/{vid}", {"name": str(a["name"]).strip()})
            return {"summary": f"{m.get('name')} is now called {str(a['name']).strip()}."}
        if a.get("confirm") is not True:
            raise ToolError(f"Removing the voice {m.get('name')} needs confirm=true. Ask the user first.")
        post(f"/api/voices/{vid}/remove")
        return {"summary": f"The voice {m.get('name')} was put away."}
    raise ToolError("action must be list, make, rename or remove.")


def t_soundtrack(a):
    action = a.get("action")
    if action == "list_studio_pieces":
        try:
            pieces = get("/music/api/pieces").get("pieces") or []
        except NotFound:
            pieces = []
        return {"summary": f"{len(pieces)} pieces in the Music studio.",
                "pieces": [tidy({"piece": x.get("id"), "name": x.get("name"), "for_movie": x.get("movie") or None})
                           for x in pieces[:100]]}
    st = state()
    p = find_movie(st, a.get("movie"))
    pid = p["id"]
    if action == "use_file":
        upload(f"/api/project/{pid}/soundtrack", a.get("file"), AUDIO_EXT, 500_000_000, "music")
        return {"summary": f"{Path(str(a['file'])).name} now plays under {p.get('name')}. Put the finished movie together "
                           "again to hear it (make with what=\"finished_movie\")."}
    if action == "use_song":
        song_tools_missing()
        if a.get("confirm") is not True and (p.get("cast") or any((s.get("text") or "").strip() for s in p.get("shots") or [])):
            raise ToolError(f"Cutting the song into shots replaces {p.get('name')}'s shots, and the script writer may "
                            "change its name, look and characters too. Call again with confirm=true if that is what "
                            "the user wants (ask first), or use action use_file to only play the song under the movie.")
        refuse_unless_safe(st, bool(st.get("running")), a)   # listening is a job in the queue (it goes first)
        head = {"X-Begin": "1" if a.get("begin") else "0"}
        if a.get("language"):
            head["X-Language"] = str(a["language"])[:3]
        upload(f"/api/project/{pid}/song", a.get("file"), AUDIO_EXT, 300_000_000, "song", headers=head)
        return {"summary": "The song is in. Listening to it is the next job in the queue: it cuts the song into shots "
                           "and has the script writer fill them in (a few minutes). " + queue_note(st) + " Follow it "
                           "with get_movie." + (" Then everything is made by itself." if a.get("begin") else "")}
    if action == "use_studio_piece":
        piece = str(a.get("piece") or "").strip()
        if not piece:
            raise ToolError("Give the piece's id (from list_studio_pieces) in piece.")
        refuse_unless_safe(st, bool(st.get("running")), a)
        post(f"/api/project/{pid}/music/use", {"piece": piece})
        return {"summary": "The piece is queued to be recorded as this movie's music. " + queue_note(st)}
    if action == "remove":
        if a.get("confirm") is not True:
            raise ToolError("Taking the soundtrack away needs confirm=true. Ask the user first (the file stays in the movie's folder).")
        post(f"/api/project/{pid}/remove_soundtrack")
        return {"summary": f"{p.get('name')} has no soundtrack now."}
    raise ToolError("action must be use_file, use_song, use_studio_piece, list_studio_pieces or remove.")


def t_finished_movie(a):
    st = state()
    p = find_movie(st, a.get("movie"))
    pid = p["id"]
    action = a.get("action") or "where"
    if action == "put_together_again":
        post(f"/api/project/{pid}/captions/make")
        return {"summary": "Joining the videos into the finished movie again is queued (it waits for any pictures, videos "
                           "and sounds of this movie still in the queue). " + queue_note(st)}
    if action == "picture_book":
        r = post(f"/api/export/{pid}/book", timeout=300)
        book = DATA / "projects" / pid / "exports"
        found = sorted(book.glob("*_book/index.html"), key=lambda f: f.stat().st_mtime) if book.is_dir() else []
        return {"summary": "The picture book is made (the app also shows it in the Finder or File Explorer).",
                "file": str(found[-1]) if found else r.get("file")}
    if action != "where":
        raise ToolError("action must be where, put_together_again or picture_book.")
    fin = finished_view(p)
    others = []
    folder = DATA / "projects" / pid / "exports"
    if folder.is_dir():
        others = sorted((f.name for f in folder.iterdir() if f.suffix.lower() in (".mp4", ".srt") and f.name != p.get("movie")),
                        reverse=True)[:20]
    jobs = [j for j in st.get("jobs") or [] if j.get("project") == pid and j["status"] in ("waiting", "running")]
    said = (f"The finished movie is {fin.get('path') or fin['file']}." if fin else
            "This movie has no finished movie yet: make with what=\"everything\" makes it all, or what=\"finished_movie\" "
            "joins the videos that are made.")
    if jobs:
        said += f" {len(jobs)} job{'s' if len(jobs) != 1 else ''} of it are still in the queue."
    return {"summary": said, "finished_movie": fin, "other_exports": others or None,
            "folder": str(folder) if folder.is_dir() else None}


def t_delete_movie(a):
    if a.get("confirm") is not True:
        raise ToolError("Deleting a movie needs confirm=true. Ask the user first. (It goes to the app's trash folder, "
                        "and its jobs are cancelled.)")
    st = state()
    p = find_movie(st, a.get("movie"))
    post(f"/api/project/{p['id']}/delete")
    return {"summary": f"{p.get('name')} ({p['id']}) was moved to the app's trash folder ({DATA / 'trash'}) and its jobs "
                       "were cancelled. To bring it back, the user moves its folder back into projects and restarts the app."}


# ---------------------------------------------------------------- the tool list

def prop(kind, about, **more):
    return {"type": kind, "description": about, **more}


MOVIE = prop("string", "The movie: its id (like p1a2b3c4d) or its name.")
SHOT = prop("string", "The shot: its number (1 is the first) or its id.")
UNSURE = prop("boolean", "Only when the user has told you, in this conversation, that no film kit or other program is "
                         "using ComfyUI or the graphics chip right now. Never set it on your own.")
CONFIRM = prop("boolean", "Must be true to delete or remove. Ask the user first.")
SHOT_PROPS = {
    "picture": prop("string", "What we see in the first frame, in words: who is there by name, what they do, where, "
                              "where they look, the framing (wide shot, close-up...) and the time of day. 20 to 40 "
                              "words; no art style (that is the movie's look) and no text in the picture."),
    "who": {"type": "array", "items": {"type": "string"},
            "description": "The characters in the shot, by their names in the movie. Their pictures guide the drawing."},
    "motion": prop("string", "What moves during the shot and how the camera moves: one simple action."),
    "sounds": prop("string", "What we hear (sound effects), e.g. 'light rain, footsteps on cobblestones'. Optional."),
    "narration": prop("string", "The line read aloud (or printed, or shown as a caption) over the shot. 18 words at most."),
    "title": prop("string", "Big words over the picture, like CHAPTER ONE; words after a | are set smaller. Optional."),
    "spoken_by": prop("string", "Whose voice says the narration line: empty for the narrator, a character's name (their "
                                "own voice), or a voice's name from the voices tool."),
    "said_by": prop("string", "The character on screen whose lips move with the line (lip sync works with LTX 2.5 only)."),
    "lip_sync": prop("boolean", "false makes the line a voice from off screen; true (the default) lets the lips move with it."),
    "reply": prop("string", "An answer to the line, said by another character in the same shot. Optional."),
    "reply_spoken_by": prop("string", "Whose voice says the answer: a character's name or a voice's name."),
    "reply_by": prop("string", "The character on screen who answers."),
    "seconds": prop("integer", "How long the video is. Longer than 5 is made in 5-second parts.", enum=list(SECONDS)),
    "camera": prop("string", "How the camera moves. auto follows the motion words. Left alone the video model slowly "
                             "pushes in on almost every shot, so mix the moves.", enum=list(CAMERAS)),
    "starts_from": prop("string", "What the video starts from: picture (its own picture, made first), previous (the last "
                                  "frame of the shot before: the scene carries on), or text (the words alone).",
                        enum=list(STARTS)),
    "keep_light": prop("boolean", "For a shot that carries on from the one before: true keeps the light it starts with."),
}
TOOLS = {}


def tool(name, title, fn, about, props, required=(), read_only=False, destructive=False, idempotent=False):
    TOOLS[name] = {"fn": fn, "spec": {
        "name": name, "title": title, "description": about,
        "inputSchema": {"type": "object", "properties": props, "required": list(required)},
        "annotations": {"title": title, "readOnlyHint": read_only, "destructiveHint": destructive,
                        "idempotentHint": idempotent or read_only, "openWorldHint": False}}}


tool("studio_status", "Studio status", t_studio_status,
     "What Penguin Movie Studio is doing now, and what it can do: the queue mode (now, night or paused), the job being "
     "made with its progress, the jobs waiting and when all should be done, recent failures, whether ComfyUI (the "
     "picture and video engine) is busy with work that is not the app's own, whether other programs are at work "
     "(Blender, a film kit, a second ComfyUI) or ComfyUI crashed lately, how much memory is free, what is "
     "installed, and whether heavy work may start now. Call it first, and whenever you want to know how work is going. "
     "It changes nothing.",
     {"movie": prop("string", "Optional: show only the jobs of this movie (its id or name).")}, read_only=True)
tool("set_queue_mode", "Set the queue mode", t_set_queue_mode,
     'Choose when the queue works. "now": jobs start at once, one after another. "night": jobs start only between '
     'night_start and night_end (for example 22:00 to 07:00) and the computer is kept awake. "paused": nothing new '
     'starts; a job already running finishes. Switching to "now" (or to "night" inside the night hours) while jobs '
     "wait is refused when other work uses ComfyUI or the graphics chip, or memory is under pressure.",
     {"mode": prop("string", "now, night or paused.", enum=["now", "night", "paused"]),
      "night_start": prop("string", "Optional: when night mode starts, like 22:00."),
      "night_end": prop("string", "Optional: when night mode ends, like 07:00."),
      "user_says_nothing_else_is_running": UNSURE}, required=("mode",), idempotent=True)
tool("list_movies", "List movies", t_list_movies,
     "Every movie in the studio, newest first: its id, name, kind, shape, how many shots it has and how many of their "
     "pictures and videos are made, whether its finished movie file is there, and whether a script is being written "
     "for it. Use the id or the name with the other tools.",
     {"search": prop("string", "Optional: only movies whose name or idea contains these words.")}, read_only=True)
tool("get_movie", "Get a movie", t_get_movie,
     "Everything about one movie: its idea, its look, its settings (music, sounds, narrator, captions), its characters "
     "with their descriptions, pictures and voices, and its shots in order. Each shot shows: picture (what we see, in "
     "words), who is in it, motion, narration, title, camera, seconds, starts_from, whether its picture and video are "
     "made (with links), and its jobs. Also the finished movie's file. Shots are numbered from 1: use those numbers "
     "with change_shot, make and look_at_picture.",
     {"movie": MOVIE, "shots": prop("string", 'Optional: only some shots, like "3", "2-6" or "1,4,9". Default: all.')},
     required=("movie",), read_only=True)
tool("make_movie_from_idea", "Make a movie from an idea", t_make_movie_from_idea,
     "Start a new movie from an idea in plain words. The app's own script writer (a writing model on this computer) "
     "writes the title, the look, the characters and every shot. It starts at once, even when the queue is paused, and "
     "takes a few minutes: call get_movie until writing_script is false, then read the shots. With begin=true the app "
     "also queues every picture and video and the finished movie as soon as the script is written (many hours of "
     "work). With song_file it makes a music video cut to the user's own song instead. Refused while other work "
     "uses ComfyUI or the graphics chip, or memory is under pressure. To write the shots yourself instead, use create_movie.",
     {"idea": prop("string", "What the movie is about, in a sentence or a paragraph."),
      "kind": prop("string", "What it is. Default movie.", enum=list(KINDS)),
      "shape": prop("string", "wide (16:9), tall (9:16, for phones) or square. Default wide.", enum=list(SHAPES)),
      "seconds": prop("integer", "The whole movie's length in seconds, up to 600. Default 30."),
      "shot_seconds": prop("integer", "Each shot's length. Default 5.", enum=list(SECONDS)),
      "music": prop("string", 'Music written for it, in this style; "none" (the default) for no music. "song" is a sung '
                              "song (needs the Songs kit).", enum=list(MUSIC_STYLES) + ["none"]),
      "writer_model": prop("string", "Optional: which writing model writes it (studio_status lists them)."),
      "begin": prop("boolean", "true: queue every picture, video and the finished movie as soon as the script is written."),
      "song_file": prop("string", "Optional: the full path of the user's own song on this computer, to make a music "
                                  "video cut to it (kind music, or commercial for a voiceover). The shots then follow "
                                  "the song, so seconds and shot_seconds are not used."),
      "language": prop("string", "With song_file: the language of the words, like en or es (optional)."),
      "user_says_nothing_else_is_running": UNSURE}, required=("idea",))
tool("create_movie", "Create a movie", t_create_movie,
     "Make a new movie and write it yourself, without the app's script writer. Give a name, and as much as you like "
     "of: its look (one sentence of visual style, added to every shot), its characters (a name and a one-sentence "
     "visual description each), and its shots in order. Write each shot's picture as what the camera sees in the "
     "first frame (20 to 40 words, characters called by their names), its motion as one simple action and how the "
     "camera moves, and its narration as one short line. Nothing is made yet: use make next.",
     {"name": prop("string", "The movie's name."),
      "kind": prop("string", "What it is. Default movie.", enum=list(KINDS)),
      "shape": prop("string", "wide, tall or square. Default wide.", enum=list(SHAPES)),
      "look": prop("string", "The visual style of the whole movie in one sentence: medium or art style, lighting, colours."),
      "idea": prop("string", "Optional: what it is about, kept with the movie."),
      "characters": {"type": "array", "description": "The characters, at most 20.", "items": {
          "type": "object", "required": ["name"], "properties": {
              "name": prop("string", "One or two words, used in the shots."),
              "description": prop("string", "One sentence of plain visual facts that reads well after '<name> is': what "
                                            "it is, age or size, build, colours, clothing, one distinctive feature."),
              "voice": prop("string", "Optional: a voice for their lines (the voices tool lists them)."),
              "pitch": prop("number", "Optional: 0.7 (lower) to 1.8 (higher); 1 is the voice as it is.")}}},
      "shots": {"type": "array", "description": "The shots in order.",
                "items": {"type": "object", "properties": SHOT_PROPS}}}, required=("name",))
tool("change_movie", "Change a movie's settings", t_change_movie,
     "Change a movie's settings: its name, look, idea, shape, whether videos are made, fast or best video, whether "
     "character pictures are used, the music (on, style, a note on the mood), the sounds of the shots, the narrator "
     "(on, voice, how far the music dips under the voice), the captions on the movie, and words the voices should say "
     "differently. Only what you give is changed. A change shows in the finished movie once it is put together again.",
     {"movie": MOVIE, "name": prop("string", "A new name."),
      "look": prop("string", "The visual style of the whole movie, added to every shot."),
      "idea": prop("string", "What it is about."), "shape": prop("string", "wide, tall or square.", enum=list(SHAPES)),
      "make_videos": prop("boolean", "false makes pictures only (a picture book)."),
      "speed": prop("string", "fast or best: only for the Wan 2.2 5B video model with its fast add-on.", enum=["fast", "best"]),
      "character_pictures": prop("boolean", "true draws every shot from its characters' pictures, so they look the same."),
      "music": {"type": "object", "description": "Music written for the movie.", "properties": {
          "on": prop("boolean", "Music under the finished movie."),
          "style": prop("string", "The style.", enum=list(MUSIC_STYLES)),
          "note": prop("string", "How it should feel, e.g. 'tense, a slow build, a hopeful ending'.")}},
      "sounds": {"type": "object", "description": "The sounds of each shot, under the music.", "properties": {
          "on": prop("boolean", "Sounds on."), "level": prop("string", "How loud.", enum=list(LEVELS))}},
      "narrator": {"type": "object", "description": "The narration lines read aloud over the movie.", "properties": {
          "on": prop("boolean", "Read the lines aloud."), "voice": prop("string", "The narrator's voice (the voices tool lists them)."),
          "music": prop("string", "How far the music dips while a line is read.", enum=list(LEVELS))}},
      "captions": {"type": "object", "description": "The narration lines shown on the movie.", "properties": {
          "on": prop("boolean", "Show captions."), "style": prop("string", "The look.", enum=list(CAPTION_STYLES)),
          "size": prop("string", "The size.", enum=list(CAPTION_SIZES)),
          "place": prop("string", "Where.", enum=list(CAPTION_PLACES))}},
      "say_it_like_this": {"type": "object", "additionalProperties": {"type": "string"},
                           "description": 'Words the voices read differently from how they are written, e.g. '
                                          '{"Comedeez": "Comma deez"}. An empty value removes a word.'}},
     required=("movie",), idempotent=True)
tool("change_shot", "Change a shot", t_change_shot,
     'Change one shot of a movie, or add, move or delete shots. action "update" (the default) changes only the fields '
     'you give. "add" makes a new shot after the one named in shot (or at the end) with your fields. "continue_scene" '
     "adds a shot right after this one that starts on the last frame of its video, so the scene carries on past five "
     'seconds (give it the new motion). "move_earlier" and "move_later" move it one place. "older_picture", '
     '"newer_picture", "older_video" and "newer_video" switch between versions already made. "delete" removes the '
     "shot and needs confirm=true. A changed shot keeps its picture and video until you make them again.",
     {"movie": MOVIE, "shot": SHOT,
      "action": prop("string", "What to do. Default update.", enum=["update", "add", "continue_scene", "move_earlier",
                                                                     "move_later", "older_picture", "newer_picture",
                                                                     "older_video", "newer_video", "delete"]),
      **SHOT_PROPS, "confirm": CONFIRM}, required=("movie",))
tool("change_character", "Change a character", t_change_character,
     "Add or change a character of a movie. A character has a name and a description: one sentence of plain visual "
     "facts (what it is, age or size, build, colours, clothing, one distinctive feature), used in every shot it is in. "
     'action "update" (the default) changes the character named in character; "add" adds one; "make_picture" queues '
     "a new picture of the character (the shots they are in are then drawn from it); \"older_picture\" and "
     '"newer_picture" switch between their pictures; "remove_picture" and "remove" (out of the movie) need '
     "confirm=true. voice and pitch give the character a voice of their own for their lines. picture_file uses a "
     "picture on this computer as their picture.",
     {"movie": MOVIE, "character": prop("string", "The character's name or id (for add: the new name)."),
      "action": prop("string", "What to do. Default update.", enum=["update", "add", "make_picture", "older_picture",
                                                                     "newer_picture", "remove_picture", "remove"]),
      "name": prop("string", "update: a new name. add: the name."),
      "description": prop("string", "One sentence of plain visual facts."),
      "voice": prop("string", "Their own voice (the voices tool lists them); empty for none."),
      "pitch": prop("number", "0.7 (lower) to 1.8 (higher); 1 is the voice as it is."),
      "picture_file": prop("string", "The full path of a picture on this computer (PNG, JPEG, WebP or HEIC) to use as theirs."),
      "confirm": CONFIRM, "user_says_nothing_else_is_running": UNSURE}, required=("movie",))
tool("make", "Make pictures, videos or everything", t_make,
     "Queue work for a movie. It returns at once: the app's queue then does one job at a time (a picture takes "
     'minutes, a video 5 to 20 minutes or more). what: "everything" = every missing picture and video, the music, '
     'sounds and narration where they are switched on, then the finished movie; "pictures" and "videos" = the missing '
     'ones, or new versions for the shots listed in shots; "character_pictures" = the missing character pictures, or '
     'new ones for those listed in characters; "narration" = the lines read aloud; "sounds" = the sounds of each shot; '
     '"music" = music written for the movie; "finished_movie" = join the videos into the finished movie again; '
     '"remake" = draw every shot with a character again from the character pictures (without confirm=true it only '
     "says what would be made). Refused while other work uses ComfyUI or the graphics chip, or memory is under pressure; while the "
     "queue is paused the work just waits. Follow it with studio_status.",
     {"movie": MOVIE, "what": prop("string", "What to make.", enum=list(MAKE_WHATS)),
      "shots": {"type": "array", "items": {"type": ["integer", "string"]},
                "description": "Optional: only these shots (numbers or ids). Shots that already have one get a new version."},
      "characters": {"type": "array", "items": {"type": "string"},
                     "description": "Optional, for character_pictures: these characters (names or ids) get a new picture."},
      "again": prop("boolean", "For narration and sounds: make every shot's again, not only the missing ones."),
      "confirm": prop("boolean", "For remake: true does it (ask the user first)."),
      "user_says_nothing_else_is_running": UNSURE}, required=("movie", "what"))
tool("manage_queue", "Manage the queue", t_manage_queue,
     "Look after jobs in the queue (their ids are in studio_status and get_movie). action \"cancel\" stops a waiting "
     "or running job (a finished one is taken off the list); \"retry\" runs a failed or cancelled job again; "
     '"move_to_front" makes a waiting job the next one; "cancel_movie" cancels every waiting and running job of a '
     'movie; "retry_movie" retries every failed and cancelled job of a movie. Retrying starts work, so it is refused '
     "while other work uses ComfyUI or the graphics chip, or memory is under pressure.",
     {"action": prop("string", "What to do.", enum=["cancel", "retry", "move_to_front", "cancel_movie", "retry_movie"]),
      "job": prop("string", "The job's id (like j1a2b3c4d), for cancel, retry and move_to_front."),
      "movie": prop("string", "The movie (id or name), for cancel_movie and retry_movie."),
      "user_says_nothing_else_is_running": UNSURE}, required=("action",))
tool("look_at_picture", "Look at a picture", t_look_at_picture,
     "See a picture yourself, to check it before filming or after: a shot's picture (kind picture, the default), the "
     "frame a carried-on shot's video starts from (start_frame), a shot's picture with its narration and title drawn "
     "on it as in the movie (with_words), frames of a shot's video (video: its first, middle and last frame, or one at "
     "at_seconds), or a character's picture (give character instead of shot). Returns small JPEG images.",
     {"movie": MOVIE, "shot": SHOT, "character": prop("string", "A character's name or id, instead of shot."),
      "kind": prop("string", "Which picture of the shot. Default picture.", enum=["picture", "start_frame", "with_words", "video"]),
      "at_seconds": prop("number", "For kind video: one frame at this second instead of three."),
      "size": prop("string", "small (512), medium (768, the default) or large (1024 pixels).", enum=list(PICTURE_SIZES))},
     required=("movie",), read_only=True)
tool("characters_gallery", "Characters gallery", t_characters_gallery,
     'The Characters gallery: every character with a picture, from every movie, to use again. action "search" (the '
     'default) lists them, or those whose name, description or movie match search. "look" shows one\'s picture. '
     '"add_to_movie" copies one (its card from search) into a movie with its name, description, picture and voice; '
     "if that movie already has a character of that name, replace=true gives it this description and picture. "
     '"star" and "unstar" keep favourites at the top.',
     {"action": prop("string", "What to do. Default search.", enum=["search", "look", "add_to_movie", "star", "unstar"]),
      "search": prop("string", "Words to look for (all of them must match)."),
      "card": prop("string", "The character's card id, from search."),
      "movie": prop("string", "For add_to_movie: the movie (id or name)."),
      "replace": prop("boolean", "For add_to_movie: give the movie's own character of the same name this look."),
      "limit": prop("integer", "For search: at most this many (default 30)."),
      "size": prop("string", "For look: small, medium or large.", enum=list(PICTURE_SIZES))})
tool("voices", "Voices", t_voices,
     'The voices that can speak a movie\'s lines. action "list" (the default): the narrator voices on this computer, '
     "the user's own voices, and whether the voice maker is ready. A voice is used through change_movie "
     '(narrator.voice), change_character (voice) or change_shot (spoken_by). action "make" makes a new voice from a '
     "recording of 10 to 30 seconds of someone speaking: ONLY from the user's own voice, or from a person who has said "
     "yes to having their voice made. Never from a famous person, a film, a song, or anyone who has not agreed; set "
     'consent to say which it is. "rename" and "remove" (needs confirm) work on the user\'s own voices.',
     {"action": prop("string", "What to do. Default list.", enum=["list", "make", "rename", "remove"]),
      "name": prop("string", "make: the new voice's name. rename: the new name."),
      "recording_file": prop("string", "make: the full path of a recording on this computer (10 to 30 seconds of speech)."),
      "consent": prop("string", "make: whose voice it is. Only ever one of these, and only when it is true.",
                      enum=["my own voice", "the speaker said yes"]),
      "voice": prop("string", "rename and remove: one of the user's own voices (name or id)."),
      "confirm": CONFIRM})
tool("soundtrack", "Song and soundtrack", t_soundtrack,
     'Music files for a movie. action "use_file": a music file on this computer (mp3, m4a, wav, aac, flac or ogg) '
     'plays under the whole movie. "use_song": the user\'s own song (for a music video) or voiceover (for a '
     "commercial): the app listens to it, cuts it into shots on the words and has the script writer fill them in. "
     "That replaces the movie's shots, so for a movie that has some it needs confirm=true; it needs the song tools set "
     "up in the app, and it is refused while other work uses ComfyUI or the graphics chip, or memory is under pressure. "
     '"list_studio_pieces" '
     'lists the pieces in the Music studio; "use_studio_piece" records one as the movie\'s music. "remove" takes the '
     'soundtrack away (needs confirm). To have music written for the movie, use make with what="music".',
     {"movie": prop("string", "The movie (id or name). Not needed for list_studio_pieces."),
      "action": prop("string", "What to do.", enum=["use_file", "use_song", "list_studio_pieces", "use_studio_piece", "remove"]),
      "file": prop("string", "use_file and use_song: the full path of the sound file on this computer."),
      "piece": prop("string", "use_studio_piece: the piece's id from list_studio_pieces."),
      "begin": prop("boolean", "use_song: make everything by itself once the shots are written."),
      "language": prop("string", "use_song: the language of the words, like en or es (optional)."),
      "confirm": prop("boolean", "remove: must be true to take the soundtrack away. use_song: must be true when the "
                                 "movie already has shots, because they are replaced. Ask the user first."), "user_says_nothing_else_is_running": UNSURE}, required=("action",))
tool("finished_movie", "Finished movie", t_finished_movie,
     'The finished movie file. action "where" (the default) says whether it is made and gives its full path on this '
     'computer, a link that plays it, and the other exports. "put_together_again" queues joining the videos into the '
     'finished movie again, with the latest music, voices and captions. "picture_book" makes the pictures and '
     "narration into a picture-book web page (the app also opens its folder in the Finder or File Explorer).",
     {"movie": MOVIE, "action": prop("string", "What to do. Default where.", enum=["where", "put_together_again", "picture_book"])},
     required=("movie",))
tool("delete_movie", "Delete a movie", t_delete_movie,
     "Delete a whole movie project. It is moved to the app's trash folder (data/trash), not erased, and its jobs are "
     "cancelled. Needs confirm=true: ask the user first.",
     {"movie": MOVIE, "confirm": CONFIRM}, required=("movie",), destructive=True)


# ---------------------------------------------------------------- the protocol

def result_of(out):
    if isinstance(out, Blocks):
        return {"content": list(out)}
    text = out if isinstance(out, str) else json.dumps(out, indent=1, ensure_ascii=False)
    return {"content": [{"type": "text", "text": text}]}


def call_tool(params):
    name = (params or {}).get("name")
    args = (params or {}).get("arguments") or {}
    t = TOOLS.get(name)
    if t is None:
        raise RpcError(-32602, f"Unknown tool: {name}")
    if not isinstance(args, dict):
        raise RpcError(-32602, "arguments must be an object")
    missing = [k for k in t["spec"]["inputSchema"]["required"] if args.get(k) in (None, "")]
    try:
        if missing:
            raise ToolError("Missing: " + ", ".join(missing) + ".")
        return result_of(t["fn"](args))
    except ToolError as e:
        return {"content": [{"type": "text", "text": str(e)}], "isError": True}
    except Exception as e:
        log(f"{name} failed:\n" + traceback.format_exc())
        return {"content": [{"type": "text", "text": f"Something went wrong in the MCP server: {type(e).__name__}: {e}"}],
                "isError": True}


def handle(msg):
    """One JSON-RPC message in, its answer out (None for a notification)."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
                "error": {"code": -32600, "message": "Invalid Request"}}
    method, mid = msg.get("method"), msg.get("id")
    asks = "id" in msg
    if method is None or not asks:   # an answer to a request (this server sends none), or a notification
        return None
    params = msg.get("params") or {}
    try:
        if method == "initialize":
            asked = str(params.get("protocolVersion") or "")
            return {"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": dict(SERVER), "instructions": INSTRUCTIONS}}
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": [t["spec"] for t in TOOLS.values()]}}
        if method == "tools/call":
            return {"jsonrpc": "2.0", "id": mid, "result": call_tool(params)}
        if method in ("resources/list", "resources/templates/list", "prompts/list"):   # some clients ask anyway
            key = {"resources/list": "resources", "resources/templates/list": "resourceTemplates"}.get(method, "prompts")
            return {"jsonrpc": "2.0", "id": mid, "result": {key: []}}
        if method == "logging/setLevel":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        raise RpcError(-32601, f"Method not found: {method}")
    except RpcError as e:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": e.code, "message": e.message}}
    except Exception as e:
        log(f"{method} failed:\n" + traceback.format_exc())
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": f"Internal error: {e}"}}


WRITE = threading.Lock()


def send(msg):
    line = json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    with WRITE:
        try:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
        except (BrokenPipeError, ValueError, OSError):   # the client has gone
            pass


def answer(msg):
    reply = handle(msg)
    if reply is not None:
        send(reply)


def serve():
    log(f"ready (MCP over standard input and output); the app is expected at {APP_URL}")
    pool = ThreadPoolExecutor(max_workers=4)   # a slow call does not hold up pings and quick calls
    for raw in sys.stdin.buffer:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        if isinstance(msg, list):   # a batch (MCP 2025-03-26): answered together
            replies = [r for r in (handle(m) for m in msg) if r is not None]
            if not msg:
                send({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
            elif replies:
                send(replies)
        elif isinstance(msg, dict) and msg.get("method") == "tools/call":
            pool.submit(answer, msg)
        else:
            answer(msg)
    pool.shutdown(wait=True)
    log("the client closed the connection; stopping")


# ---------------------------------------------------------------- self-test (no app, no graphics chip)

def tiny_png(w=40, h=24):
    rows = b"".join(b"\x00" + b"".join(bytes((x * 6 % 256, y * 10 % 256, 160)) for x in range(w)) for y in range(h))
    chunk = lambda kind, body: struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def self_test():
    """Try the protocol and the tools' own checks without the app. Prints what passed; 0 when everything did."""
    global APP_URL, TEST_MEMORY, TEST_PROGRAMS, DATA
    with socket.socket() as s:   # a port where nothing answers, so no app is ever touched
        s.bind(("127.0.0.1", 0))
        APP_URL = f"http://127.0.0.1:{s.getsockname()[1]}"
    results = []

    def check(what, ok, detail=""):
        results.append(bool(ok))
        print(("  pass  " if ok else "  FAIL  ") + what + (f"   {detail}" if detail else ""), flush=True)

    r = handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "self-test", "version": "1"}}})
    check("initialize answers with the version asked for", r["result"]["protocolVersion"] == "2025-06-18"
          and "tools" in r["result"]["capabilities"], r["result"]["protocolVersion"])
    r = handle({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}})
    check("an unknown version gets the newest this server speaks", r["result"]["protocolVersion"] == PROTOCOLS[0])
    check("a notification gets no answer", handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None)
    check("ping", handle({"jsonrpc": "2.0", "id": 3, "method": "ping"}).get("result") == {})
    r = handle({"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
    tools = r["result"]["tools"]
    bad = [t["name"] for t in tools if t["inputSchema"].get("type") != "object" or not t["description"]
           or not set(t["inputSchema"]["required"]) <= set(t["inputSchema"]["properties"])]
    check("tools/list: every tool has a description and a sound schema", tools and not bad,
          f"{len(tools)} tools" + (f", bad: {bad}" if bad else ""))
    r = handle({"jsonrpc": "2.0", "id": 5, "method": "no/such/method"})
    check("an unknown method is an error", r.get("error", {}).get("code") == -32601)
    r = handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "no_such_tool", "arguments": {}}})
    check("an unknown tool is an error", r.get("error", {}).get("code") == -32602)
    r = handle({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "studio_status", "arguments": {}}})
    text = r["result"]["content"][0]["text"]
    check("without the app, a tool says so plainly", r["result"].get("isError") and "not answering" in text, text[:90])
    r = handle({"jsonrpc": "2.0", "id": 8, "method": "tools/call",
                "params": {"name": "delete_movie", "arguments": {"movie": "anything"}}})
    text = r["result"]["content"][0]["text"]
    check("deleting needs confirm", r["result"].get("isError") and "confirm" in text, text[:90])
    r = handle({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                "params": {"name": "voices", "arguments": {"action": "make", "name": "x", "recording_file": "x.wav"}}})
    text = r["result"]["content"][0]["text"]
    check("a voice is not made without consent", r["result"].get("isError") and "consent" in text, text[:90])
    mem = memory()
    check("the memory can be read", mem["pressure"] in ("normal", "warning", "critical"), mem["text"])
    real, TEST_MEMORY = TEST_MEMORY, "normal"
    real_programs, real_data, TEST_PROGRAMS = TEST_PROGRAMS, DATA, ""   # no other programs, and no ComfyUI log yet
    DATA = Path(tempfile.mkdtemp(prefix="penguin-mcp-self-test-"))
    calm = {"comfy": "up", "jobs": [], "comfy_queue": {"running": 0, "waiting": 0, "others": 0, "others_ended": None}}
    check("heavy work may start when all is calm", heavy_check(calm, True) is None)
    check("work that only waits in the queue needs no check",
          heavy_check({**calm, "comfy_queue": {**calm["comfy_queue"], "others": 1}}, False) is None)
    busy = {**calm, "comfy_queue": {**calm["comfy_queue"], "others": 1}}
    check("refused while ComfyUI runs work of others, whatever the user says",
          "not the app's own" in (heavy_check(busy, True, user_says=True) or ""))
    between = {**calm, "comfy_queue": {**calm["comfy_queue"], "others_ended": 300}}
    check("refused just after work of others (a film kit between clips), unless the user says nothing else runs",
          "finished work" in (heavy_check(between, True) or "") and heavy_check(between, True, user_says=True) is None)
    older = {"comfy": "up", "jobs": []}
    check("an older app is refused unless the user says nothing else runs",
          "older" in (heavy_check(older, True) or "") and heavy_check(older, True, user_says=True) is None)
    TEST_MEMORY = "warning"
    check("refused when memory is under pressure and the app makes nothing, whatever the user says",
          "pressure" in (heavy_check(calm, True, user_says=True) or ""))
    check("the app's own job in progress explains the memory, so more may wait behind it",
          heavy_check({**calm, "jobs": [{"status": "running"}]}, True) is None)
    TEST_MEMORY = "normal"
    logf = DATA / "comfyui.log"
    logf.write_text("Starting server\nTo see the GUI go to: http://127.0.0.1:8188\ngot prompt\n"
                    "Fatal Python error: Segmentation fault\n\nStack (most recent call first):\n", encoding="utf-8")
    crash = comfy_crash()
    check("a crash at the end of ComfyUI's log is seen",
          crash and crash["what"] == "Fatal Python error: Segmentation fault", crash and crash["what"])
    check("just after ComfyUI crashed, heavy work waits unless the user says nothing else runs",
          "crash" in (heavy_check(calm, True) or "") and heavy_check(calm, True, user_says=True) is None)
    long_ago = time.time() - CRASH_QUIET - 60
    os.utime(logf, (long_ago, long_ago))
    check("half an hour after the crash heavy work may start again", heavy_check(calm, True) is None)
    with open(logf, "a", encoding="utf-8") as fh:
        fh.write("Starting server\nTo see the GUI go to: http://127.0.0.1:8188\n")
    check("a ComfyUI started again after its crash counts as no crash", comfy_crash() is None)
    lines = ["1 /sbin/launchd", f"{os.getpid()} python mcp_server.py --self-test",
             "62194 /Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup -P render_views.py",
             "62200 /Applications/Blender 4.2.app/Contents/MacOS/Blender",
             "62300 /bin/zsh storyboard/data/demos/my-film/night.sh",
             "62400 /bin/zsh ./film.sh", "62450 python3 storyboard/data/demos/worlds/tests/kit/serve.py 8000",
             "62500 tail -f storyboard/data/demos/my-film/film.log",
             "63881 .venv/bin/python main.py --port 8188", "63990 /opt/x/ComfyUI/.venv/bin/python main.py --port 8198"]
    folders = {62400: str(DATA / "demos" / "weekly"), 63881: "/opt/y/ComfyUI"}
    progs = other_programs("up", lines, folders)
    by = {p["pid"] if isinstance(p["pid"], int) else "comfy": p for p in progs}
    check("Blender rendering, kit scripts and a second ComfyUI are seen; an open Blender only as maybe at work",
          by.get(62194, {}).get("hard") is True and by.get(62200, {}).get("hard") is False
          and by.get(62300, {}).get("hard") is True and by.get(62400, {}).get("hard") is True
          and by.get("comfy", {}).get("hard") is True and not {1, 62450, 62500} & set(by),
          "; ".join(p["what"] for p in progs))
    check("one ComfyUI is the app's own; a ComfyUI while the app's is down is not",
          not other_programs("starting", lines[8:9], folders) and other_programs("down", lines[8:9], folders))
    TEST_PROGRAMS = "\n".join(lines)
    check("refused while another program is at work, whatever the user says",
          "Blender rendering" in (heavy_check(calm, True, user_says=True) or ""))
    TEST_PROGRAMS = lines[3]   # only Blender, open with a window
    check("an open Blender holds heavy work until the user says nothing else runs",
          "may be rendering" in (heavy_check(calm, True) or "") and heavy_check(calm, True, user_says=True) is None)
    TEST_PROGRAMS = None
    listed = other_programs("up")
    check("the programs at work on this computer can be listed", isinstance(listed, list),
          f"{len(listed)} at work beside the app" + (f", the first: {listed[0]['what']}" if listed else ""))
    TEST_MEMORY = real
    shutil.rmtree(DATA, ignore_errors=True)
    TEST_PROGRAMS, DATA = real_programs, real_data
    pic, mime = small_jpeg(tiny_png(), 32)
    check("a picture is made small", pic is not None and mime in ("image/jpeg", "image/png"),
          f"{mime}, {len(pic or b'')} bytes")
    print(f"{sum(results)} of {len(results)} self-test checks passed.", flush=True)
    return 0 if all(results) else 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):   # UTF-8 whatever the console's code page, so no name in any language stops it
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            pass
    if os.name == "nt" and not sys.flags.utf8_mode:
        os.environ["PYTHONUTF8"] = "1"   # file names and paths in any language (the app's files are UTF-8 too)
    if "--self-test" in sys.argv:
        raise SystemExit(self_test())
    try:
        serve()
    except KeyboardInterrupt:
        pass
