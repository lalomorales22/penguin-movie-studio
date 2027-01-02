#!/usr/bin/env python3
"""Start the app on throw-away data and try what can be tried without a graphics card or any model files.

Written for the Windows version (GitHub's Windows machines run it after every change), but it runs the same way
on a Mac. Run it with the engine's own Python from the app's folder:

    ComfyUI\\.venv\\Scripts\\python.exe windows\\check.py --engine      (Windows)
    ComfyUI/.venv/bin/python windows/check.py                          (Mac)

What it tries: the app starts and answers; the pages and their script files are served as what they are;
LilyPond engraves a score and writes down its dynamics; a hidden browser turns that score into an audio file;
ffmpeg joins two test clips into a movie through the app's own queue; a caption and a title are drawn onto
that movie and a .srt file is written beside it; a scene is carried on from a clip's last frame (the new shot,
the frame it starts from, and the finishing of a continued clip: first frame dropped, light kept steady); Take
over (the play page, a move made from a paused frame by the stand-in, its path saved as one movie); Worlds (the
page, its files and its link in every top bar, which shot a paused second of a movie is and who is in it, also
for a film put together outside the app, and a play kept, read back and removed; a shot's place made into a world by
the stand-in through the app's queue, opened from the movie, renamed and removed; and the maker's search for the shot's
picture in a painted one, with the engine's numpy and scipy; a film of shots of many lengths found by its pictures,
and a character like none of the built ones brought in as a paper cutout of its picture); a
picture of your own becomes a character picture; a line of your own (a sound file) is heard in the movie; a voice
is made from a recording, and not without a yes; without the voice maker the page says so plainly; the MCP server
for AI apps passes its self-test and answers its read-only tools about the test movie; the Models page reads this
computer's drives; a second copy of the app steps aside; the keep-awake helper runs. With --engine the app also starts the picture and video engine
(on the processor, which is enough to see that it starts) and the engine is asked for the app's own add-on.

More options are there for GitHub's machines, which are thrown away after each run:
  --claude     Claude Code has to be found (the workflow installs it first)
  --ollama     Ollama has to be found and running (setup installs it)
  --gguf       the engine has to load the GGUF add-on (setup -Gguf installs it)
  --voice      the narrator has to read two lines aloud and the movie has to carry them (needs the Narrator voices
               kit, which only works on Apple silicon Macs so far)
  --download   really download from Hugging Face through the Models page: the Fast video add-on (332 MB) into the
               engine's models folder, and then the start of the Video kit, which is stopped after a few megabytes
               to see that stopping works. Do not use it on a computer you keep: it leaves those files there.

What it cannot try: drawing a picture or filming a clip. That needs the models and a graphics card.
Without --download nothing is left behind (--keep keeps the data folder, to look at what was made).
"""
import base64
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "storyboard"

if os.name == "nt" and not sys.flags.utf8_mode:  # the app's files are UTF-8 (see the top of storyboard/app.py)
    os.environ["PYTHONUTF8"] = "1"
    raise SystemExit(subprocess.call([sys.executable, *sys.argv]))

ENGINE = "--engine" in sys.argv
KEEP = "--keep" in sys.argv
CLAUDE = "--claude" in sys.argv
OLLAMA = "--ollama" in sys.argv
GGUF = "--gguf" in sys.argv
VOICE = "--voice" in sys.argv
DOWNLOAD = "--download" in sys.argv
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
RESULTS = []
SCORE = r'''\version "2.24.0"
\header { title = "Check" }
\score {
  \new Staff \with { instrumentName = "Piano" midiInstrument = "acoustic grand" } {
    \tempo 4 = 120
    c'4\p\< d' e' f' | g'1\f
  }
  \layout { }
  \midi { }
}
'''


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def say(ok, what, detail=""):
    RESULTS.append((ok, what))
    print(("  pass  " if ok else "  FAIL  ") + what + (("   " + str(detail)) if detail else ""), flush=True)


def check(what):
    """Run one check: the function returns a short detail to print, or raises with the reason it failed."""
    def wrap(fn):
        began = time.time()
        took = lambda: f"   [{time.time() - began:.0f} s]"
        try:
            detail = fn() or ""
            say(True, what, detail + took())
        except Exception as e:
            say(False, what, f"{type(e).__name__}: {e}"[:900] + took())
        return fn
    return wrap


def stop(proc):
    """Stop a program together with whatever it started. Windows stops a program without letting it tidy up, so
    the engine the app started would stay behind; there the whole family is stopped by name of its parent."""
    if proc is None or proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        proc.terminate()
    try:
        proc.wait(20)
    except subprocess.TimeoutExpired:
        proc.kill()


class Web:
    def __init__(self, port):
        self.url = f"http://127.0.0.1:{port}"

    def get(self, path, timeout=30, raw=False):
        with OPENER.open(self.url + path, timeout=timeout) as r:
            body = r.read()
            return (body, r.headers.get("Content-Type", "")) if raw else json.loads(body)

    def post(self, path, obj=None, data=None, headers=None, timeout=60):
        body = data if data is not None else json.dumps(obj or {}).encode()
        req = urllib.request.Request(self.url + path, data=body,
                                     headers={"Content-Type": "application/json", "X-Storyboard": "1", **(headers or {})})
        try:
            with OPENER.open(req, timeout=timeout) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")

    def project(self, pid):
        return next(p for p in self.get("/api/state")["projects"] if p["id"] == pid)


