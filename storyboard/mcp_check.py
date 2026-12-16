#!/usr/bin/env python3
"""Tries the MCP server (mcp_server.py) the way an AI app uses it, on a copy of the app that cannot make anything real.

It starts, all on this computer and on free ports:
  - a stand-in ComfyUI and a stand-in Ollama (in this script). They answer like the real ones, but the "pictures" and
    "videos" are test patterns that ffmpeg draws on the processor in a moment, and the "script writer" hands back a
    fixed script. Nothing loads a model or uses the graphics chip;
  - a copy of the app (app.py) with a throwaway data folder and a throwaway engine folder that holds empty model files;
  - the MCP server, spoken to over its standard input and output the way Claude Desktop does.
Then it calls every tool, also the ones that refuse heavy work while something else uses ComfyUI, just after ComfyUI
crashed, while Blender renders or a kit script runs (stand-ins it starts), or while memory is under pressure. The app you use, the real ComfyUI and the real Ollama are never touched, and nothing is downloaded.

Run it from the app's folder with the engine's Python (the app needs Pillow):
    ComfyUI/.venv/bin/python storyboard/mcp_check.py              (Mac)
    ComfyUI\\.venv\\Scripts\\python.exe storyboard\\mcp_check.py     (Windows)
    --keep     keep the throwaway folder afterwards (it is kept anyway when a check fails)
"""
import base64
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
KEEP = "--keep" in sys.argv
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
TOOLS = {"studio_status", "set_queue_mode", "list_movies", "get_movie", "make_movie_from_idea", "create_movie",
         "change_movie", "change_shot", "change_character", "make", "manage_queue", "look_at_picture",
         "characters_gallery", "voices", "soundtrack", "finished_movie", "delete_movie"}
OTHER_CLIENT = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"   # how a film kit names itself to ComfyUI: a bare random hex


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_ffmpeg():
    for c in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if c and Path(c).is_file():
            return c
    if os.environ.get("LOCALAPPDATA"):
        c = Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
        if c.is_file():
            return str(c)
    return None


FFMPEG = find_ffmpeg()


def ffmpeg(*args):
    r = subprocess.run([FFMPEG, "-v", "error", "-y", *map(str, args)], capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError("ffmpeg: " + r.stderr[-300:])


class Handler(BaseHTTPRequestHandler):
    """A small JSON web server; the stand-ins below fill in get() and post()."""
    owner = None

    def log_message(self, *a):
        pass

    def reply(self, obj, code=200):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        self.owner.seen.append(("GET", u.path))
        out = self.owner.get(u.path, parse_qs(u.query))
        self.reply(*out) if isinstance(out, tuple) else self.reply(out)

    def do_POST(self):
        u = urlparse(self.path)
        self.owner.seen.append(("POST", u.path))
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n).decode() or "{}") if n else {}
        except ValueError:
            body = {}
        out = self.owner.post(u.path, body)
        self.reply(*out) if isinstance(out, tuple) else self.reply(out)


class StandIn:
    def __init__(self):
        self.seen = []
        handler = type("H", (Handler,), {"owner": self})
        self.server = ThreadingHTTPServer(("127.0.0.1", free_port()), handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class Comfy(StandIn):
    """Answers like ComfyUI. A prompt is "made" in a moment: ffmpeg draws a test pattern of the size the graph asks
    for into the engine folder's output folder, where the app looks for it. /test/others pretends a film kit is
    filming (work of another client in the queue; a prompt sent then waits behind it until it is taken out) or has just
    finished a clip (in the history). While `slow` is set, a prompt is being made until it is stopped."""

    def __init__(self, folder):
        self.folder = folder
        self.lock = threading.Lock()
        self.history, self.running, self.waiting = {}, [], []
        self.others_running, self.others_ended_ago = 0, None
        self.slow = False
        self.clients = []
        self.number = 0
        super().__init__()

    def get(self, path, q):
        if path == "/system_stats":
            return {"system": {"os": sys.platform, "ram_total": 24 * 1024 ** 3, "ram_free": 12 * 1024 ** 3,
                               "comfyui_version": "stand-in", "python_version": sys.version, "embedded_python": False},
                    "devices": [{"name": "stand-in", "type": "cpu", "index": 0, "vram_total": 0, "vram_free": 0}]}
        if path == "/queue":
            with self.lock:
                others = [[0, f"other-{k}", {}, {"client_id": OTHER_CLIENT}, []] for k in range(self.others_running)]
                return {"queue_running": others + list(self.running), "queue_pending": list(self.waiting)}
        if path == "/history":
            with self.lock:
                items = list(self.history.items())[-int((q.get("max_items") or ["8"])[0]):]
                out = dict(items)
                if self.others_ended_ago is not None:
                    t = (time.time() - self.others_ended_ago) * 1000
                    out["other-done"] = {"prompt": [0, "other-done", {}, {"client_id": OTHER_CLIENT}, []], "outputs": {},
                                         "status": {"status_str": "success", "completed": True, "messages": [
                                             ["execution_start", {"prompt_id": "other-done", "timestamp": int(t - 60000)}],
                                             ["execution_success", {"prompt_id": "other-done", "timestamp": int(t)}]]}}
                return out
        if path.startswith("/history/"):
            pid = path.rsplit("/", 1)[1]
            with self.lock:
                return {pid: self.history[pid]} if pid in self.history else {}
        if path.startswith("/object_info"):
            return {}
        return {"error": "not here"}, 404

    def post(self, path, body):
        if path == "/prompt":
            graph, client = body.get("prompt") or {}, str(body.get("client_id") or "")
            pid = uuid.uuid4().hex
            with self.lock:
                self.number += 1
                self.clients.append(client)
                (self.waiting if self.others_running else self.running).append(
                    [self.number, pid, {}, {"client_id": client}, []])
            if not (self.others_running or self.slow):
                threading.Timer(0.3, self.make, (pid, graph, client, self.number)).start()
            return {"prompt_id": pid, "number": self.number, "node_errors": {}}
        if path == "/test/others":
            with self.lock:
                self.others_running = int(body.get("running") or 0)
                self.others_ended_ago = body.get("ended_ago")
            return {"ok": True}
        if path == "/queue":   # takes out what waits, never what is being made
            with self.lock:
                self.waiting = [x for x in self.waiting if x[1] not in (body.get("delete") or [])]
        if path == "/interrupt":   # stops the prompt it names, if that one is being made; naming none, whatever is
            with self.lock:
                named = body.get("prompt_id")
                self.running = [x for x in self.running if named and x[1] != named]
                if not named:
                    self.others_running = 0
        return {}   # (and /free)

    def make(self, pid, graph, client, number):
        stamp = int(time.time() * 1000)
        try:
            outputs = self.render(graph)
            status = {"status_str": "success", "completed": True, "messages": [
                ["execution_start", {"prompt_id": pid, "timestamp": stamp}],
                ["execution_success", {"prompt_id": pid, "timestamp": int(time.time() * 1000)}]]}
        except Exception as e:
            outputs = {}
            status = {"status_str": "error", "completed": False, "messages": [
                ["execution_error", {"prompt_id": pid, "node_type": "StandIn", "exception_message": str(e),
                                     "timestamp": int(time.time() * 1000)}]]}
        with self.lock:
            self.running = [x for x in self.running if x[1] != pid]
            self.history[pid] = {"prompt": [number, pid, graph, {"client_id": client}, []], "outputs": outputs, "status": status}

    def render(self, graph):
        nodes = list(graph.items())
        save = next(((k, n) for k, n in nodes if str(n.get("class_type", "")).startswith(("Save", "VHS_VideoCombine", "ModelSave"))), None)
        if save is None:
            raise RuntimeError("no save node in the graph")
        key, node = save
        kind = node["class_type"]
        prefix = str((node.get("inputs") or {}).get("filename_prefix") or "storyboard/standin")
        sub, _, base = prefix.rpartition("/")
        w, h, frames = 832, 480, None
        for _, n in nodes:
            ins = n.get("inputs") or {}
            if isinstance(ins.get("width"), int) and isinstance(ins.get("height"), int):
                w, h = ins["width"], ins["height"]
            if isinstance(ins.get("length"), int) and ins["length"] > 1:
                frames = ins["length"]
        w, h = max(64, w - w % 2), max(64, h - h % 2)
        folder = self.folder / "output" / sub
        folder.mkdir(parents=True, exist_ok=True)
        ext = {"SaveImage": ".png", "SaveAudio": ".flac", "SaveAudioMP3": ".mp3", "ModelSave": ".safetensors"}.get(kind, ".mp4")
        n = 1
        while (folder / f"{base}_{n:05d}_{ext}").exists():
            n += 1
        out = folder / f"{base}_{n:05d}_{ext}"
        if ext == ".png":
            ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={w}x{h}", "-frames:v", "1", out)
            listed = {"images": [{"filename": out.name, "subfolder": sub, "type": "output"}]}
        elif ext in (".flac", ".mp3"):
            ffmpeg("-f", "lavfi", "-i", "sine=frequency=330:duration=2", out)
            listed = {"audio": [{"filename": out.name, "subfolder": sub, "type": "output"}]}
        elif ext == ".safetensors":
            out.write_bytes(b"")
            listed = {"images": [{"filename": out.name, "subfolder": sub, "type": "output"}]}
        else:
            seconds = max(1.0, min(8.0, (frames or 49) / 24))
            ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=24", "-t", f"{seconds:.2f}", "-c:v", "libx264",
                   "-preset", "ultrafast", "-pix_fmt", "yuv420p", out)
            listed = {"images": [{"filename": out.name, "subfolder": sub, "type": "output"}], "animated": [True]}
        return {key: listed}