def ffmpeg(*args):
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("ffmpeg is not on the PATH")
    r = subprocess.run([exe, "-y", "-v", "error", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError("ffmpeg: " + r.stderr[-300:])


def seconds(path):
    exe = shutil.which("ffprobe") or str(Path(shutil.which("ffmpeg")).with_name("ffprobe"))
    r = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return float(r.stdout.strip() or 0)


def prepare(data):
    """A finished little project: two shots, each with a picture and a one-second clip, and one character."""
    pid, media = "pc0ffee01", data / "projects" / "pc0ffee01" / "media"
    media.mkdir(parents=True)
    shots = []
    for n, colour in enumerate(("teal", "orange"), 1):
        sid = f"sc0ffee{n:02d}"
        ffmpeg("-f", "lavfi", "-i", f"color=c={colour}:size=832x480:rate=24", "-frames:v", "1", str(media / f"{sid}_image_1.png"))
        ffmpeg("-f", "lavfi", "-i", f"testsrc=size=832x480:rate=24", "-t", "1", "-pix_fmt", "yuv420p", "-c:v", "libx264",
               str(media / f"{sid}_video_1.mp4"))
        shots.append({"id": sid, "text": f"A {colour} test card", "motion": "", "caption": "", "who": [], "seconds": 1,
                      "start_from": "picture", "image": f"{sid}_image_1.png", "images": [f"{sid}_image_1.png"],
                      "video": f"{sid}_video_1.mp4", "videos": [f"{sid}_video_1.mp4"]})
    project = {"id": pid, "name": "Check: café “quotes”", "kind": "other", "shape": "wide", "style": "", "idea": "",
               "cast": [{"id": "cc0ffee01", "name": "Pip", "look": "a small felt penguin"}], "refs": False, "seed": 1,
               "created": time.time(), "shots": shots, "make_videos": True, "music": {"on": False, "style": "film", "note": ""}}
    (media.parent / "project.json").write_text(json.dumps(project, indent=1, ensure_ascii=False), encoding="utf-8")
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=640x480:rate=1", "-frames:v", "1", str(data / "own.jpg"))
    return pid


def prepare_film(data):
    """A film put together outside the app, the way a film kit does it: three shots of one second that list no
    clips, and a three-second movie in the project's exports. Worlds has to find the paused shot in it all the same,
    and its characters are named and described as the built ones are."""
    pid, home = "pc0ffee02", data / "projects" / "pc0ffee02"
    (home / "media").mkdir(parents=True)
    (home / "exports").mkdir()
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=832x480:rate=24", "-t", "3", "-pix_fmt", "yuv420p", "-c:v", "libx264",
           str(home / "exports" / "film.mp4"))
    cast = [{"id": "cc0ffee11", "name": "Randall", "look": "a matte peach egg-shaped penguin with wide yellow eyes"},
            {"id": "cc0ffee12", "name": "Wellingtons", "look": "a huddle of six small blob creatures of thick paint"},
            {"id": "cc0ffee13", "name": "Bramble", "look": "an old, big chubby creature of glossy poured acrylic paint"}]
    words = (("On a vast plain of tall grass under a black sky, a wagon rolls in.", ["randall"], "A wagon."),
             ("On the plain of tall grass, closer.", ["randall", "wellingtons"], "Hello!"),
             ("Inside a small paint shop, shelves of jars.", ["bramble"], "The shop."))
    shots = [{"id": f"sc0ffee1{n}", "text": text, "motion": "", "caption": line, "who": who, "seconds": 1,
              "start_from": "picture", "image": None, "images": [], "video": None, "videos": []}
             for n, (text, who, line) in enumerate(words, 1)]
    project = {"id": pid, "name": "Check: a film from a kit", "kind": "movie", "shape": "wide", "style": "", "idea": "",
               "cast": cast, "refs": False, "seed": 1, "created": time.time(), "shots": shots, "make_videos": False,
               "music": {"on": False, "style": "film", "note": ""}, "movie": "film.mp4"}
    (home / "project.json").write_text(json.dumps(project, indent=1, ensure_ascii=False), encoding="utf-8")
    return pid


def prepare_long_film(data):
    """A film kit's film whose shots last different lengths (1, 2 and 1 seconds), so it cannot be cut evenly: Worlds
    finds its shots by matching the movie's frames to the shots' pictures. One of its characters is like none of the
    built ones and has a picture: it comes in as a paper cutout of that picture."""
    pid, home = "pc0ffee03", data / "projects" / "pc0ffee03"
    media = home / "media"
    media.mkdir(parents=True)
    (home / "exports").mkdir()
    looks = ("testsrc=size=832x480", "smptebars=size=832x480", "mandelbrot=size=832x480")
    for n, src in enumerate(looks, 1):
        ffmpeg("-f", "lavfi", "-i", src, "-frames:v", "1", str(media / f"sc0ffee3{n}_image_1.png"))
    parts = []
    for n, secs in enumerate((1, 2, 1), 1):
        part = home / f"part{n}.mp4"
        ffmpeg("-loop", "1", "-i", str(media / f"sc0ffee3{n}_image_1.png"), "-t", str(secs), "-r", "24", "-pix_fmt", "yuv420p",
               "-c:v", "libx264", "-vf", "eq=brightness=0.06:saturation=0.7", str(part))   # a film's own look over the shots
        parts.append(part)
    (home / "parts.txt").write_text("".join(f"file '{p.name}'\n" for p in parts), encoding="utf-8")
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(home / "parts.txt"), "-c", "copy", str(home / "exports" / "film.mp4"))
    ffmpeg("-f", "lavfi", "-i", "color=c=0x3060c0:size=512x512", "-vf", "drawbox=x=176:y=96:w=160:h=320:color=0xf0d0a0:t=fill",
           "-frames:v", "1", str(media / "cc0ffee31_ref_1.png"))
    cast = [{"id": "cc0ffee31", "name": "Marla", "look": "a ten-year-old girl in a yellow raincoat", "ref": "cc0ffee31_ref_1.png"}]
    shots = [{"id": f"sc0ffee3{n}", "text": text, "motion": "", "caption": "", "who": who, "seconds": secs,
              "start_from": "picture", "image": f"sc0ffee3{n}_image_1.png", "images": [], "video": None, "videos": []}
             for n, (text, who, secs) in enumerate((("A street.", [], 1), ("Marla waves.", ["marla"], 2), ("The sea.", [], 1)), 1)]
    project = {"id": pid, "name": "Check: a film of many lengths", "kind": "movie", "shape": "wide", "style": "", "idea": "",
               "cast": cast, "refs": True, "seed": 1, "created": time.time(), "shots": shots, "make_videos": False,
               "music": {"on": False, "style": "film", "note": ""}, "movie": "film.mp4"}
    (home / "project.json").write_text(json.dumps(project, indent=1, ensure_ascii=False), encoding="utf-8")
    return pid


def mcp_tools(env, web, pid):
    """The MCP server (storyboard/mcp_server.py): its own self-test, then its read-only tools on the finished test movie,
    asked over standard input and output as an AI app asks them. Nothing here makes anything."""
    server = APP / "mcp_server.py"
    r = subprocess.run([sys.executable, str(server), "--self-test"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180)
    assert r.returncode == 0, "its self-test failed:\n" + (r.stdout + r.stderr)[-1500:]
    passed = (r.stdout.strip().splitlines() or ["?"])[-1]
    calls = [("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                             "clientInfo": {"name": "windows-check", "version": "1"}}),
             ("tools/list", {}),
             ("tools/call", {"name": "studio_status", "arguments": {}}),
             ("tools/call", {"name": "list_movies", "arguments": {}}),
             ("tools/call", {"name": "get_movie", "arguments": {"movie": pid}}),
             ("tools/call", {"name": "look_at_picture", "arguments": {"movie": pid, "shot": 1, "size": "small"}}),
             ("tools/call", {"name": "finished_movie", "arguments": {"movie": pid}}),
             ("tools/call", {"name": "delete_movie", "arguments": {"movie": pid}})]   # no confirm: refused
    lines = [json.dumps({"jsonrpc": "2.0", "id": n, "method": m, "params": p}) for n, (m, p) in enumerate(calls, 1)]
    lines.insert(1, json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}))
    r = subprocess.run([sys.executable, str(server)], input="\n".join(lines) + "\n", capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180, env=dict(env, STORYBOARD_URL=web.url))
    got = {m.get("id"): m for m in map(json.loads, r.stdout.splitlines())}
    assert len(got) == len(calls), f"{len(got)} answers to {len(calls)} requests; its log ends:\n{r.stderr[-800:]}"
    assert got[1]["result"]["protocolVersion"] == "2025-06-18", got[1]
    tools = got[2]["result"]["tools"]
    res = {n: got[n]["result"] for n in range(3, len(calls) + 1)}
    failed = [f"{calls[n - 1][1]['name']}: {res[n]['content'][0]['text'][:200]}" for n in range(3, 8) if res[n].get("isError")]
    assert not failed, "; ".join(failed)
    movie = json.loads(res[5]["content"][0]["text"])
    assert movie["id"] == pid and movie["shots"][0]["picture_made"] is True, movie.get("summary")
    pictures = [base64.b64decode(b["data"]) for b in res[6]["content"] if b["type"] == "image"]
    assert pictures and pictures[0][:3] == b"\xff\xd8\xff", "look_at_picture gave no JPEG"
    finished = json.loads(res[7]["content"][0]["text"])["finished_movie"]
    assert finished and Path(finished["path"]).is_file(), "the finished movie was not found: " + str(finished)
    assert res[8].get("isError") and "confirm" in res[8]["content"][0]["text"], "a movie was deleted without confirm"
    assert any(p["id"] == pid for p in web.get("/api/state")["projects"]), "the movie is gone"
    return f"{passed} {len(tools)} tools; a {len(pictures[0]) // 1000} kB picture; the finished movie found"