class Ollama(StandIn):
    """Answers like Ollama: one writing model, the narrator voices of Phonon, and a fixed script for every idea."""
    VOICES = ["Hugh", "Spencer", "Preston", "Lucia"]

    def __init__(self):
        self.chats = 0
        super().__init__()

    def get(self, path, q):
        if path == "/api/version":
            return {"version": "0.0.0-stand-in"}
        if path == "/api/tags":
            return {"models": [{"name": "standin-writer:latest", "model": "standin-writer:latest", "size": 7_000_000_000,
                                "capabilities": ["completion"], "details": {}}]}
        if path == "/api/ps":
            return {"models": []}
        return {"error": "not here"}, 404

    def post(self, path, body):
        if path == "/api/show":
            if str(body.get("model") or "").startswith("phonon"):
                return {"capabilities": ["speech"], "voices": self.VOICES}
            return {"capabilities": ["completion"]}
        if path == "/api/chat":
            self.chats += 1
            schema = body.get("format") or {}
            props = (schema.get("properties") or {}) if isinstance(schema, dict) else {}
            if "shots" in props and "characters" in props:
                content = self.script(int((props["shots"] or {}).get("minItems") or 3))
            else:
                content = fill(schema) if isinstance(schema, dict) else {}
            return {"model": body.get("model"), "message": {"role": "assistant", "content": json.dumps(content)}, "done": True}
        if path == "/api/generate":
            return {"response": "", "done": True}
        return {"error": "not here"}, 404

    @staticmethod
    def script(n):
        return {"title": "The Lost Hat", "look": "soft watercolor cartoon, warm evening light, pastel colors",
                "characters": [{"name": "Pip", "appearance": "a small round penguin with a red knitted scarf"},
                               {"name": "Gull", "appearance": "a scruffy grey seagull with one bent feather"}],
                "shots": [{"who": ["Pip"] if k % 2 == 0 else ["Pip", "Gull"],
                           "picture": f"Pip waddles along a wooden pier at dusk toward the lighthouse, wide shot, part {k + 1}",
                           "motion": "Pip walks slowly to the right while the camera follows",
                           "narration": f"This is line {k + 1} of the test story."} for k in range(n)]}


def fill(schema):
    t = schema.get("type")
    if "enum" in schema:
        return schema["enum"][0]
    if t == "object":
        return {k: fill(v) for k, v in (schema.get("properties") or {}).items()}
    if t == "array":
        return [fill(schema.get("items") or {"type": "string"}) for _ in range(max(1, int(schema.get("minItems") or 1)))]
    if t in ("integer", "number"):
        return 1
    if t == "boolean":
        return False
    return "test words"


# ---------------------------------------------------------------- the MCP client

class Answer:
    def __init__(self, result):
        self.result = result
        self.error = bool(result.get("isError"))
        self.blocks = result.get("content") or []
        self.texts = [b.get("text", "") for b in self.blocks if b.get("type") == "text"]
        self.text = self.texts[0] if self.texts else ""
        self.images = [(b["mimeType"], base64.b64decode(b["data"])) for b in self.blocks if b.get("type") == "image"]
        try:
            self.data = json.loads(self.text)
        except ValueError:
            self.data = None


class Mcp:
    """Speaks MCP to mcp_server.py over its standard input and output, as an AI app does."""

    def __init__(self, env, log_path):
        self.log = open(log_path, "w", encoding="utf-8")
        self.proc = subprocess.Popen([sys.executable, str(HERE / "mcp_server.py")], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=self.log, env=env)
        self.answers, self.cv, self.next = {}, threading.Condition(), 0
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.proc.stdout:
            msg = json.loads(line.decode("utf-8"))
            with self.cv:
                for m in msg if isinstance(msg, list) else [msg]:
                    self.answers.setdefault(m.get("id"), []).append(m)
                self.cv.notify_all()

    def send(self, obj):
        self.proc.stdin.write(((obj if isinstance(obj, str) else json.dumps(obj)) + "\n").encode("utf-8"))
        self.proc.stdin.flush()

    def wait(self, mid, timeout=120):
        end = time.time() + timeout
        with self.cv:
            while not self.answers.get(mid):
                left = end - time.time()
                if left <= 0:
                    raise TimeoutError(f"no answer to request {mid}")
                self.cv.wait(left)
            return self.answers[mid].pop(0)

    def request(self, method, params=None, timeout=120):
        self.next += 1
        mid = self.next
        self.send({"jsonrpc": "2.0", "id": mid, "method": method, **({"params": params} if params is not None else {})})
        return self.wait(mid, timeout)

    def tool(self, which, /, **args):   # `which` is positional only: tools have arguments called name too
        r = self.request("tools/call", {"name": which, "arguments": args}, 240)
        if "error" in r:
            raise AssertionError(f"{which}: JSON-RPC error {r['error']}")
        return Answer(r["result"])

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=20)
        except Exception:
            self.proc.kill()
        self.log.close()


# ---------------------------------------------------------------- checks

RESULTS = []


def check(what, fn):
    try:
        detail = fn()
        RESULTS.append(True)
        print(f"  pass  {what}" + (f"   {detail}" if detail else ""), flush=True)
        return True
    except Exception as e:
        RESULTS.append(False)
        print(f"  FAIL  {what}   {type(e).__name__}: {str(e)[:600]}", flush=True)
        if os.environ.get("MCP_CHECK_TRACE"):
            traceback.print_exc()
        return False


def must(cond, what="it did not hold"):
    if not cond:
        raise AssertionError(what)


def section(title):
    print(f"\n{title}", flush=True)


def ok(ans):
    if ans.error:
        raise AssertionError("the tool said: " + ans.text[:500])
    return ans.data if ans.data is not None else ans.text


def refused(ans, *words):
    if not ans.error:
        raise AssertionError("it was not refused: " + ans.text[:300])
    missing = [w for w in words if w.lower() not in ans.text.lower()]
    if missing:
        raise AssertionError(f"the refusal does not say {missing}: " + ans.text[:400])
    return ans.text[:110]


def jpeg_size(data):
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        i += 2 + struct.unpack(">H", data[i + 2:i + 4])[0]
    return None


def one_jpeg(ans, longest=None):
    ok(ans)
    if not ans.images:
        raise AssertionError("no picture came back: " + " | ".join(ans.texts)[:300])
    mime, data = ans.images[0]
    if mime != "image/jpeg" or data[:3] != b"\xff\xd8\xff":
        raise AssertionError(f"not a JPEG ({mime})")
    size = jpeg_size(data)
    if longest and size and max(size) > longest:
        raise AssertionError(f"{size} is bigger than {longest} pixels")
    return f"{len(ans.images)} JPEG, {size[0]}x{size[1]}, {len(data) // 1024} KB" if size else f"{len(data)} bytes"


def main():
    if not FFMPEG:
        print("ffmpeg was not found: the stand-in engine needs it to draw its test pictures.")
        return 1
    tmp = Path(tempfile.mkdtemp(prefix="penguin-mcp-check-"))
    data, engine = tmp / "data", tmp / "engine"
    for name in ("diffusion_models/qwen_image_2.1_turbo_int8_convrot.safetensors",
                 "text_encoders/qwen3vl_8b_w4a8.safetensors", "vae/qwen_image_2.1_vae_bf16.safetensors",
                 "diffusion_models/wan2.2_ti2v_5B_fp16.safetensors",
                 "text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors", "vae/wan2.2_vae.safetensors"):
        f = engine / "models" / name   # empty: the app only looks whether the files are there
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"")
    for d in ("input", "output", "custom_nodes"):
        (engine / d).mkdir(parents=True, exist_ok=True)
    data.mkdir()
    files = tmp / "files"
    files.mkdir()
    ffmpeg("-f", "lavfi", "-i", "testsrc2=size=512x512", "-frames:v", "1", files / "pip.png")
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=150:duration=12", files / "my voice.wav")   # a stand-in for someone talking
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=3", files / "tune.wav")

    comfy, ollama = Comfy(engine), Ollama()
    port = free_port()
    app_url = f"http://127.0.0.1:{port}"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("STORYBOARD_", "COMFY_", "OLLAMA_"))}
    env.update(STORYBOARD_DATA=str(data), STORYBOARD_PORT=str(port), STORYBOARD_NO_BROWSER="1", MUSIC_NO_FETCH="1",
               PYTHONUTF8="1", STORYBOARD_PLAY_STANDIN="1", STORYBOARD_PLAY_STANDIN_SECONDS="1",
               STORYBOARD_VOICE_ENGINE=str(tmp / "no-voice-engine"), CLAUDE_BIN=str(tmp / "no-claude"),
               COMFY_DIR=str(engine), COMFY_URL=comfy.url, OLLAMA_URL=ollama.url)
    app_log = open(tmp / "app.log", "w", encoding="utf-8")
    app = subprocess.Popen([sys.executable, str(HERE / "app.py")], cwd=str(HERE), env=env, stdout=app_log,
                           stderr=subprocess.STDOUT)
    mcps = []
    print(f"MCP check: a copy of the app on port {port}, stand-in ComfyUI {comfy.url}, stand-in Ollama {ollama.url}")
    print(f"throwaway folder: {tmp}")
    try:
        def app_state():
            with OPENER.open(app_url + "/api/state", timeout=10) as r:
                return json.loads(r.read().decode())

        end = time.time() + 90
        while True:
            try:
                st = app_state()
                if st.get("comfy") == "up" and st.get("text_models"):
                    break
            except Exception:
                pass
            if app.poll() is not None or time.time() > end:
                raise RuntimeError("the app copy did not start; its log ends:\n" + (tmp / "app.log").read_text()[-2000:])
            time.sleep(0.5)

        def wait_state(test, what, timeout=30):
            end = time.time() + timeout
            while time.time() < end:
                st = app_state()
                if test(st):
                    return st
                time.sleep(0.5)
            raise AssertionError("the app never showed " + what)

        server_env = {k: v for k, v in os.environ.items() if not k.startswith("STORYBOARD_")}
        server_env.update(STORYBOARD_URL=app_url, STORYBOARD_DATA=str(data), PYTHONUTF8="1",
                          STORYBOARD_MCP_TEST_MEMORY="normal", STORYBOARD_MCP_TEST_PROGRAMS="")
        mcp = Mcp(server_env, tmp / "mcp-server.log")
        mcps.append(mcp)
        run(mcp, comfy, ollama, app_state, wait_state, server_env, files, data, tmp, mcps)
    except Exception:
        RESULTS.append(False)
        print("  FAIL  the check itself stopped:\n" + traceback.format_exc())
    finally:
        for m in mcps:
            m.close()
        app.terminate()
        try:
            app.wait(timeout=20)
        except subprocess.TimeoutExpired:
            app.kill()
        app_log.close()
        comfy.stop()
        ollama.stop()
    passed = sum(RESULTS)
    print(f"\n{passed} of {len(RESULTS)} MCP checks passed.")
    if all(RESULTS) and not KEEP:
        shutil.rmtree(tmp, ignore_errors=True)
    else:
        print(f"The throwaway folder is kept: {tmp} (app.log and mcp-server.log are in it)")
    return 0 if RESULTS and all(RESULTS) else 1