def main():
    print(f"Checking Penguin's Storyboard on {platform.system()} {platform.release()} with Python {platform.python_version()}")
    # The throw-away data folder sits where the real one does, inside the app's folder: if that folder's name has
    # spaces or accents, every path the app hands to ffmpeg and the others has them too, as on a real computer.
    home = APP / "data"
    made_home = not home.exists()
    home.mkdir(parents=True, exist_ok=True)
    data = Path(tempfile.mkdtemp(prefix=".check-", dir=home))
    # The app's own models.py, loaded here for two things: on Windows, loading it puts the programs that setup
    # installed a moment ago on the PATH (this window may be older than they are), and one check asks it questions.
    os.environ["STORYBOARD_DATA"] = str(data)   # it reads its settings from here, so it must be set first
    sys.path.insert(0, str(APP))
    import models
    port = free_port()
    env = dict(os.environ, STORYBOARD_DATA=str(data), STORYBOARD_PORT=str(port), STORYBOARD_NO_BROWSER="1",
               MUSIC_NO_FETCH="1", PYTHONUTF8="1",
               STORYBOARD_PLAY_STANDIN="1", STORYBOARD_PLAY_STANDIN_SECONDS="1",   # Take over: no clip can be filmed here
               STORYBOARD_WORLD_STANDIN="1", STORYBOARD_WORLD_STANDIN_SECONDS="1.5",   # Worlds: no picture can be painted
               STORYBOARD_VOICE_ENGINE=str(data / "no-voice-maker"))   # as on a computer without the voice maker
    if ENGINE:  # the app starts an engine of its own, on the processor: enough to see that it starts
        env.update(COMFY_URL=f"http://127.0.0.1:{free_port()}", COMFY_EXTRA_ARGS="--cpu")
    web, app, out = Web(port), None, None
    try:
        pid = prepare(data)
        film = prepare_film(data)
        long_film = prepare_long_film(data)
        out = open(data / "check-app-output.txt", "wb")
        app = subprocess.Popen([sys.executable, str(APP / "app.py")], cwd=str(ROOT), env=env, stdout=out, stderr=subprocess.STDOUT)

        @check("the app starts and answers")
        def _():
            deadline = time.time() + 90
            while time.time() < deadline:
                if app.poll() is not None:
                    raise RuntimeError(f"the app stopped at once (exit code {app.returncode})")
                try:
                    st = web.get("/api/state", timeout=3)
                    assert st["system"] == platform.system(), st.get("system")
                    assert any(p["id"] == pid for p in st["projects"]), "the prepared project was not loaded"
                    name = web.project(pid)["name"]
                    assert "café" in name, "the project's name lost its accent: " + repr(name)
                    return f"system {st['system']}, {len(st['kits'])} kits listed"
                except (urllib.error.URLError, ConnectionError, socket.timeout):
                    time.sleep(1)
            raise RuntimeError("no answer within 90 seconds")

        if not RESULTS[-1][0]:
            return

        @check("pages and script files are served as what they are")
        def _():
            kinds = []
            for path, want in (("/", "text/html"), ("/models", "text/html"), ("/music/", "text/html"),
                               ("/characters", "text/html"), ("/worlds", "text/html"),
                               ("/models/vendor/three.module.min.js", "javascript"), ("/music/audio.js", "javascript"),
                               ("/music/app.js", "javascript"), ("/worlds/play.js", "javascript")):
                body, ctype = web.get(path, raw=True)
                assert want in ctype, f"{path} came as {ctype!r}"
                assert len(body) > 500, f"{path} is nearly empty"
                kinds.append(ctype.split(";")[0])
            return ", ".join(sorted(set(kinds)))

        @check("the Models page reads this computer")
        def _():
            st = web.get("/models/api/status")
            assert st["system"] == platform.system()
            places = web.get("/models/api/locations")
            assert isinstance(places["options"], list)
            engine = next((k for k in st["kits"] if k["kind"] == "engine"), None)
            return f"{len(st['kits'])} kits, engine: {engine['state'] if engine else '?'}, {len(places['options'])} places to save"

        if OLLAMA:
            @check("the script writer's program (Ollama) is found and running")
            def _():
                deadline = time.time() + 90
                while True:
                    w = next(k for k in web.get("/models/api/status")["kits"] if k["id"] == "writer")["writer"]
                    if w["running"]:
                        return f"running, {len(w['models'])} writing models on this computer"
                    if time.time() > deadline:
                        raise RuntimeError("installed but not running" if w["installed"] else "Ollama was not found")
                    time.sleep(2)

        tools = {}

        @check("the music tools are found")
        def _():
            tools.update(web.get("/music/api/status", timeout=90))
            assert tools.get("lilypond"), "LilyPond was not found"
            assert tools.get("chrome"), "no Chrome, Edge, Brave or Chromium was found"
            assert tools.get("claude") or not CLAUDE, "Claude Code was not found, though setup was told to install it"
            return f"LilyPond {tools['lilypond']}, a browser, Claude Code: {tools.get('claude') or 'not installed (only composing needs it)'}"

        @check("LilyPond engraves a score and writes down its dynamics")
        def _():
            r = web.post("/music/api/render", {"ly": SCORE}, timeout=240)
            assert r.get("ok"), "not engraved: " + str(r.get("log"))[:400]
            assert r.get("svgs") and r["svgs"][0].lstrip().startswith("<"), "no page came back"
            assert r.get("midi"), "no MIDI came back"
            perf = r.get("perf") or {}
            lines = [t.get("line") for t in (perf.get("tracks") or {}).values() if t.get("line")]
            assert lines, "the dynamics were not written down (perform.ily did not load?): " + str(r.get("log"))[:300]
            return f"{len(r['svgs'])} page, dynamics from {lines[0][0][1]} to {lines[0][-1][1]}"

        temp = Path(tempfile.gettempdir())
        browser_folders = set(temp.glob("storyboard-chrome-*"))   # (left by something else, not counted below)

        @check("a hidden browser turns the score into an audio file")
        def _():
            piece = web.post("/music/api/pieces", {"data": {"name": "Check", "ly": SCORE, "sound": "grand"}})
            body, ctype = web.get(f"/music/api/pieces/{piece['id']}/file.wav", timeout=420, raw=True)
            assert body[:4] == b"RIFF", "not a WAV file: " + body[:200].decode("utf-8", "replace")
            wav = data / "check.wav"
            wav.write_bytes(body)
            length = seconds(wav)
            assert 4.0 < length < 12.0, f"the audio is {length:.1f} seconds long (about 7.5 expected)"
            # the browser worked in a folder of its own, which the app deletes (Windows may need a moment for that)
            deadline = time.time() + 20
            while time.time() < deadline and set(temp.glob("storyboard-chrome-*")) - browser_folders:
                time.sleep(0.5)
            left = set(temp.glob("storyboard-chrome-*")) - browser_folders
            assert not left, f"the hidden browser's folder was left behind: {sorted(left)[0]}"
            return f"{len(body) // 1000} kB, {length:.1f} seconds"

        @check("ffmpeg joins two clips into a movie through the app's queue")
        def _():
            web.post(f"/api/project/{pid}/begin")
            deadline = time.time() + 180
            while time.time() < deadline:
                p = web.project(pid)
                if p.get("movie"):
                    movie = data / "projects" / pid / "exports" / p["movie"]
                    assert movie.exists(), "the movie file is not there: " + str(movie)
                    length = seconds(movie)
                    assert 1.7 < length < 2.4, f"the movie is {length:.2f} seconds long (2 expected)"
                    return f"{p['movie']}, {length:.2f} seconds"
                failed = [j for j in web.get("/api/state")["jobs"] if j.get("project") == pid and j.get("status") == "failed"]
                if failed:
                    raise RuntimeError("the job failed: " + str(failed[-1].get("error")))
                time.sleep(1)
            raise RuntimeError("no movie within 3 minutes")

        @check("a caption and a title are drawn onto the movie, and a .srt file is written beside it")
        def _():
            st = web.get("/api/state")
            if not st["captions"]["ready"]:
                return "not tried: " + st["captions"]["why"]
            exports = data / "projects" / pid / "exports"
            before = web.project(pid).get("movie")
            first = web.project(pid)["shots"][0]["id"]
            web.post(f"/api/project/{pid}/shot/{first}", {"caption": "Café “quotes”, and a line.", "title": "CHAPTER ONE | A test"})
            web.post(f"/api/project/{pid}", {"captions": {"on": True, "style": "box", "size": "large", "place": "bottom"}})
            deadline = time.time() + 120
            while True:  # switching the captions on puts the finished movie together again
                p = web.project(pid)
                jobs = [j for j in web.get("/api/state")["jobs"] if j.get("project") == pid]
                failed = [j for j in jobs if j.get("status") == "failed"]
                if failed:
                    raise RuntimeError("the job failed: " + str(failed[-1].get("error")))
                if p.get("movie") != before and not any(j.get("status") in ("waiting", "running") for j in jobs):
                    break
                if time.time() > deadline:
                    raise RuntimeError("no movie with captions within 2 minutes")
                time.sleep(1)
            assert p["captions"] == {"on": True, "style": "box", "size": "large", "place": "bottom"}, p["captions"]
            srt = (exports / p["movie"]).with_suffix(".srt")
            assert srt.exists(), "no .srt file beside the movie"
            text = srt.read_text(encoding="utf-8")
            assert "Café" in text and "-->" in text and "CHAPTER" not in text, "the .srt file is not as expected: " + text[:200]

            def frame(movie):  # one frame, half a second in, as plain grey bytes
                r = subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-ss", "0.5", "-i", str(movie), "-frames:v", "1",
                                    "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True)
                return r.stdout
            a, b = frame(exports / before), frame(exports / p["movie"])
            assert len(a) == len(b) == 832 * 480, f"frames of {len(a)} and {len(b)} bytes"
            changed = sum(1 for x, y in zip(a, b) if abs(x - y) > 40)
            assert changed > 3000, f"the words are not in the picture: only {changed} points of the frame differ"
            body, kind = web.get(f"/api/project/{pid}/shot/{first}/words.jpg", raw=True)
            assert kind == "image/jpeg" and body[:2] == b"\xff\xd8", "the preview of a shot's words is not a JPEG"
            web.post(f"/api/project/{pid}/shot/{first}", {"caption": "", "title": ""})
            web.post(f"/api/project/{pid}", {"captions": {"on": False}})
            return f"{changed} points of the frame carry words, {len(text.splitlines())} lines in the .srt, preview {len(body) // 1000} kB"

        @check("an AI app can use the studio through the MCP server (its self-test, then its read-only tools)")
        def _():
            return mcp_tools(env, web, pid)

        @check("a scene is carried on from a clip's last frame")
        def _():
            import scenes
            last = web.project(pid)["shots"][-1]
            new = web.post(f"/api/project/{pid}/shot/{last['id']}/continue")["id"]
            s = web.project(pid)["shots"][-1]
            assert s["id"] == new and s["start_from"] == "previous" and s.get("steady") is True and s["text"] == last["text"], s
            body, kind = web.get(f"/api/project/{pid}/shot/{new}/start.jpg", raw=True)
            assert kind == "image/jpeg" and body[:2] == b"\xff\xd8", "the frame the new shot starts from is not a JPEG"
            web.post(f"/api/project/{pid}/shot/{new}/delete")
            assert len(web.project(pid)["shots"]) == 2, "the new shot could not be removed again"
            # No clip can be filmed here, so the step that follows the filming is tried by itself, on a clip that
            # grows brighter the way the video model's clips do.
            src, dst = data / "drifting.mp4", data / "carried.mp4"
            ffmpeg("-f", "lavfi", "-i", "testsrc2=size=832x480:rate=24", "-t", "2", "-vf", "eq=brightness='0.12*t':eval=frame",
                   "-pix_fmt", "yuv420p", "-c:v", "libx264", str(src))
            note = scenes.carry_on(src, dst, 24, True)

            def light(movie):  # how many frames, and how bright the first and the last one are
                r = subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-i", str(movie), "-f", "rawvideo", "-pix_fmt", "gray",
                                    "-s", "104x60", "-"], capture_output=True).stdout
                n = len(r) // 6240
                return n, sum(r[:6240]) / 6240, sum(r[(n - 1) * 6240:n * 6240]) / 6240
            (n0, a0, z0), (n1, a1, z1) = light(src), light(dst)
            assert n1 == n0 - 1, f"{n0} frames became {n1}: the doubled first frame was not dropped"
            assert z0 - a0 > 8, f"the test clip did not grow brighter ({a0:.0f} to {z0:.0f})"
            if "steadied" in note:  # no numpy here: the frame is dropped, the light stays as filmed
                return f"{n0} frames became {n1}; {note}"
            assert abs(z1 - a1) < 3, f"the light was not kept: {a1:.0f} at the start, {z1:.0f} at the end ({note})"
            return f"{n0} frames became {n1}; brightness {a0:.0f} to {z0:.0f} before, {a1:.0f} to {z1:.0f} after"

        @check("Take over: a move is made from a paused frame and its path saved as one movie")
        def _():
            # No clip can be filmed here: the app runs with the stand-in, which reuses a piece of a clip of the
            # project and goes through the rest (the frame, the queue, the join, the saved movie) as a real move does.
            body, kind = web.get(f"/play/{pid}", raw=True)
            assert "text/html" in kind and b"Take over" in body, "the play page is not served"
            st = web.get(f"/play/{pid}/state")
            assert st["standin"] and st["movie"], "the play page has no movie to take over: " + str(st)[:300]
            turn = web.post(f"/api/play/{pid}/turn", {"from": "movie", "at": 0.5, "move": "Pip spins around once", "seconds": 2})["turn"]
            deadline = time.time() + 120
            while True:
                t = next(x for x in web.get(f"/play/{pid}/state")["turns"] if x["id"] == turn)
                if t["status"] == "done":
                    break
                if t["status"] in ("failed", "cancelled", "stopped"):
                    raise RuntimeError("the move was not made: " + str(t.get("error")))
                if time.time() > deadline:
                    raise RuntimeError("no move within 2 minutes")
                time.sleep(1)
            picture, kind = web.get(t["frame"], raw=True)
            assert picture[:4] == b"\x89PNG", "the frame the move starts from is not a picture"
            assert 1.9 < t["length"] < 2.1, f"the move is {t['length']} seconds long (2 expected, its doubled first frame dropped)"
            saved = web.post(f"/api/play/{pid}/turn/{turn}/save", timeout=120)
            length = seconds(data / "projects" / pid / "exports" / saved["file"])
            assert 2.3 < length < 2.7, f"the saved path is {length:.2f} seconds long (0.5 of the movie and 2 of the move expected)"
            return f"a move of {t['length']:.2f} s from the {t['source']}'s frame, saved as {saved['file']} ({length:.2f} s)"

        @check("Worlds: the page and its files, the shot a movie was paused in, and a play kept and removed")
        def _():
            # Playing is drawn by the browser, so there is nothing here for the app to draw or film. What the app does
            # for the page is tried: the page, its files and its link in every top bar; which shot a paused second is
            # and who is in it, for the movie the app joined and for a film put together outside it (its shots list no
            # clips, so it is cut evenly); and a play kept in the data folder, listed, read back and removed.
            body, kind = web.get("/worlds", raw=True)
            assert "text/html" in kind and b"Play as" in body, "the Worlds page is not served"
            for path in ("/", "/characters", "/models", f"/play/{pid}", "/music/", "/music/gallery", "/worlds"):
                assert b'<a href="/worlds"' in web.get(path, raw=True)[0], f"no Worlds link in the top bar of {path}"
            assert b"/worlds?movie=" in web.get("/", raw=True)[0], "no Play it live button on the Movies page"
            for path, want in (("/worlds/play.js", "javascript"), ("/worlds/world.js", "javascript"),
                               ("/worlds/cast.js", "javascript"), ("/worlds/set.js", "javascript"), ("/worlds/plain.json", "json"),
                               ("/worlds/vendor/three.module.min.js", "javascript")):
                got, kind = web.get(path, raw=True)
                assert want in kind and len(got) > 500, f"{path} came as {kind!r}, {len(got)} bytes"
            assert json.loads(web.get("/worlds/plain.json", raw=True)[0])["kind"] == "world", "plain.json is not a world"
            paint = sorted((APP / "worlds" / "paint").glob("*.jpg"))
            assert paint, "the paint for the characters is missing"
            for f in paint:
                got, kind = web.get(f"/worlds/paint/{f.name}", raw=True)
                assert "image/jpeg" in kind and got == f.read_bytes(), f"{f.name} came as {kind!r}"
            for path in ("/worlds/nope.js", "/worlds/../app.py", "/worlds/paint/../../app.py", "/worlds/plays/index.json"):
                try:   # only the page's own files are handed out
                    web.get(path, raw=True)
                except urllib.error.HTTPError as e:
                    assert e.code == 404, f"{path} answered {e.code}"
                else:
                    raise AssertionError(f"{path} was served")
            st = web.get("/worlds/state")
            assert "plain" in [w["id"] for w in st["worlds"]], "the plain is not among the worlds: " + str(st["worlds"])
            assert {pid, film} <= {m["id"] for m in st["movies"]}, "the finished movies are not listed: " + str(st["movies"])
            assert st["moment"] is None and not st["plays"], str(st)[:300]

            def paused(movie, at):
                st = web.get(f"/worlds/state?movie={movie}&at={at}")
                assert st["moment"], "no moment: " + st["moment_error"]
                return st["moment"]
            m = paused(film, 1.5)   # the film from a kit: three shots of a second, no clips listed
            who = [(c["name"], c["built"]) for c in m["cast"]]
            assert m["found"] == "even" and (m["shot"]["number"], m["shot"]["of"]) == (2, 3), str(m)[:300]
            assert who == [("Randall", "randall"), ("Wellingtons", "huddle")], f"shot 2 has {who}"
            assert m["world"] == "plain" and m["fits"] is True and m["shot"]["caption"] == "Hello!", str(m)[:300]
            m = paused(film, 2.9)
            who = [(c["name"], c["built"], c["size"]) for c in m["cast"]]
            assert m["shot"]["number"] == 3 and m["fits"] is False, "the shot in the shop was taken for the plain"
            assert who == [("Bramble", "beefcake", 1.3)], f"shot 3 has {who}"
            assert paused(film, 99)["shot"]["number"] == 3, "a time past the end is not the last shot"
            m = paused(long_film, 2.0)   # shots of 1, 2 and 1 seconds: found by their pictures, under the film's own look
            assert m["found"] == "pictures" and m["shot"]["number"] == 2, str(m)[:300]
            assert [paused(long_film, t)["shot"]["number"] for t in (0.4, 3.6)] == [1, 3], "the first or last shot not found"
            who = [(c["name"], c["built"], bool(c["stand"])) for c in m["cast"]]
            assert who == [("Marla", "cutout", True)], f"shot 2 has {who}"
            stand = m["cast"][0]["stand"]
            assert stand["height"] == 1.35 and 0.3 < stand["aspect"] < 3, str(stand)
            body, kind = web.get(stand["url"].split("?")[0], raw=True)
            assert body[:8] == b"\x89PNG\r\n\x1a\n", "the cutout is not a picture"
            joined = paused(pid, 0.5)   # the movie the app joined from the shots' clips
            assert joined["movie"]["url"].startswith(f"/movie/{pid}/") and joined["movie"]["seconds"] > 1, str(joined)[:300]
            assert web.get("/worlds/state?movie=pnothere00&at=1")["moment_error"], "a movie that is not there gave no error"

            play = {"world": "plain", "hz": 60, "steps": 3, "seconds": 0.05, "who": "Randall",
                    "movie": {"id": film, "name": "Check: a film from a kit", "at": 1.5, "shot": 2},
                    "camera": {"x": [0, 0.1, 0.2], "y": 1.5, "z": 6, "qx": 0, "qy": 0, "qz": 0, "qw": 1, "fov": 40},
                    "bodies": [{"id": "randall", "kind": "randall", "name": "Randall", "size": 1,
                                "cols": {"x": [0, 0.05, 0.1], "y": 0.4, "z": 0, "yaw": 3.1416}}],
                    "events": [{"step": 1, "what": "play as", "who": "randall"}]}
            kept = web.post("/api/worlds/play", play)
            f = data / "worlds" / "plays" / kept["name"]
            assert f.is_file(), "the play is not in the data folder: " + str(f)
            back = json.loads(web.get(kept["url"], raw=True)[0])
            assert back["kind"] == "penguin-worlds-play" and back["steps"] == 3, str(back)[:200]
            assert back["camera"]["x"] == [0, 0.1, 0.2] and back["bodies"][0]["cols"]["x"] == [0, 0.05, 0.1], "the play came back changed"
            listed = web.get("/worlds/state")["plays"]
            assert [x["name"] for x in listed] == [kept["name"]], "the kept play is not listed: " + str(listed)
            assert (listed[0]["who"], listed[0]["movie"]) == ("Randall", "Check: a film from a kit"), str(listed[0])
            for wrong, why in ((dict(play, camera=dict(play["camera"], x=[0, 0.1])), "a column that is too short"),
                               (dict(play, world="nowhere"), "a world that is not there"),
                               (dict(play, hz=30), "another number of steps a second"),
                               (dict(play, bodies=[]), "nobody in it")):
                try:
                    web.post("/api/worlds/play", wrong)
                except RuntimeError:
                    continue
                raise AssertionError(f"a play with {why} was kept")
            assert len(list(f.parent.glob("play-*.json"))) == 1, "a refused play was written all the same"
            web.post(f"/api/worlds/play/{kept['name']}/remove")
            assert not f.exists() and not web.get("/worlds/state")["plays"], "the play was not removed"
            assert json.loads((f.parent / "index.json").read_text(encoding="utf-8")) == {}, "the removed play is still in the list file"
            return (f"the page, {len(paint)} paint files and the link on 7 pages; the kit film's second 1.5 is shot 2 with "
                    f"{' and '.join(c['name'] for c in paused(film, 1.5)['cast'])}; the joined movie's shot was found by "
                    f"{joined['found'] or 'nothing (everyone is brought in)'}; a film of many lengths found by its pictures, "
                    f"with Marla as a paper cutout; a play kept as {kept['name']} and removed")

        @check("Worlds: a shot's place is made into a world by the stand-in, opened from the movie, changed and removed")
        def _():
            # The stand-in paints nothing: a blurred copy of the shot's picture over flat ground. The rest is the real
            # thing: the job in the app's queue, stopping it and going on, the world's files and the page's lists.
            shot = web.project(pid)["shots"][0]["id"]
            ask = {"project": pid, "shot": shot, "horizon": 0.5, "name": "Test card", "words": "a flat plain"}
            for wrong, why in ((dict(ask, shot="nope"), "a shot that is not there"), (dict(ask, horizon=None), "no horizon"),
                               (dict(ask, horizon=1.2), "a horizon outside the picture")):
                try:
                    web.post("/api/worlds/make", wrong)
                except RuntimeError:
                    continue
                raise AssertionError(f"a world with {why} was taken on")

            def wait(name, want, sec=60):
                deadline = time.time() + sec
                while time.time() < deadline:
                    st = web.get("/worlds/state")
                    if any(w["id"] == name for w in st["made"]):
                        assert want == "made", f"the world was finished, not {want}"
                        return next(w for w in st["made"] if w["id"] == name)
                    way = next((w for w in st["making"] if w["id"] == name), None)
                    assert way, "the world is in neither list: " + str(st["making"])
                    if way["status"] == want:
                        return way
                    assert way["status"] in ("waiting", "running"), f"the job {way['status']}: {way['error']}"
                    time.sleep(0.1)
                raise AssertionError(f"not {want} after {sec} seconds")
            name = web.post("/api/worlds/make", ask)["set"]
            web.post(f"/api/job/{wait(name, 'running')['job']}/cancel", {})
            wait(name, "cancelled")
            web.post(f"/api/worlds/set/{name}/again")
            assert wait(name, "made")["name"] == "Test card", "it has another name"
            m = web.get(f"/worlds/state?movie={pid}&at=0.5")["moment"]
            assert m["world"] == name and m["fits"] is True, "the paused shot does not open its own world: " + str(m)[:300]
            world = json.loads(web.get(f"/worlds/sets/{name}/world.json", raw=True)[0])
            w, h = world["ground"]["size"]
            near = web.get(f"/worlds/sets/{name}/{world['ground']['nearness']}", raw=True)[0]
            assert len(near) == w * h * 2 and near[:2] == b"\0\0" and near[-2:] != b"\0\0", "the distances are not a sky over a ground"
            for key in ("around", "picture"):
                got, kind = web.get(f"/worlds/sets/{name}/{world['ground' if key == 'around' else 'film'][key]}", raw=True)
                assert kind == "image/png" and got[:4] == b"\x89PNG", f"its {key} came as {kind!r}"
            web.post(f"/api/worlds/set/{name}", {"name": "Another name", "eye": 2})
            world = json.loads(web.get(f"/worlds/sets/{name}/world.json", raw=True)[0])
            assert (world["name"], world["ground"]["eye"]) == ("Another name", 2), str(world)[:300]
            # its own cast list: the shot's characters to begin with; any movie's characters added; one taken out
            got = web.get(f"/worlds/cast?world={name}")
            mine = [{"project": c["project"], "id": c["id"]} for c in got["cast"]]
            marla = next((x for x in got["everyone"] if x["project"] == long_film), None)
            assert marla and [c["name"] for c in marla["cast"]] == ["Marla"], "Marla is not among everyone: " + str(got["everyone"])[:300]
            r = web.post(f"/api/worlds/set/{name}/cast", {"cast": mine + [{"project": long_film, "id": "cc0ffee31"}]})
            assert [c["name"] for c in r["cast"]][-1] == "Marla" and r["cast"][-1]["built"] == "cutout", str(r)[:300]
            r = web.post(f"/api/worlds/set/{name}/cast", {"cast": [{"project": long_film, "id": "cc0ffee31"}]})
            assert [c["name"] for c in r["cast"]] == ["Marla"], str(r)[:300]
            assert [c["name"] for c in web.get(f"/worlds/cast?world={name}")["cast"]] == ["Marla"], "the cast list was not kept"
            again = web.post("/api/worlds/make", dict(ask, name="Another name"))["set"]
            assert wait(again, "made")["name"] == "Another name 2", "two worlds of one shot have the same name"
            for n in (again, name):
                web.post(f"/api/worlds/set/{n}/remove")
            st = web.get("/worlds/state")
            assert not st["made"] and not st["making"], "a removed world is still listed"
            assert not list((data / "worlds" / "sets").iterdir()), "a removed world's folder is still there"
            return f"made as {name} ({w} x {h} distances), stopped and carried on, opened from second 0.5, renamed, its cast list changed (Marla from another movie added), made twice, removed"

        @check("Worlds: the words the page suggests say what lies round a shot, not what stands in it")
        def _():
            import worlds
            for text, want in (
                    ("on a plain of grass under a black sky, the huge planet tipped over on its side far away; a wave of paint rolling "
                     "across the plain toward us", "on a plain of grass under a black sky"),
                    ("A wide shot of a sunlit room with tall windows: three pianos stand side by side; a wall calendar", "a sunlit room"),
                    ("on a new shore: a beach of round pebbles, a pale sky of pink, lilac and mint with two small moons; boats drifting in, "
                     "Pip on the sand", "on a new shore, a beach of round pebbles, a pale sky of pink, lilac and mint"),
                    ("a red kite and two dogs, the camera close", "")):
                got = worlds.lies_round(text, ["Pip"])
                assert got == want, f"from {text[:40]!r}... came {got!r}, not {want!r}"
            return "the ground, the sky and the room stay; the planet, the pianos, the boats and the moons go"

        @check("Worlds: the maker finds a shot's picture again in a painted one and lays it back in")
        def _():
            # A made-up, colourful place, all the way round; a picture of it taken by a camera that is known; and the same
            # place painted in other brush strokes, a little larger and further to the right than it was asked for, as the
            # picture model does.
            import numpy as np
            import world_maker as maker
            from PIL import Image
            from scipy.ndimage import gaussian_filter, map_coordinates
            rng, (W, H), (w, h) = np.random.default_rng(1717), (2048, 1024), (1344, 768)

            def made_up(wide):
                p = np.stack([sum(gaussian_filter(rng.standard_normal((wide // 2, wide)), k, mode=("nearest", "wrap")) * k
                                  for k in (3, 9, 27)) for _ in range(3)], -1)
                return np.clip(128 + p * 190, 0, 255).astype(np.float32)

            place = made_up(W)
            strokes = gaussian_filter(rng.standard_normal((H, W)), 1.5, mode=("nearest", "wrap"))
            painted = Image.fromarray(np.clip(place + (strokes * 11 / np.abs(strokes).mean())[..., None], 0, 255).astype(np.uint8))
            v, u = np.mgrid[0:h, 0:w].astype(float)
            x, y = maker.to_around(u, v, w, h, W, H, 94.0, 3.0, 6.0)
            still = Image.fromarray(np.stack([map_coordinates(place[..., c], [y, x % W], order=1) for c in range(3)], -1).astype(np.uint8))
            lens = maker.lens_for(w, h)
            tilt = maker.tilt_for(0.5 + np.tan(np.radians(3.0)) * (w / 2) / np.tan(np.radians(47.0)) / h, w, h, lens)
            canvas, share = maker.place(still, W, lens, tilt)
            found = maker.find_shot(still, canvas, painted, lens, tilt)
            assert found, "nothing was found"
            off = max(abs(found["lens"] - 94), abs(found["tilt"] - 3), abs(found["turn"] - 6))
            assert off < 0.3 and maker.is_there(found), f"found at the wrong place, or not believed: {found}"
            laid = np.asarray(maker.lay_in(still, painted, W, found["lens"], found["tilt"], found["turn"])).astype(float)
            assert laid.shape == (H, W, 3), "the world's picture has the wrong size"
            x, y = np.rint(x).astype(int)[60:-60:20, 60:-60:20], np.rint(y).astype(int)[60:-60:20, 60:-60:20]
            assert np.abs(laid[y, x % W] - place[y, x % W]).mean() < 4, "the picture was not laid in where it belongs"
            other = maker.fit(maker.place(still, 1024, lens, tilt)[0], Image.fromarray(made_up(1024).astype(np.uint8)), w, h, lens, tilt)
            assert not maker.is_there(other), f"found in a picture of another place: {other}"
            return f"a picture that covers {share * 100:.1f}% of the place, found to {off:.2f} degrees and laid back in; not found elsewhere"

        if VOICE:
            @check("the narrator reads two lines aloud and they are laid over the movie")
            def _():
                st = web.get("/api/state")
                assert st["narrator"]["ready"], "no voice here: " + st["narrator"]["why"]
                before = web.project(pid).get("movie")
                for s, line in zip(web.project(pid)["shots"], ("One.", "Two.")):
                    web.post(f"/api/project/{pid}/shot/{s['id']}", {"caption": line})
                web.post(f"/api/project/{pid}", {"narrator": {"on": True}})
                web.post(f"/api/project/{pid}/narrator/make")
                deadline = time.time() + 120
                while True:
                    p = web.project(pid)
                    jobs = [j for j in web.get("/api/state")["jobs"] if j.get("project") == pid]
                    failed = [j for j in jobs if j.get("status") == "failed"]
                    if failed:
                        raise RuntimeError("the job failed: " + str(failed[-1].get("error")))
                    if p.get("movie") != before and not any(j.get("status") in ("waiting", "running") for j in jobs):
                        break
                    if time.time() > deadline:
                        raise RuntimeError("no movie with the narrator within 2 minutes")
                    time.sleep(1)
                for s in p["shots"]:
                    head = (data / "projects" / pid / "media" / str(s.get("voice"))).read_bytes()[:4]
                    assert head == b"RIFF", "a spoken line is not a sound file: " + repr(head)
                movie = data / "projects" / pid / "exports" / p["movie"]
                exe = shutil.which("ffprobe") or str(Path(shutil.which("ffmpeg")).with_name("ffprobe"))
                r = subprocess.run([exe, "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name", "-of",
                                    "default=nw=1:nk=1", str(movie)], capture_output=True, text=True, encoding="utf-8", errors="replace")
                assert r.stdout.strip(), "the movie has no sound: the narrator is not in it"
                said = sum(float(s.get("voice_seconds") or 0) for s in p["shots"])
                return f"the voice {p['narrator']['voice']} (one of {len(st['narrator']['voices'])}), {said:.1f} seconds of speech, {p['movie']}"

        @check("a picture of your own becomes a character picture")
        def _():
            web.post(f"/api/project/{pid}/cast/cc0ffee01/picture", data=(data / "own.jpg").read_bytes(),
                     headers={"Content-Type": "application/octet-stream", "X-Filename": "own.jpg"})
            c = web.project(pid)["cast"][0]
            assert c.get("ref") and c.get("ref_own"), "the character has no picture: " + str(c)
            head = (data / "projects" / pid / "media" / c["ref"]).read_bytes()[:8]
            assert head == b"\x89PNG\r\n\x1a\n", "the picture was not turned into a PNG"
            return c["ref"]

        def movie_again(before, what):
            """Wait for the movie to be put together again after a change; return the project."""
            deadline = time.time() + 120
            while True:
                p = web.project(pid)
                jobs = [j for j in web.get("/api/state")["jobs"] if j.get("project") == pid]
                failed = [j for j in jobs if j.get("status") == "failed"]
                if failed:
                    raise RuntimeError("the job failed: " + str(failed[-1].get("error")))
                if p.get("movie") != before and not any(j.get("status") in ("waiting", "running") for j in jobs):
                    return p
                if time.time() > deadline:
                    raise RuntimeError(f"no movie {what} within 2 minutes")
                time.sleep(1)

        @check("a line of your own is heard in the movie, as it was recorded")
        def _():
            line = data / "line.wav"   # a stand-in for a recorded line: 1.2 seconds of a steady tone
            ffmpeg("-f", "lavfi", "-i", "sine=frequency=180:duration=1.2", "-af", "volume=0.3", "-ar", "48000", str(line))
            before = web.project(pid).get("movie")
            second = web.project(pid)["shots"][1]["id"]
            r = web.post(f"/api/project/{pid}/shot/{second}/own", data=line.read_bytes(),
                         headers={"Content-Type": "application/octet-stream", "X-Filename": "line.wav"})
            assert 1.0 < r["seconds"] < 1.5, f"the line is {r['seconds']} seconds long (1.2 expected)"
            s = web.project(pid)["shots"][1]
            assert s.get("own") and (data / "projects" / pid / "media" / s["own"]).read_bytes()[:4] == b"RIFF", str(s)
            p = movie_again(before, "with the line")
            movie = data / "projects" / pid / "exports" / p["movie"]
            # the movie's loudest moment: the line (no music, no sounds of the shots, no narrator in this project)
            r2 = subprocess.run([shutil.which("ffmpeg"), "-v", "info", "-i", str(movie), "-map", "0:a:0", "-af", "volumedetect",
                                 "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
            peak = re.search(r"max_volume: (-?[\d.]+) dB", r2.stderr)
            assert peak, "the movie has no sound: the line is not in it"
            assert float(peak.group(1)) > -30, f"the movie's sound peaks at {peak.group(1)} dB: the line is missing or too quiet"
            return f"{r['seconds']:.2f} seconds, the movie's sound peaks at {peak.group(1)} dB"

        voice = {}

        @check("a voice is made from a recording of your own, and not without a yes")
        def _():
            sample = data / "sample.wav"   # a stand-in for 12 seconds of someone talking: a tone at 150 Hz
            ffmpeg("-f", "lavfi", "-i", "sine=frequency=150:duration=12", "-af", "volume=2", "-ar", "44100", str(sample))
            body = sample.read_bytes()
            head = {"Content-Type": "application/octet-stream", "X-Filename": "sample.wav", "X-Voice-Name": "Check%20voice"}
            try:
                web.post("/api/voices/make", data=body, headers=head)
                raise AssertionError("a voice was made without the yes")
            except RuntimeError as e:
                assert "HTTP 400" in str(e), str(e)
            v = web.post("/api/voices/make", data=body, headers={**head, "X-Consent": "yes"})
            assert v["id"].startswith("mine:") and v["name"] == "Check voice", str(v)
            assert 11 < v["seconds"] <= 12.5, f"{v['seconds']} seconds of it were kept (12 expected)"
            assert v["pitch"] and abs(v["pitch"] - 150) < 8, f"its pitch was measured as {v['pitch']} Hz (150 expected)"
            wav, _ctype = web.get(f"/api/voices/{v['id'][5:]}/sample.wav", raw=True)
            assert wav[:4] == b"RIFF", "the recording it was made from is not served"
            assert any(x["id"] == v["id"] for x in web.get("/api/state")["narrator"]["mine"]), "it is not in the list"
            voice.update(v)
            return f"{v['name']}: {v['seconds']} s at {v['pitch']} Hz, read first by {v['reader']}"

        @check("without the voice maker, the page says so plainly")
        def _():
            maker = web.get("/api/state")["narrator"]["maker"]
            assert not maker["ready"] and "voice maker" in maker["why"], str(maker)
            kit = next(k for k in web.get("/models/api/status")["kits"] if k["id"] == "maker")
            assert kit["state"] != "ready", kit["state"]
            if not kit["supported"]:   # where it cannot run (Windows, Intel Macs, Linux), its download button says so
                try:
                    web.post("/models/api/kit/download", {"id": "maker"})
                    raise AssertionError("the voice maker's download started where it cannot run")
                except RuntimeError as e:
                    assert "Apple silicon" in str(e), str(e)
            if voice:   # a recording cannot be set to be turned into a voice of yours
                second = web.project(pid)["shots"][1]["id"]
                try:
                    web.post(f"/api/project/{pid}/shot/{second}", {"own_as": voice["id"]})
                    raise AssertionError("a recording was set to be turned into a voice without the voice maker")
                except RuntimeError as e:
                    assert "voice maker" in str(e), str(e)
                web.post(f"/api/voices/{voice['id'][5:]}/remove")
                assert not web.get("/api/state")["narrator"]["mine"], "the voice was not put away"
            return maker["why"]

        @check("a second copy of the app steps aside instead of sharing the port")
        def _():
            r = subprocess.run([sys.executable, str(APP / "app.py")], cwd=str(ROOT), env=env, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=90)
            assert "already running" in r.stdout, "it said: " + (r.stdout + r.stderr)[-300:]
            return "it said it is already running and stopped"

        @check("the keep-awake helper runs, and stops when it is stopped")
        def _():
            assert models.engine_python().exists(), "the engine's Python is not at " + str(models.engine_python())
            cmd = models.awake_command()
            assert cmd, "there is nothing to keep this computer awake with"

            def listed():  # Windows can say who is holding it awake (it needs an administrator window for that)
                r = subprocess.run(["powercfg", "/requests"], capture_output=True, text=True, errors="replace")
                return "python" in r.stdout.lower(), (r.stdout.strip() or r.stderr.strip())[:80]

            helper = subprocess.Popen(cmd)
            try:
                time.sleep(2.5)
                assert helper.poll() is None, f"it stopped at once (exit code {helper.returncode})"
                held, said = listed() if os.name == "nt" else (False, "")
            finally:
                models.stop_process(helper)   # the way the app itself stops it
            assert helper.poll() is not None, "it is still running after being stopped"
            note = ""
            if os.name == "nt" and held:
                time.sleep(1)
                assert not listed()[0], "Windows still lists the request: the program behind python.exe was not stopped"
                note = ", Windows listed its request and dropped it afterwards"
            elif os.name == "nt":
                note = f", (Windows did not list it: {said})"
            return Path(cmd[0]).name + " stayed up" + note

        if ENGINE:
            @check("the app starts the picture and video engine")
            def _():
                deadline = time.time() + 600
                while time.time() < deadline:
                    if web.get("/api/state")["comfy"] == "up":
                        with OPENER.open(env["COMFY_URL"] + "/object_info/StoryboardDecodeAudio", timeout=60) as r:
                            assert "StoryboardDecodeAudio" in json.loads(r.read()), "the app's own add-on is not loaded"
                        with OPENER.open(env["COMFY_URL"] + "/system_stats", timeout=60) as r:
                            stats = json.loads(r.read())
                        gguf = ""
                        if GGUF:
                            with OPENER.open(env["COMFY_URL"] + "/object_info/CLIPLoaderGGUF", timeout=60) as r:
                                assert "CLIPLoaderGGUF" in json.loads(r.read()), "the GGUF add-on is not loaded"
                            gguf = " and the GGUF add-on"
                        return f"ComfyUI {stats['system'].get('comfyui_version', '?')} is up with the app's add-on{gguf}"
                    time.sleep(3)
                log = data / "comfyui.log"
                tail = log.read_text(encoding="utf-8", errors="replace")[-1500:] if log.exists() else "(no engine log)"
                raise RuntimeError("the engine did not come up within 10 minutes. Its log ends:\n" + tail)
        if DOWNLOAD:
            def kit(kid):
                return next(k for k in web.get("/models/api/status", timeout=60)["kits"] if k["id"] == kid)

            def staged(kid):   # bytes waiting in the staging area of one kit
                folder = models.STAGING / kid
                return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()) if folder.exists() else 0

            @check("a model file is downloaded from Hugging Face and put in its place (the Fast video add-on)")
            def _():
                f = kit("fast")["files"][0]
                where = models.COMFY_MODELS / f["folder"] / f["name"]
                if f["have"]:
                    return "it is here already: nothing was downloaded"
                web.post("/models/api/kit/download", {"id": "fast"})
                deadline = time.time() + 900
                while time.time() < deadline:
                    k = kit("fast")
                    if k["files"][0]["have"] and not k["job"]:
                        assert where.stat().st_size == f["bytes"], f"{where.stat().st_size} bytes, expected {f['bytes']}"
                        assert not (models.STAGING / "fast").exists(), "its staging folder was left behind"
                        return f"{f['bytes'] / 1e6:.0f} MB, now in models/{f['folder']}"
                    if not k["job"] and k["last"]:
                        raise RuntimeError(f"the download ended as {k['last']['state']}: {k['last']['error']}")
                    time.sleep(2)
                raise RuntimeError("not finished within 15 minutes")

            @check("a download that is stopped really stops (the Video kit, stopped after a few megabytes)")
            def _():
                k = kit("video")
                if all(f["have"] for f in k["files"]):
                    return "the Video kit is here already: nothing was downloaded"
                job = web.post("/models/api/kit/download", {"id": "video"})
                deadline = time.time() + 180
                while True:
                    k = kit("video")
                    if not k["job"]:
                        last = k["last"] or {}
                        raise RuntimeError(f"it ended by itself as {last.get('state')}: {last.get('error')}")
                    if k["job"].get("done", 0) >= 8e6:
                        break
                    if time.time() > deadline:
                        raise RuntimeError("nothing arrived within 3 minutes")
                    time.sleep(1)
                web.post("/models/api/cancel", {"id": job["id"]})
                deadline = time.time() + 30
                while kit("video")["job"]:
                    if time.time() > deadline:
                        raise RuntimeError("it was still listed as downloading 30 seconds after being stopped")
                    time.sleep(1)
                last = kit("video")["last"] or {}
                assert last.get("state") == "cancelled", f"it ended as {last.get('state')}: {last.get('error')}"
                time.sleep(2)
                before = staged("video")
                time.sleep(6)
                after = staged("video")
                assert after == before, f"something is still downloading: {before} bytes, then {after} six seconds later"
                still = ""
                if os.name == "nt":
                    r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq hf.exe", "/NH"], capture_output=True, text=True, errors="replace")
                    assert "hf.exe" not in r.stdout.lower(), "hf.exe is still running: " + r.stdout.strip()[:200]
                    still = ", no hf.exe left"
                return f"stopped with {before / 1e6:.0f} MB fetched, and nothing grew afterwards{still}"
    finally:
        stop(app)
        if out:
            out.close()
        bad = [what for ok, what in RESULTS if not ok]
        if bad:
            for name in ("check-app-output.txt", "app.log"):
                f = data / name
                if f.exists():
                    print(f"\n--- the end of {name} ---\n" + f.read_text(encoding="utf-8", errors="replace")[-3000:])
        if KEEP:
            print("\nThe data folder was kept:", data)
        else:
            for _ in range(20):   # (Windows lets go of a stopped program's files a moment after it is gone)
                shutil.rmtree(data, ignore_errors=True)
                if not data.exists():
                    break
                time.sleep(0.5)
            if made_home:
                try:
                    home.rmdir()   # only if nothing else is in it
                except OSError:
                    pass
    print(f"\n{sum(ok for ok, _ in RESULTS)} of {len(RESULTS)} checks passed." + ("" if not bad else " Failed: " + "; ".join(bad)))
    raise SystemExit(1 if bad or not RESULTS else 0)


if __name__ == "__main__":
    main()