def run(mcp, comfy, ollama, app_state, wait_state, server_env, files, data, tmp, mcps):
    S = {}   # what the checks found, for the checks after them

    def tool(which, /, **args):
        return mcp.tool(which, **args)

    def movie_now(pid, shots=None):
        return ok(tool("get_movie", movie=pid, **({"shots": shots} if shots else {})))

    def wait_idle(pid, timeout=240):
        end = time.time() + timeout
        while time.time() < end:
            d = ok(tool("studio_status", movie=pid))
            if not d["now_making"] and not d["waiting"]["count"]:
                if d["failed"]:
                    raise AssertionError("jobs failed: " + json.dumps(d["failed"])[:600])
                return d
            time.sleep(1.5)
        raise AssertionError("the queue did not finish in time")

    # ------------------------------------------------------------ the protocol
    section("The protocol")

    def initialize():
        r = mcp.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "mcp_check", "version": "1"}})["result"]
        assert r["protocolVersion"] == "2025-06-18", r["protocolVersion"]
        assert r["serverInfo"]["name"] == "penguin-movie-studio" and "tools" in r["capabilities"]
        assert "studio_status" in r["instructions"]
        mcp.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return f"{r['serverInfo']['title']} {r['serverInfo']['version']}, protocol {r['protocolVersion']}"
    check("initialize, then the initialized notification", initialize)

    def tools_list():
        tools = mcp.request("tools/list")["result"]["tools"]
        names = {t["name"] for t in tools}
        assert names == TOOLS, f"missing {TOOLS - names}, extra {names - TOOLS}"
        for t in tools:
            sch = t["inputSchema"]
            assert sch["type"] == "object" and set(sch["required"]) <= set(sch["properties"]), t["name"]
            assert len(t["description"]) > 80, t["name"]
        hints = {t["name"]: t["annotations"] for t in tools}
        assert hints["delete_movie"]["destructiveHint"] and hints["get_movie"]["readOnlyHint"]
        assert not hints["make"]["readOnlyHint"]
        return f"{len(tools)} tools, all with descriptions, schemas and hints"
    check("tools/list", tools_list)
    check("ping", lambda: must(mcp.request("ping")["result"] == {}))

    def parse_error():
        mcp.send("this is not JSON")
        r = mcp.wait(None, 20)
        assert r["error"]["code"] == -32700, r
    check("a line that is not JSON gets a parse error", parse_error)

    def batch():
        mcp.send([{"jsonrpc": "2.0", "id": 9001, "method": "ping"}, {"jsonrpc": "2.0", "id": 9002, "method": "ping"}])
        assert mcp.wait(9001, 20)["result"] == {} and mcp.wait(9002, 20)["result"] == {}
    check("a batch of two pings", batch)
    check("an unknown method is an error", lambda: must(mcp.request("no/such/thing")["error"]["code"] == -32601))
    check("an unknown tool is an error",
          lambda: must(mcp.request("tools/call", {"name": "fly", "arguments": {}})["error"]["code"] == -32602))
    check("a missing argument is said plainly", lambda: refused(tool("get_movie"), "Missing", "movie"))

    def side_by_side():   # tools/call answers come back in any order; each finds its own id
        ids = []
        for k in range(4):
            mcp.next += 1
            ids.append(mcp.next)
            mcp.send({"jsonrpc": "2.0", "id": mcp.next, "method": "tools/call",
                      "params": {"name": "studio_status", "arguments": {}}})
        for mid in ids:
            assert not mcp.wait(mid, 60)["result"].get("isError")
        return "4 calls at once"
    check("several calls at once", side_by_side)

    # ------------------------------------------------------------ the studio and its queue
    section("The studio and its queue")

    def status_first():
        d = ok(tool("studio_status"))
        assert d["comfyui"]["state"] == "up" and d["comfyui"]["queue"]["not_the_apps_own"] == 0, d["comfyui"]
        assert d["heavy_work_may_start"] is True, d["why_not"]
        assert d["installed"]["script_writer"]["models"] == ["standin-writer:latest"]
        assert d["installed"]["narrator"]["voices"] == len(Ollama.VOICES)
        return d["summary"][:110]
    check("studio_status", status_first)
    check("set_queue_mode paused", lambda: must(ok(tool("set_queue_mode", mode="paused"))["mode"] == "paused"))
    check("a night time that is not a time is refused",
          lambda: refused(tool("set_queue_mode", mode="night", night_start="late"), "22:00"))

    def night_hours():
        d = ok(tool("set_queue_mode", mode="night", night_start="23:30", night_end="06:15"))
        assert d["night_hours"] == "23:30 to 06:15", d
        d = ok(tool("set_queue_mode", mode="paused"))
        return d["summary"]
    check("night mode with its hours, then paused again", night_hours)

    # ------------------------------------------------------------ a movie written by hand
    section("A movie written by hand")

    def create():
        d = ok(tool("create_movie", name="Pip and the Lighthouse", kind="movie", shape="wide",
                    look="bright paper cut-out style, soft daylight",
                    idea="A penguin brings a lost hat back to the lighthouse keeper.",
                    characters=[{"name": "Pip", "description": "a small round penguin with a red knitted scarf",
                                 "voice": "Hugh", "pitch": 1.2},
                                {"name": "Gull", "description": "a scruffy grey seagull with one bent feather"}],
                    shots=[{"picture": "Pip stands on a sunny pier holding a blue hat, wide shot, morning",
                            "who": ["Pip"], "narration": "Pip found a hat.", "spoken_by": "Pip", "camera": "push"},
                           {"picture": "Gull lands on a post beside Pip, medium shot", "who": ["Pip", "Gull"],
                            "motion": "Gull flaps once and settles", "sounds": "waves, gulls far away", "seconds": 10},
                           {"picture": "Pip walks on along the pier", "starts_from": "previous",
                            "motion": "Pip waddles toward the lighthouse"},
                           {"picture": "The lighthouse at sunset with Pip at its door, wide shot", "title": "THE END"}]))
        assert d["shots"] == 4 and not d.get("problems"), d
        S["a"] = d["movie"]
        return d["summary"][:110]
    check("create_movie with characters and four shots", create)

    def read_back():
        m = movie_now(S["a"])
        sh, cast = m["shots"], {c["name"]: c for c in m["characters"]}
        assert [s["number"] for s in sh] == [1, 2, 3, 4]
        assert sh[0]["picture"].startswith("Pip stands on a sunny pier") and sh[0]["camera"] == "push"
        assert sh[0]["spoken_by"] == "Pip (their own voice)", sh[0]["spoken_by"]
        assert sh[1]["seconds"] == 10 and sh[1]["sounds"] == "waves, gulls far away"
        assert sh[2]["starts_from"] == "previous" and sh[3]["title"] == "THE END"
        assert sh[0]["picture_made"] is False and sh[0]["video_made"] is False
        assert set(cast) == {"Pip", "Gull"} and cast["Pip"]["voice"] == "Hugh" and cast["Pip"]["pitch"] == 1.2, cast
        assert m["look"] == "bright paper cut-out style, soft daylight" and m.get("finished_movie") is None, m.get("look")
        S["cast"] = {n: c["id"] for n, c in cast.items()}
        return m["summary"][:110]
    check("get_movie reads it back in plain words", read_back)
    check("list_movies finds it by a word of its name",
          lambda: must([x["id"] for x in ok(tool("list_movies", search="lighthouse"))["movies"]] == [S["a"]]))

    def some_shots():
        m = movie_now(S["a"], "2-3")
        assert [s["number"] for s in m["shots"]] == [2, 3] and m["shots_shown"] == "2 of 4", m.get("shots_shown")
    check("get_movie with only some shots", some_shots)

    def settings():
        d = ok(tool("change_movie", movie="Pip and the Lighthouse", look="paper cut-out, golden hour",
                    narrator={"on": True, "voice": "spencer", "music": "quiet"},
                    captions={"on": True, "style": "box", "size": "large", "place": "top"},
                    music={"on": False}, sounds={"on": True, "level": "loud"}, say_it_like_this={"Pip": "Pipp"}))
        now = d["now"]
        assert now["look"] == "paper cut-out, golden hour" and now["narrator"]["voice"] == "Spencer", now
        assert now["captions"]["style"] == "box" and now["captions"]["place"] == "top" and now["say_it_like_this"] == {"Pip": "Pipp"}
        d = ok(tool("change_movie", movie=S["a"], say_it_like_this={"Pip": "", "Gull": "Gul"}))
        assert d["now"]["say_it_like_this"] == {"Gull": "Gul"}, d["now"]
        return d["summary"]
    check("change_movie: look, narrator, captions, music, sounds, words said differently", settings)
    check("a voice that is not here is refused",
          lambda: refused(tool("change_movie", movie=S["a"], narrator={"voice": "Nobody"}), "no voice called"))
    check("change_movie with nothing to change is refused", lambda: refused(tool("change_movie", movie=S["a"]), "Nothing"))

    def shot_update():
        d = ok(tool("change_shot", movie=S["a"], shot=2, motion="Gull hops closer", camera="orbit", seconds=3))
        s = d["shot"]
        assert s["motion"] == "Gull hops closer" and s["camera"] == "orbit" and s["seconds"] == 3, s
        return d["summary"]
    check("change_shot: motion, camera, seconds", shot_update)
    check("an unknown camera move is refused", lambda: refused(tool("change_shot", movie=S["a"], shot=2, camera="sideways"), "camera"))
    check("a length the video model cannot make is refused", lambda: refused(tool("change_shot", movie=S["a"], shot=2, seconds=7), "seconds"))
    check("a shot that is not there is refused", lambda: refused(tool("change_shot", movie=S["a"], shot=9, motion="x"), "4 shots"))

    def add_move_delete():
        d = ok(tool("change_shot", movie=S["a"], action="add", picture="Pip waves goodbye from the boat"))
        assert d["shot"]["number"] == 5, d
        d = ok(tool("change_shot", movie=S["a"], shot=5, action="move_earlier"))
        assert d["shot"] == 4, d
        refused(tool("change_shot", movie=S["a"], shot=4, action="delete"), "confirm")
        ok(tool("change_shot", movie=S["a"], shot=4, action="delete", confirm=True))
        sh = movie_now(S["a"])["shots"]
        assert len(sh) == 4 and all("waves goodbye" not in s.get("picture", "") for s in sh)
        return "added as 5, moved to 4, deleted with confirm"
    check("change_shot: add, move earlier, delete (only with confirm)", add_move_delete)

    def go_on():
        d = ok(tool("change_shot", movie=S["a"], shot=1, action="continue_scene", motion="Pip turns to the sea"))
        s = d["shot"]
        assert s["number"] == 2 and s["starts_from"] == "previous" and s["motion"] == "Pip turns to the sea", s
        ok(tool("change_shot", movie=S["a"], shot=2, action="delete", confirm=True))
        return d["summary"][:110]
    check("change_shot: continue_scene", go_on)
    check("switching versions with only one is refused",
          lambda: refused(tool("change_shot", movie=S["a"], shot=1, action="older_picture"), "nothing to switch"))

    # ------------------------------------------------------------ characters
    section("Characters")

    def char_update():
        d = ok(tool("change_character", movie=S["a"], character="gull", description="a big white seagull with a yellow beak"))
        assert d["character"]["description"] == "a big white seagull with a yellow beak"
        assert d["character"]["id"] == S["cast"]["Gull"], "the id changed"
        return d["summary"]
    check("change_character: a new description keeps the same character", char_update)

    def char_add_remove():
        d = ok(tool("change_character", movie=S["a"], action="add", name="Captain",
                    description="an old walrus in a navy coat with brass buttons"))
        assert d["character"]["name"] == "Captain"
        refused(tool("change_character", movie=S["a"], action="add", name="pip"), "already")
        refused(tool("change_character", movie=S["a"], character="Captain", action="remove"), "confirm")
        ok(tool("change_character", movie=S["a"], character="Captain", action="remove", confirm=True))
        m = movie_now(S["a"])
        names = {c["name"] for c in m["characters"]}
        assert names == {"Pip", "Gull"}, names
        assert next(c for c in m["characters"] if c["name"] == "Pip")["voice"] == "Hugh", "Pip lost the voice"
        return "added, a second Pip refused, removed with confirm; Pip kept the voice"
    check("change_character: add, remove (only with confirm)", char_add_remove)

    def char_voice_name():
        d = ok(tool("change_character", movie=S["a"], character="Pip", voice="Preston", pitch=0.9))
        assert d["character"]["voice"] == "Preston" and d["character"]["pitch"] == 0.9, d["character"]
        d = ok(tool("change_character", movie=S["a"], character="Pip", name="Pipper"))
        assert d["character"]["name"] == "Pipper"
        d = ok(tool("change_character", movie=S["a"], character="Pipper", name="Pip"))
        assert movie_now(S["a"], "1")["shots"][0]["spoken_by"] == "Pip (their own voice)"
        return "voice Preston at 0.9, renamed and back"
    check("change_character: voice, pitch, name", char_voice_name)

    def char_picture():
        d = ok(tool("change_character", movie=S["a"], character="Pip", picture_file=str(files / "pip.png")))
        assert d["character"].get("picture") and d["character"].get("picture_chosen_by_hand") is True, d["character"]
        return one_jpeg(tool("look_at_picture", movie=S["a"], character="Pip", size="small"), 512)
    check("change_character: a picture from a file, then look_at_picture shows it", char_picture)
    check("a picture file that is not there is refused",
          lambda: refused(tool("change_character", movie=S["a"], character="Pip", picture_file=str(files / "none.png")), "no file"))

    # ------------------------------------------------------------ the queue, paused
    section("Making, with the queue paused")

    def queue_up():
        ok(tool("change_character", movie=S["a"], character="Gull", action="make_picture"))
        d = ok(tool("make", movie=S["a"], what="pictures"))
        pics = len(d["queued"])
        assert pics == 3, d   # shot 3 starts from shot 2's last frame, so it has no picture of its own
        d = ok(tool("make", movie=S["a"], what="videos"))
        assert len(d["queued"]) == 4, d
        refused(tool("make", movie=S["a"], what="pictures"), "already")
        st = ok(tool("studio_status", movie=S["a"]))
        assert st["waiting"]["count"] == 8 and not st["now_making"], st["waiting"]["count"]
        S["jobs"] = [j["id"] for j in st["waiting"]["next"]]
        return f"1 character picture, {pics} pictures and 4 videos wait: " + d["summary"][:60]
    check("make pictures and videos while paused: they wait", queue_up)

    def front_cancel():
        last = S["jobs"][-1]
        ok(tool("manage_queue", action="move_to_front", job=last))
        assert ok(tool("studio_status", movie=S["a"]))["waiting"]["next"][0]["id"] == last
        ok(tool("manage_queue", action="cancel", job=last))
        assert ok(tool("studio_status", movie=S["a"]))["waiting"]["count"] == 7
        ok(tool("manage_queue", action="retry", job=last))
        assert ok(tool("studio_status", movie=S["a"]))["waiting"]["count"] == 8
        d = ok(tool("manage_queue", action="cancel_movie", movie=S["a"]))
        assert ok(tool("studio_status", movie=S["a"]))["waiting"]["count"] == 0
        d2 = ok(tool("manage_queue", action="retry_movie", movie=S["a"]))
        assert ok(tool("studio_status", movie=S["a"]))["waiting"]["count"] == 8
        ok(tool("manage_queue", action="cancel_movie", movie=S["a"]))
        return d["summary"] + " / " + d2["summary"][:40]
    check("manage_queue: to the front, cancel, retry, cancel and retry a whole movie", front_cancel)
    check("a job that is not there is refused", lambda: refused(tool("manage_queue", action="cancel", job="jdeadbeef"), "no job"))

    def remake_preview():
        before = len(app_state()["jobs"])
        d = ok(tool("make", movie=S["a"], what="remake"))
        assert "confirm=true" in d["summary"] and len(app_state()["jobs"]) == before, d
        return d["summary"][:110]
    check("make remake without confirm only says what it would make", remake_preview)
    check("make finished_movie with no videos is refused plainly",
          lambda: refused(tool("make", movie=S["a"], what="finished_movie"), "no finished videos"))
    check("finished_movie where, before there is one",
          lambda: must(ok(tool("finished_movie", movie=S["a"]))["finished_movie"] is None))
    check("look_at_picture of a shot with no picture yet is refused plainly",
          lambda: refused(tool("look_at_picture", movie=S["a"], shot=1), "no picture yet"))

    # ------------------------------------------------------------ voices
    section("Voices")

    def voice_list():
        d = ok(tool("voices"))
        assert sorted(d["narrator_voices"]) == sorted(Ollama.VOICES) and d["voice_maker_ready"] is False, d
        return d["summary"]
    check("voices: list", voice_list)
    check("making a voice without consent is refused",
          lambda: refused(tool("voices", action="make", name="Test Voice", recording_file=str(files / "my voice.wav")), "consent"))

    def voice_make():
        d = ok(tool("voices", action="make", name="Test Voice", recording_file=str(files / "my voice.wav"),
                    consent="my own voice"))
        assert d["voice"]["name"] == "Test Voice" and 10 <= d["voice"]["seconds"] <= 13, d
        assert [v["name"] for v in ok(tool("voices"))["your_voices"]] == ["Test Voice"]
        # the app speaks in one of your own voices only with the voice maker, which this copy does not have
        refused(tool("change_shot", movie=S["a"], shot=4, narration="And home again.", spoken_by="test voice"), "voice maker")
        ok(tool("voices", action="rename", voice="Test Voice", name="Second Voice"))
        assert [v["name"] for v in ok(tool("voices"))["your_voices"]] == ["Second Voice"]
        refused(tool("voices", action="remove", voice="Second Voice"), "confirm")
        ok(tool("voices", action="remove", voice="Second Voice", confirm=True))
        assert ok(tool("voices"))["your_voices"] == []
        return d["summary"]
    check("voices: make (with consent), rename, remove (only with confirm); a line waits for the voice maker", voice_make)

    # ------------------------------------------------------------ music
    section("Song and soundtrack")

    def soundtrack():
        ok(tool("soundtrack", movie=S["a"], action="use_file", file=str(files / "tune.wav")))
        assert movie_now(S["a"])["settings"]["soundtrack"] == "tune.wav"
        refused(tool("soundtrack", movie=S["a"], action="remove"), "confirm")
        ok(tool("soundtrack", movie=S["a"], action="remove", confirm=True))
        assert "soundtrack" not in movie_now(S["a"])["settings"]
        return "used, then taken away with confirm"
    check("soundtrack: use a music file, remove it", soundtrack)
    check("soundtrack: list the Music studio's pieces",
          lambda: ok(tool("soundtrack", action="list_studio_pieces"))["summary"])
    song_tools = (HERE.parent / "song-engine" / "venv").exists()
    if not song_tools:
        check("a song is refused while the song tools are not set up (nothing is downloaded)",
              lambda: refused(tool("soundtrack", movie=S["a"], action="use_song", file=str(files / "tune.wav")),
                              "downloads", "Hugging Face"))
        check("a music video from a song is refused the same way",
              lambda: refused(tool("make_movie_from_idea", idea="a song test", song_file=str(files / "tune.wav")),
                              "not set up"))
    else:
        check("a song would replace the shots, so it needs confirm",
              lambda: refused(tool("soundtrack", movie=S["a"], action="use_song", file=str(files / "tune.wav")), "confirm"))

    # ------------------------------------------------------------ heavy work is refused while others use ComfyUI
    section("Heavy work waits for a quiet engine and calm memory")

    def queue_one():
        ok(tool("make", movie=S["a"], what="pictures", shots=[1]))

    def quiet_engine():
        comfy.post("/test/others", {"running": 0, "ended_ago": None})
        wait_state(lambda st: (st.get("comfy_queue") or {}).get("others") == 0
                   and (st.get("comfy_queue") or {}).get("others_ended") is None, "a quiet engine")

    def others_running():
        comfy.post("/test/others", {"running": 1, "ended_ago": None})
        try:
            wait_state(lambda st: (st.get("comfy_queue") or {}).get("others") == 1, "the work of others")
            queue_one()   # only waiting: allowed
            why = refused(tool("set_queue_mode", mode="now"), "not the app's own")
            refused(tool("set_queue_mode", mode="now", user_says_nothing_else_is_running=True), "not the app's own")
            refused(tool("make_movie_from_idea", idea="a test"), "not the app's own")
            d = ok(tool("studio_status"))
            assert d["heavy_work_may_start"] is False and d["comfyui"]["queue"]["not_the_apps_own"] == 1, d["comfyui"]
            return why
        finally:
            ok(tool("set_queue_mode", mode="paused"))
            ok(tool("manage_queue", action="cancel_movie", movie=S["a"])) if S.get("a") and app_state()["jobs"] else None
            quiet_engine()
    check("while ComfyUI runs work that is not the app's own, the queue is not started (whatever the user says)", others_running)

    def stop_only_ours():
        def stop_one(there, where):
            queue_one()
            # the way the app's own page starts the queue: only the MCP server refuses to while others are at work
            start = urllib.request.Request(server_env["STORYBOARD_URL"] + "/api/settings", data=b'{"mode": "now"}',
                                           headers={"Content-Type": "application/json", "X-Storyboard": "1"})
            OPENER.open(start, timeout=10).close()
            st = wait_state(lambda st: there() and any(j["status"] == "running" for j in st["jobs"]), f"a job {where}")
            job = next(j["id"] for j in st["jobs"] if j["status"] == "running")
            ok(tool("manage_queue", action="cancel", job=job))
            wait_state(lambda st: any(j["id"] == job and j["status"] == "cancelled" for j in st["jobs"]), "that it was stopped")
            ok(tool("set_queue_mode", mode="paused"))
            must(not there(), f"the stopped job is still {where}")
        try:
            comfy.post("/test/others", {"running": 1, "ended_ago": None})
            stop_one(lambda: comfy.waiting, "waiting in ComfyUI's queue")
            must(comfy.others_running == 1, "the work of others was stopped with it")
            comfy.post("/test/others", {"running": 0, "ended_ago": None})
            comfy.slow = True
            stop_one(lambda: comfy.running, "being made")
            return "one waiting behind the work of others, one being made"
        finally:
            comfy.slow = False
            ok(tool("set_queue_mode", mode="paused"))
            tool("manage_queue", action="cancel_movie", movie=S["a"])   # what is left when a step failed; else it finds nothing
            quiet_engine()
    check("stopping a job of the app stops only that job: the work of others in ComfyUI goes on", stop_only_ours)

    def others_lately():
        comfy.post("/test/others", {"running": 0, "ended_ago": 120})
        try:
            wait_state(lambda st: (st.get("comfy_queue") or {}).get("others") == 0
                       and (st.get("comfy_queue") or {}).get("others_ended") is not None, "the recent work of others")
            queue_one()   # only waiting: allowed
            why = refused(tool("set_queue_mode", mode="now"), "finished work")
            refused(tool("make_movie_from_idea", idea="a test"), "finished work")
            d = ok(tool("set_queue_mode", mode="now", user_says_nothing_else_is_running=True))
            assert d["mode"] == "now"
            wait_idle(S["a"])
            assert movie_now(S["a"], "1")["shots"][0]["picture_made"] is True
            return why
        finally:
            ok(tool("set_queue_mode", mode="paused"))
            quiet_engine()
    check("just after work of others (a film kit between clips): refused unless the user says nothing else runs", others_lately)

    def memory_pressure():
        env = dict(server_env, STORYBOARD_MCP_TEST_MEMORY="warning")
        other = Mcp(env, tmp / "mcp-server-2.log")
        mcps.append(other)
        other.request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                     "clientInfo": {"name": "mcp_check", "version": "1"}})
        ok(other.tool("make", movie=S["a"], what="videos", shots=[1]))   # waits: allowed
        why = refused(other.tool("set_queue_mode", mode="now"), "memory", "pressure")
        refused(other.tool("set_queue_mode", mode="now", user_says_nothing_else_is_running=True), "pressure")
        refused(other.tool("make_movie_from_idea", idea="a test"), "pressure")
        ok(tool("manage_queue", action="cancel_movie", movie=S["a"]))
        return why
    check("while memory is under pressure, the queue is not started (whatever the user says)", memory_pressure)

    def after_a_crash():
        logf = data / "comfyui.log"   # the app keeps ComfyUI's log here; this one ends the way a crash ends it
        logf.write_text("Starting server\nTo see the GUI go to: http://127.0.0.1:8188\ngot prompt\n"
                        "Fatal Python error: Segmentation fault\n\nStack (most recent call first):\n", encoding="utf-8")
        try:
            queue_one()   # only waiting: allowed
            why = refused(tool("set_queue_mode", mode="now"), "crash", "Segmentation fault")
            refused(tool("make_movie_from_idea", idea="a test"), "crash")
            d = ok(tool("studio_status"))
            assert d["heavy_work_may_start"] is False and "Segmentation fault" in (d["comfyui"]["last_crash"] or ""), d["comfyui"]
            assert ok(tool("set_queue_mode", mode="now", user_says_nothing_else_is_running=True))["mode"] == "now"
            wait_idle(S["a"])
            ok(tool("set_queue_mode", mode="paused"))
            long_ago = time.time() - 1860
            os.utime(logf, (long_ago, long_ago))
            queue_one()
            assert ok(tool("set_queue_mode", mode="now"))["mode"] == "now"   # half an hour after the crash: allowed
            wait_idle(S["a"])
            return why
        finally:
            ok(tool("set_queue_mode", mode="paused"))
            logf.unlink(missing_ok=True)
    check("after ComfyUI crashed, heavy work waits half an hour unless the user says nothing else runs", after_a_crash)

    def other_programs_at_work():
        if os.name == "nt":
            return "not tried on Windows: its list of programs shows no command lines"
        kit = data / "demos" / "test-kit"   # a kit script run by a short name from its own folder, as kits are
        kit.mkdir(parents=True, exist_ok=True)
        (kit / "next.sh").write_text("while :; do sleep 1; done\n", encoding="utf-8")
        (tmp / "Blender").symlink_to(sys.executable)   # shows as "Blender -b ..." in the list of programs
        blender = subprocess.Popen([str(tmp / "Blender"), "-b", "-c", "import time; time.sleep(120)"])
        script = subprocess.Popen(["/bin/sh", "./next.sh"], cwd=str(kit))
        try:
            env = {k: v for k, v in server_env.items() if k != "STORYBOARD_MCP_TEST_PROGRAMS"}   # the real list
            other = Mcp(env, tmp / "mcp-server-3.log")
            mcps.append(other)
            other.request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                         "clientInfo": {"name": "mcp_check", "version": "1"}})
            queue_one()   # only waiting: allowed
            why = refused(other.tool("set_queue_mode", mode="now", user_says_nothing_else_is_running=True),
                          f"Blender rendering without a window (pid {blender.pid})",
                          f"demos/test-kit/next.sh (pid {script.pid})")
            d = ok(other.tool("studio_status"))
            mine = [w for w in d["other_programs"] if f"pid {blender.pid})" in w or f"pid {script.pid})" in w]
            assert d["heavy_work_may_start"] is False and len(mine) == 2, d["other_programs"]
            return why
        finally:
            for p in (blender, script):
                p.kill()
                p.wait()
            ok(tool("manage_queue", action="cancel_movie", movie=S["a"])) if S.get("a") and app_state()["jobs"] else None
            shutil.rmtree(data / "demos", ignore_errors=True)
    check("while Blender renders or a kit script runs (stand-ins), the queue is not started and both are named "
          "(whatever the user says)", other_programs_at_work)

    # ------------------------------------------------------------ a whole movie on the stand-in engine
    section("A movie from an idea, made on the stand-in engine")

    def from_idea():
        chats = ollama.chats
        d = ok(tool("make_movie_from_idea", idea="A penguin finds a lost hat and brings it home", seconds=15,
                    shot_seconds=5, music="none"))
        S["b"] = d["movie"]
        end = time.time() + 60
        while movie_now(S["b"]).get("writing_script"):
            assert time.time() < end, "the script was not written in time"
            time.sleep(0.5)
        m = movie_now(S["b"])
        assert ollama.chats == chats + 1 and m["name"] == "The Lost Hat" and len(m["shots"]) == 3, m["summary"]
        assert {c["name"] for c in m["characters"]} == {"Pip", "Gull"}
        return m["summary"][:110]
    check("make_movie_from_idea: the script writer writes three shots", from_idea)
    check("set_queue_mode now", lambda: must(ok(tool("set_queue_mode", mode="now"))["mode"] == "now"))

    def character_pictures():
        d = ok(tool("make", movie=S["b"], what="character_pictures"))
        assert len(d["queued"]) == 2, d
        wait_idle(S["b"])
        cast = movie_now(S["b"])["characters"]
        assert all(c.get("picture") for c in cast), cast
        return d["summary"][:110]
    check("make character_pictures", character_pictures)

    def pictures():
        d = ok(tool("make", movie=S["b"], what="pictures"))
        assert len(d["queued"]) == 3, d
        wait_idle(S["b"])
        assert all(s["picture_made"] for s in movie_now(S["b"])["shots"])
        return d["summary"][:110]
    check("make pictures", pictures)
    check("look_at_picture: a shot's picture (medium)", lambda: one_jpeg(tool("look_at_picture", movie=S["b"], shot=1), 768))
    check("look_at_picture: small", lambda: one_jpeg(tool("look_at_picture", movie=S["b"], shot=1, size="small"), 512))
    check("look_at_picture: with its words", lambda: one_jpeg(tool("look_at_picture", movie=S["b"], shot=2, kind="with_words")))
    check("look_at_picture: a character", lambda: one_jpeg(tool("look_at_picture", movie=S["b"], character="Gull")))

    def videos():
        ok(tool("change_shot", movie=S["b"], shot=2, starts_from="previous"))
        d = ok(tool("make", movie=S["b"], what="videos"))
        assert len(d["queued"]) == 3, d
        wait_idle(S["b"])
        assert all(s["video_made"] for s in movie_now(S["b"])["shots"])
        return d["summary"][:110]
    check("make videos (shot 2 carries on from shot 1)", videos)

    def frames():
        ans = tool("look_at_picture", movie=S["b"], shot=1, kind="video")
        ok(ans)
        assert len(ans.images) == 3 and all(m == "image/jpeg" for m, _ in ans.images), len(ans.images)
        one = tool("look_at_picture", movie=S["b"], shot=1, kind="video", at_seconds=1)
        ok(one)
        assert len(one.images) == 1, len(one.images)
        return "first, middle and last frame; one frame at 1 s"
    check("look_at_picture: frames of a video", frames)
    check("look_at_picture: the frame a carried-on shot starts from",
          lambda: one_jpeg(tool("look_at_picture", movie=S["b"], shot=2, kind="start_frame")))

    def versions():
        ok(tool("make", movie=S["b"], what="videos", shots=[1]))
        wait_idle(S["b"])
        d = ok(tool("change_shot", movie=S["b"], shot=1, action="older_video"))
        assert "version 1 of 2" in d["summary"], d
        d = ok(tool("change_shot", movie=S["b"], shot=1, action="newer_video"))
        assert "version 2 of 2" in d["summary"], d
        return d["summary"][:110]
    check("a second video of a shot, and switching between the two", versions)

    def finished():
        ok(tool("make", movie=S["b"], what="finished_movie"))
        wait_idle(S["b"])
        d = ok(tool("finished_movie", movie=S["b"]))
        fin = d["finished_movie"]
        assert fin and Path(fin["path"]).is_file() and Path(fin["path"]).stat().st_size > 10_000, d
        assert Path(fin["path"]).resolve().is_relative_to(data.resolve())
        with OPENER.open(fin["link"], timeout=30) as r:
            assert r.read(12)[4:8] == b"ftyp", "the link does not play the movie"
        S["file"] = fin["path"]
        return d["summary"][:110]
    check("make finished_movie, and finished_movie says where it is", finished)

    def again():
        d = ok(tool("finished_movie", movie=S["b"], action="put_together_again"))
        wait_idle(S["b"])
        return d["summary"][:110]
    check("finished_movie put_together_again", again)

    # ------------------------------------------------------------ the gallery
    section("The Characters gallery")

    def gallery():
        d = ok(tool("characters_gallery"))
        names = sorted(c["name"] for c in d["characters"])
        assert names.count("Pip") == 2 and names.count("Gull") == 1, names   # movie A's Pip, movie B's Pip and Gull
        gull = next(c for c in d["characters"] if c["name"] == "Gull")
        S["card"] = gull["card"]
        found = ok(tool("characters_gallery", search="seagull bent"))["characters"]
        assert [c["card"] for c in found] == [S["card"]], found
        one_jpeg(tool("characters_gallery", action="look", card=S["card"]))
        ok(tool("characters_gallery", action="star", card=S["card"]))
        assert next(c for c in ok(tool("characters_gallery"))["characters"] if c["card"] == S["card"])["star"] is True
        ok(tool("characters_gallery", action="unstar", card=S["card"]))
        return f"{len(names)} characters: " + ", ".join(names)
    check("characters_gallery: search, look, star, unstar", gallery)

    def gallery_add():
        why = refused(tool("characters_gallery", action="add_to_movie", card=S["card"], movie=S["a"]))
        d = ok(tool("characters_gallery", action="add_to_movie", card=S["card"], movie=S["a"], replace=True))
        g = next(c for c in movie_now(S["a"])["characters"] if c["name"] == "Gull")
        assert g["description"] == "a scruffy grey seagull with one bent feather" and g.get("picture"), g
        return "same name refused (" + why[:50] + "...), then replaced"
    check("characters_gallery: add to another movie", gallery_add)
    check("switching character pictures with only one is refused",
          lambda: refused(tool("change_character", movie=S["b"], character="Pip", action="older_picture"), "nothing to switch"))

    # ------------------------------------------------------------ deleting
    section("Deleting")
    check("delete_movie without confirm is refused", lambda: refused(tool("delete_movie", movie=S["a"]), "confirm"))

    def delete():
        d = ok(tool("delete_movie", movie=S["a"], confirm=True))
        assert S["a"] not in [x["id"] for x in ok(tool("list_movies"))["movies"]]
        assert any(p.name.startswith(S["a"]) for p in (data / "trash").iterdir()), "not in the trash folder"
        return d["summary"][:110]
    check("delete_movie with confirm moves it to the trash folder", delete)
    check("set_queue_mode paused at the end", lambda: must(ok(tool("set_queue_mode", mode="paused"))["mode"] == "paused"))

    def only_the_app():
        assert comfy.clients and all(c.startswith("storyboard-") for c in comfy.clients), set(comfy.clients)
        return f"{len(comfy.clients)} prompts, all sent by the app copy"
    check("everything reached ComfyUI through the app, never from the MCP server", only_the_app)


if __name__ == "__main__":
    raise SystemExit(main())
