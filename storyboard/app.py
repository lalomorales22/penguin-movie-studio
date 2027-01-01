#!/usr/bin/env python3
"""Penguin's Storyboard.

A simple storyboard app that sits on top of ComfyUI. You make a project out of shots,
each shot gets a picture (Qwen-Image) and then a video (Wan2.2), and every piece of work
goes into one queue. Night mode holds the queue until a set time, then works through it
while keeping the Mac awake.

Runs on the Python that ComfyUI already uses. Standard library only, plus aiohttp
(which ComfyUI installs) for the live progress bar.
"""
import array
import hashlib
import json
import math
import mimetypes
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

if os.name == "nt" and not sys.flags.utf8_mode and __name__ == "__main__":
    # Windows reads and writes text files in an old code page unless Python is told otherwise, and every file of
    # this app is UTF-8. The launcher sets this; started by hand, the app starts itself once more with it set.
    os.environ["PYTHONUTF8"] = "1"
    try:
        raise SystemExit(subprocess.call([sys.executable, *sys.argv]))
    except KeyboardInterrupt:
        raise SystemExit(0)

# What each kind of file is, said outright. Windows otherwise looks this up in its registry, where another program
# may have filed .js under plain text, and a browser refuses to run a script module that is served like that.
for _ext, _type in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"), (".html", "text/html"),
                    (".json", "application/json"), (".svg", "image/svg+xml"), (".png", "image/png"), (".jpg", "image/jpeg"),
                    (".mp4", "video/mp4"), (".m4a", "audio/mp4a-latm"), (".mp3", "audio/mpeg"), (".wav", "audio/x-wav"),
                    (".flac", "audio/x-flac")):
    mimetypes.add_type(_type, _ext)

# (models comes first: on Windows, loading it also puts freshly installed programs on the PATH, and the lines after
# it look for ffmpeg and the other helpers there)
import models  # the Models section (models.py and models.html): kits, downloads, which file each job uses
import music  # the Music section (music.py and the music/ folder)
import voices  # the narrator: a movie's lines spoken on this computer (voices.py)
import captions  # words on the finished movie: captions and titles (captions.py)
import scenes  # carrying a scene on from one shot into the next (scenes.py)
import play  # Take over: steer a finished movie like a game, one filmed move at a time (play.py, play.html)
import worlds  # Worlds: a place from a movie, played live with the keyboard (worlds.py, worlds.html, worlds/)
import songs  # a song or voiceover of your own, made into shots (songs.py, song_worker.py)
import gallery  # the Characters section: every character from every movie, to use again (gallery.py)
import ugc  # UGC: made-up creators talking to their phone about a product, in short upright videos (ugc.py, ugc.html)

PORT = int(os.environ.get("STORYBOARD_PORT", "8777"))
HERE = Path(__file__).resolve().parent
COMFY_DIR = Path(os.environ.get("COMFY_DIR", HERE.parent / "ComfyUI")).resolve()
COMFY_URL = os.environ.get("COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
DATA = Path(os.environ.get("STORYBOARD_DATA", HERE / "data")).resolve()
PROJECTS = DATA / "projects"
TRASH = DATA / "trash"
CLIENT_ID = "storyboard-" + uuid.uuid4().hex[:10]
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or str(Path(FFMPEG).with_name("ffprobe"))
# Extra options for the ComfyUI this app starts, e.g. COMFY_EXTRA_ARGS="--cache-none".
# (Tried --cache-none on this 24 GB Mac: no gain for 5-second clips, and models reload for every job.)
COMFY_EXTRA_ARGS = os.environ.get("COMFY_EXTRA_ARGS", "").split()

# Which model files do the work is chosen on the Models page (models.py: kits and slots); the graphs below
# ask models.slot(...) for the names. The settings here belong to the model families the app knows how to drive:
# Qwen-Image 2.1 Turbo for pictures and Wan2.2 TI2V-5B for video.
QWEN_SIGMAS = "1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0"
# Character pictures. Only the official Qwen-Image 2.1 prompt reader can look at pictures (a GGUF one cannot),
# so a picture that is given a character's reference picture is always made with an official reader.
REF_SIZE = (1024, 1024)  # the size a character picture is made at
MAX_REFS = 3             # at most this many characters are shown to the model for one picture
# The size each reference picture is shown to the model at (as a square's side), by how many there are.
# Every reference is held in memory for the whole picture, so more of them means each one smaller.
# Measured here: one at 768 adds about a minute to a picture and little memory. The one run at 1024
# went 8-10 GB into swap on this 24 GB Mac (it was also the encoder's first load, so not a clean comparison).
REF_RESOLUTION = {1: 768, 2: 640, 3: 512}
REF_BASE, REF_EACH = 290, 20  # rough seconds: a picture drawn from reference pictures, plus each one of them
# The words around a character picture. REF_POSE describes the character's own picture; REF_LEAD opens
# the prompt of a shot that is drawn from character pictures.
# (An earlier wording, "full body from head to feet, standing", gave a rose two legs and shoes: a script's
# "characters" are sometimes things.)
REF_POSE = ("Shown whole from top to bottom, upright, facing the viewer, alone and centered, exactly as described "
            "with nothing added. Plain light gray studio background, soft even lighting, nothing else in the picture.")
REF_LEAD = "A new scene with the same characters as in the reference pictures, in a new pose and a new place."
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".heic")
WAN_MODEL = "wan2.2_ti2v_5B_fp16.safetensors"  # the video model the Fast copy below is baked from
WAN_STEPS = 20
# Fast mode: the Wan2.2-TI2V-5B-Turbo add-on (4 steps, no guidance) instead of 20 guided steps.
WAN_TURBO_LORA = "Wan22_TI2V_5B_Turbo_lora_rank_64_fp16.safetensors"
# The same add-on baked into its own copy of the video model. Preferred when present: applying the
# add-on on the fly makes ComfyUI hold two copies of the 10 GB model, which swaps badly on 24 GB.
WAN_TURBO_MODEL = "wan2.2_ti2v_5B_turbo_fp16.safetensors"
FAST_STEPS = 4
FAST_SAMPLER = "lcm"
FAST_SHIFT = 5
WAN_NEGATIVE = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，"
                "丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，"
                "静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走")
# LTX 2.5 (chosen as the video model on the Models page): the distilled model in two passes, as in ComfyUI's own
# LTX-2.5 image-to-video template. The first pass films at half size in 8 steps, the picture is doubled, and a
# second pass of 3 steps sharpens it. No guidance, so the fast and best-quality settings make no difference to it.
LTX_SIGMAS = "1.0, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0.0"
LTX_SIGMAS_2 = "0.85, 0.7250, 0.4219, 0.0"
LTX_NEGATIVE = "pc game, console game, video game, cartoon, childish, ugly"
# The finished size of an LTX video for each shape. Each side is a multiple of 64, so half of it suits the first pass.
LTX_VIDEO = {"wide": (896, 512), "tall": (512, 896), "square": (704, 704)}
# Rough seconds for an LTX clip, measured on a 32 GB M4 (a 5-second clip at 1024x576 took 19.5 minutes): loading the
# model and its large prompt reader and decoding the frames, plus the two passes for each frame at 1024x576.
LTX_BASE, LTX_PER_FRAME = 430, 6.0
# Wan 2.2 A14B (image to video, chosen as the video model on the Models page): ComfyUI's own template with its 4-step
# add-ons. The early half runs steps 0-2 and the late half steps 2-4, no guidance. It films at 16 frames a second
# (the join brings it to 24). The time is a first guess; it corrects itself after the first clips.
WAN14_FPS, WAN14_STEPS, WAN14_SPLIT, WAN14_SHIFT = 16, 4, 2, 5
WAN14_BASE, WAN14_PER_FRAME = 300, 14.0
FPS = 24
MAX_PART = 5  # the video model makes at most 5 seconds in one go; longer clips are made in parts and joined
SECONDS_CHOICES = (1, 2, 3, 4, 5, 10, 15)

SHAPES = {
    "wide": {"label": "Wide (16:9)", "video": (832, 480), "image": (1344, 768)},
    "tall": {"label": "Tall (9:16)", "video": (480, 832), "image": (768, 1344)},
    "square": {"label": "Square", "video": (640, 640), "image": (1024, 1024)},
}
KINDS = {
    "story": {"label": "Short story", "unit": "Page"},
    "book": {"label": "Book", "unit": "Page"},
    "commercial": {"label": "Commercial", "unit": "Shot"},
    "movie": {"label": "Movie", "unit": "Shot"},
    "music": {"label": "Music video", "unit": "Shot"},
    "other": {"label": "Something else", "unit": "Shot"},
}
START_FROM = ("picture", "previous", "text")
# How the camera moves in a shot's video: (the choice's name, the words the video model is given). The words lead the
# video prompt, where the model follows them best. "" leaves the camera to the motion line, and to the model, which
# left alone pushes slowly in on almost every shot: a still camera has to be asked for.
CAMERAS = {
    "": ("As the motion line says", ""),
    "still": ("Still, on a tripod", "Static locked-off shot: the camera stands on a tripod and the frame stays fixed; "
                                    "only the people and things in it move."),
    "push": ("Slow push in", "The camera slowly dollies forward toward the subject."),
    "pull": ("Pull back", "The camera slowly dollies backward, revealing more of the scene around the subject."),
    "pan_left": ("Pan left", "The camera stays in place and pans slowly to the left across the scene."),
    "pan_right": ("Pan right", "The camera stays in place and pans slowly to the right across the scene."),
    "tilt_up": ("Tilt up", "The camera stays in place and tilts slowly upward."),
    "tilt_down": ("Tilt down", "The camera stays in place and tilts slowly downward."),
    "track": ("Track alongside", "Tracking shot: the camera moves sideways alongside the subject, keeping pace with them."),
    "handheld": ("Handheld", "Handheld camera: the frame sways and jolts a little, as if held by someone standing "
                             "right there in the scene."),
    "crane_up": ("Crane up", "The camera rises slowly on a crane, looking down over the scene."),
    "crane_down": ("Crane down", "The camera descends slowly on a crane toward the scene."),
    "orbit": ("Circle around", "The camera circles slowly around the subject."),
}
REPLY_GAP = 0.35   # seconds of quiet between a shot's line and the answer to it
# Music for a movie: the instrument line-ups the composer can be asked for (music.py knows what each one means).
MUSIC_STYLES = ("film", "orchestra", "strings", "quartet", "piano", "chamber", "brass", "choir", "jazz", "rock", "pop",
                "electronic", "lofi", "latin", "folk", "world", "auto", "song")
# Two extras that make sound itself instead of a score, each with a kit of its own on the Models page: a whole song
# with a sung voice (ACE-Step 1.5) and the sounds of each shot (Stable Audio 3). Both run on this computer.
SONG_MODEL = "ace_step_1.5_turbo_aio.safetensors"
SONG_KEYS = [f"{root} {mode}" for mode in ("major", "minor")
             for root in ("C", "C#", "Db", "D", "D#", "Eb", "E", "F", "F#", "Gb", "G", "G#", "Ab", "A", "A#", "Bb", "B")]
SFX_MODEL, SFX_READER = "stable_audio_3_small_sfx.safetensors", "t5gemma_b_b_ul2.safetensors"
SFX_MAX = 20  # seconds: the longest sound made in one go; a longer shot is quiet after that
SOUND_LEVELS = {"quiet": 0.4, "medium": 0.8, "loud": 1.5}   # against shot sounds brought to -24 LUFS: about 16, 10 and 4.5 dB under the music
NO_SONGS = "The song maker is not on this computer yet. Open Models and download the Songs kit."
NO_SOUNDS = "The sound-effects maker is not on this computer yet. Open Models and download the Sound effects kit."
# The narrator: each shot's narration line read aloud (voices.py), laid over the movie. While a line is spoken the
# music and the sounds of the shots are turned down by this much, and come back up after it.
VOICE_DIPS = {"quiet": -15.0, "medium": -11.0, "loud": -7.0}
KIND_WORDS ={"story": "story film", "book": "picture-book film", "commercial": "commercial", "movie": "film",
              "music": "music video", "other": "film"}
AUDIO_EXT = (".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg")
OWN_MAX = 60  # seconds: the longest recording of your own a shot's line can be (it is cut there)

LOCK = threading.RLock()
S = {
    "settings": {"mode": "now", "night_start": "22:00", "night_end": "07:00", "text_model": ""},
    "jobs": [],
    "calib": {"image": 1.0, "image_ref": 1.0, "video": 1.0, "video_fast": 1.0, "video_ltx": 1.0, "video_wan14": 1.0, "music": 1.0,
              "world": 1.0},
}
P = {}  # project id -> project
PROGRESS = {}  # prompt_id -> (step, steps, first_step_time, last_time)
RUNTIME = {"comfy": "unknown", "comfy_proc": None, "awake_proc": None, "note": "",
           "comfy_queue": None,   # what ComfyUI is busy with, this app's work and other work (comfy_queue())
           "bake": {"state": "", "error": "", "started": 0},
           "ollama": "unknown", "ollama_proc": None, "text_models": []}
# One heavy thing at a time on this Mac: a picture/video job or the script writer, never both.
HEAVY = threading.Lock()
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class JobFailed(Exception):
    pass


class JobCancelled(Exception):
    pass


class ComfyDown(Exception):
    pass


# ---------------------------------------------------------------- storage

def log(*a):
    line = datetime.now().strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(x) for x in a)
    print(line, flush=True)
    try:
        with open(DATA / "app.log", "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


music.log = log
models.hooks["log"] = log
music.percussion.hooks["log"] = log

def new_id(prefix):
    return prefix + uuid.uuid4().hex[:8]


def atomic_write(path, obj):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, ensure_ascii=False))
    for attempt in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            # Windows: a virus scanner or the search index may be holding the old file open for a moment.
            if not models.WINDOWS or attempt == 39:
                raise
            time.sleep(0.05)


def save_state():
    with LOCK:
        atomic_write(DATA / "state.json", S)


def save_project(p):
    with LOCK:
        d = PROJECTS / p["id"]
        (d / "media").mkdir(parents=True, exist_ok=True)
        atomic_write(d / "project.json", p)


def load_all():
    for d in (DATA, PROJECTS, TRASH):
        d.mkdir(parents=True, exist_ok=True)
    sf = DATA / "state.json"
    if sf.exists():
        try:
            saved = json.loads(sf.read_text())
            S["settings"].update(saved.get("settings", {}))
            S["calib"].update(saved.get("calib", {}))
            S["jobs"] = saved.get("jobs", [])
        except (ValueError, OSError) as e:
            log("could not read state.json:", e)
    for j in S["jobs"]:
        if j.get("status") == "running":  # the app was closed mid-job
            j["status"] = "waiting"
            j.pop("prompt_id", None)
    for pf in sorted(PROJECTS.glob("*/project.json")):
        try:
            p = json.loads(pf.read_text())
            if p.pop("writing", None):
                p["script_error"] = "The app was closed while the script was being written. Press Write the script again."
            p.setdefault("seed", random.getrandbits(31))
            p.setdefault("music", {"on": False, "style": "film", "note": ""})
            P[p["id"]] = p
            if any("id" not in c for c in p.setdefault("cast", [])):  # projects from before character pictures
                for c in p["cast"]:
                    c.setdefault("id", new_id("c"))
                save_project(p)
        except (ValueError, OSError, KeyError) as e:
            log("could not read", pf, e)
    save_state()


def media_dir(pid):
    return PROJECTS / pid / "media"


def find_shot(p, sid):
    for i, s in enumerate(p["shots"]):
        if s["id"] == sid:
            return i, s
    return -1, None


def new_shot(p):
    return {"id": new_id("s"), "text": "", "motion": "", "caption": "", "who": [], "seconds": 3, "start_from": "picture",
            "image": None, "video": None, "images": [], "videos": []}


def find_cast(p, cid):
    return next((c for c in (p or {}).get("cast") or [] if c.get("id") == cid), None)


def merge_cast(p, rows, rewritten=False):
    """Replace the project's characters with `rows` ({id?, name, look}), keeping each one's reference
    picture. Rows from the page carry the character's id. A rewritten script has only names: a character
    with the same name keeps a picture you chose yourself, or a made one if the description is unchanged."""
    old = list(p.get("cast") or [])
    by_id = {c.get("id"): c for c in old}
    by_name = {(c.get("name") or "").strip().lower(): c for c in old if (c.get("name") or "").strip()}
    out, used = [], set()
    for r in rows[:20]:
        if not isinstance(r, dict):
            continue
        name, look = clean(r.get("name"), 40), clean(r.get("look"), 400)
        prev = by_name.get(name.lower()) if rewritten else by_id.get(r.get("id"))
        if prev is not None and prev["id"] in used:
            prev = None
        c = {"id": prev["id"] if prev else new_id("c"), "name": name, "look": look}
        if prev:
            used.add(prev["id"])
            if not rewritten or prev.get("ref_own") or (prev.get("look") or "") == look:
                for k in ("ref", "refs", "ref_own", "ref_from"):
                    if prev.get(k):
                        c[k] = prev[k]
            for k in ("voice", "pitch"):   # their own voice goes with them, whatever else changed
                if prev.get(k):
                    c[k] = prev[k]
        out.append(c)
    p["cast"] = out


def new_project(name, kind, shape):
    return {"id": new_id("p"), "name": name, "kind": kind, "shape": shape, "style": "", "idea": "", "cast": [],
            "seed": random.getrandbits(31), "created": time.time(), "shots": [],
            "make_videos": kind not in ("book",), "music": {"on": False, "style": "film", "note": ""}}


# ---------------------------------------------------------------- estimates

def video_frames(seconds):
    return int(seconds) * FPS + 1


def split_seconds(seconds):
    """10 -> [5, 5]. Each part after the first continues from the last frame of the part before."""
    seconds = int(seconds)
    parts = [MAX_PART] * (seconds // MAX_PART)
    if seconds % MAX_PART:
        parts.append(seconds % MAX_PART)
    return parts or [1]


def turbo_kind():
    if (COMFY_DIR / "models" / "diffusion_models" / WAN_TURBO_MODEL).exists():
        return "merged"
    if (COMFY_DIR / "models" / "loras" / WAN_TURBO_LORA).exists():
        return "lora"
    return None


def turbo_available():
    return turbo_kind() is not None


def is_fast(p):
    """Fast video is the default whenever the Turbo add-on is installed."""
    return video_engine() == "wan" and turbo_available() and (p or {}).get("speed", "fast") != "best"


def video_engine():
    """Which family films the videos now: "wan" (Wan 2.2 5B), "ltx" (LTX 2.5) or "wan14" (Wan 2.2 A14B).
    Only "wan" has the fast and best-quality settings; the others have one speed."""
    return models.video_family()


# The video model's short name goes into every clip's and movie's file name, so a file always says what filmed it.
ENGINE_TAGS = {"wan": "Wan2.2-5B", "ltx": "LTX-2.5", "wan14": "Wan2.2-A14B"}
MODEL_TAG = re.compile(r"_(" + "|".join(re.escape(t) for t in ENGINE_TAGS.values()) + r")\.\w+$")


def clip_model(name):
    """The video model named in a clip's file name, or None for a clip made before names carried it."""
    m = MODEL_TAG.search(name or "")
    return m.group(1) if m else None


def job_engine(job):
    """The family of a video job: the current choice while it waits, the one it ran with afterwards."""
    return engine_for(P.get(job["project"])) if job["status"] == "waiting" else job.get("engine") or "wan"


def engine_for(p):
    """The family that films project p's videos. A UGC short (ugc.py) is filmed with LTX 2.5 whatever Models chose:
    only LTX moves the lips to the spoken line."""
    if (p or {}).get("ugc") and models.ltx_file():
        return "ltx"
    return video_engine()


def refs_available():
    """Character pictures need a prompt reader that can look at pictures (the official one)."""
    return bool(models.vision_reader())


NO_REFS = ("Character pictures need the prompt reader that comes with the Pictures kit. "
           "Open Models and download the Pictures kit.")


def need_models(*kinds):
    """Stop here, with a sentence for the person, when the model files a "picture" or a "video"
    needs are not on this computer yet (a new install, before the kits are downloaded)."""
    for kind in kinds:
        why = why_no(kind)
        if why:
            raise ValueError(why)


def why_no(kind):
    """The sentence need_models() stops with, or "". The finished fast video model stands in for the video model."""
    return models.why_not(kind, model=not (kind == "video" and turbo_kind() == "merged"))


def uses_refs(p):
    """Character pictures are on for every project unless they were switched off in it."""
    return (p or {}).get("refs", True) is not False and refs_available()


NAME_FILLER = {"the", "old", "young", "little", "big", "small", "tall", "short", "baby", "mr", "mrs", "ms", "miss", "dr",
               "sir", "captain", "uncle", "aunt", "red", "blue", "green", "orange", "yellow", "black", "white", "grey",
               "gray", "brown", "pink", "purple", "dark", "light", "good", "evil", "great"}


def name_keys(cast):
    """The words that pick each character out in a shot's text: the whole name, and one short form.
    The short form is the name's last word when no other character shares it ("the penguin" for
    Cyborg Penguin), else its first word that is theirs alone ("the whale" for Whale Cyborg).
    Scripts often say "the penguin" rather than the full name."""
    words = {c["id"]: re.findall(r"[a-z0-9]+", (c.get("name") or "").lower()) for c in cast}
    out = {}
    for c in cast:
        ws = words[c["id"]]
        keys = [(c.get("name") or "").strip().lower()] if ws else []
        if len(ws) > 1:
            others = {w for cid, o in words.items() if cid != c["id"] for w in o}
            own = [w for w in ws if w not in others and len(w) >= 3 and w not in NAME_FILLER]
            if own:
                keys.append(ws[-1] if ws[-1] in own else own[0])
        out[c["id"]] = keys
    return out


def shot_cast(p, s):
    """The characters in a shot: the ones listed for it, or named in its text."""
    low = (s.get("text") or "").lower()
    listed = {str(w).strip().lower() for w in s.get("who") or ()}
    cast = p.get("cast") or []
    keys = name_keys(cast)
    return [c for c in cast if keys[c["id"]] and (
        keys[c["id"]][0] in listed or any(re.search(r"\b" + re.escape(k) + r"\b", low) for k in keys[c["id"]]))]


def has_ref(p, c):
    return bool(c.get("ref")) and (media_dir(p["id"]) / c["ref"]).exists()


def can_draw(c):
    """A character picture can be made for anyone with a name and a description."""
    return bool((c.get("name") or "").strip() and (c.get("look") or "").strip())


def shot_refs(p, s):
    """The characters whose reference picture is shown to the picture model for this shot."""
    if not uses_refs(p):
        return []
    return [c for c in shot_cast(p, s) if has_ref(p, c)][:MAX_REFS]


def refs_expected(p, s):
    """How many reference pictures this shot's picture will use, counting character pictures still to be made."""
    if not uses_refs(p):
        return 0
    return min(MAX_REFS, sum(1 for c in shot_cast(p, s) if has_ref(p, c) or can_draw(c)))


def job_refs(job):
    """Reference pictures for a picture job: what it ran with, or what it is expected to use while it waits."""
    if job["kind"] != "image":
        return 0
    if job["status"] == "waiting":
        p = P.get(job["project"])
        _, s = find_shot(p, job["shot"]) if p else (-1, None)
        return refs_expected(p, s) if s else 0
    return int(job.get("nrefs") or 0)


def job_params(job):
    """(seconds, start_from, fast) for a video job: the current settings while it waits,
    the values it actually ran with afterwards."""
    if job["kind"] != "video":
        return 0, "", False
    if job["status"] == "waiting":
        p = P.get(job["project"])
        _, s = find_shot(p, job["shot"]) if p else (-1, None)
        if s:
            return int(s.get("seconds", 3)), s.get("start_from", "picture"), is_fast(p)
    return int(job.get("seconds", 3)), job.get("start_from", "picture"), bool(job.get("fast"))


def calib_key(job):
    if job["kind"] == "play":
        return play.calib_key(job)
    if job["kind"] == "world":
        return worlds.calib_key(job)
    if job["kind"] == "ugc":
        return ugc.calib_key(job)
    if job["kind"] == "image":
        return "image_ref" if job_refs(job) else "image"
    if job["kind"] == "ref":
        return "image"
    if job["kind"] == "movie":
        return None
    if job["kind"] == "music":
        return "music" if job.get("compose", True) and not job.get("song") else None
    if job["kind"] in ("sfx", "voice", "listen"):
        return None
    if job_engine(job) in ("ltx", "wan14"):
        return "video_" + job_engine(job)
    return "video_fast" if job_params(job)[2] else "video"


def estimate(kind, shape_key, seconds=3, fast=False, refs=0, engine=None):
    """Rough seconds a job takes on this Mac, corrected by how past jobs actually went. `engine` is the family that
    films a video (None: whichever video model is chosen now)."""
    if kind == "image":
        if refs:  # each reference picture is extra work in every step, and a bigger encoder is loaded
            return (REF_BASE + REF_EACH * refs) * S["calib"]["image_ref"]
        return 230 * S["calib"]["image"]
    engine = engine or video_engine()
    if kind == "video" and engine == "wan14":
        w, h = SHAPES.get(shape_key, SHAPES["wide"])["video"]
        return sum(WAN14_BASE + WAN14_PER_FRAME * (part * WAN14_FPS + 1) * (w * h) / (832 * 480)
                   for part in split_seconds(seconds)) * S["calib"]["video_wan14"]
    if kind == "video" and engine == "ltx":
        w, h = LTX_VIDEO.get(shape_key, LTX_VIDEO["wide"])
        return sum(LTX_BASE + LTX_PER_FRAME * video_frames(part) * (w * h) / (1024 * 576)
                   for part in split_seconds(seconds)) * S["calib"]["video_ltx"]
    w, h = SHAPES.get(shape_key, SHAPES["wide"])["video"]
    size = (w * h) / (832 * 480)
    total = 0.0
    for part in split_seconds(seconds):
        frames = video_frames(part)
        latent = (frames - 1) // 4 + 1
        if fast:  # 4 steps and no guidance pass: about a tenth of the sampling work
            total += (150 + FAST_STEPS * latent * 1.6 * size + frames) * S["calib"]["video_fast"]
        else:
            total += (150 + WAN_STEPS * latent * 3.2 * size + frames) * S["calib"]["video"]
    return total


def estimate_job(job):
    if job["kind"] == "play":
        return play.estimate_job(job)
    if job["kind"] == "world":
        return worlds.estimate_job(job)
    if job["kind"] == "ugc":
        return ugc.estimate_job(job)
    if job["kind"] == "movie":
        return 30
    if job["kind"] == "listen":  # measured on an M4: 32 seconds of song in 27 s; then the script, about 4 s a shot
        p = P.get(job["project"]) or {}
        return 120 + 2.5 * float((p.get("song") or {}).get("seconds") or 180)
    if job["kind"] == "music":  # composing is Claude's time and grows with the movie; recording the audio is seconds
        if not job.get("compose", True):
            return 25
        p = P.get(job["project"]) or {}
        movie = sum(int(x.get("seconds", 3)) for x in p.get("shots", []) if (x.get("text") or "").strip())
        if (p.get("music") or {}).get("style") == "song":  # measured on an M4: a 15 s song in 54 s, a 60 s song in 2 minutes
            return 50 + 1.2 * movie
        return (90 + 1.6 * movie) * S["calib"]["music"]
    if job["kind"] == "sfx":  # two or three seconds a sound; the first of a movie also has the descriptions written
        return 10
    if job["kind"] == "voice":  # a line is spoken in a fraction of a second; one of your own voices takes longer
        return 20 if uses_maker(job) else 3
    if job["kind"] == "ref":
        return estimate("image", "square")
    p = P.get(job["project"])
    seconds, _, fast = job_params(job)
    return estimate(job["kind"], (p or {}).get("shape", "wide"), seconds, fast, job_refs(job),
                    engine=job_engine(job) if job["kind"] == "video" else None)


def calibrate(job, actual):
    key = calib_key(job)
    if key is None:
        return
    raw = estimate_job(job) / S["calib"][key]
    if raw > 0 and actual > 20:
        ratio = max(0.3, min(3.0, actual / raw))
        S["calib"][key] = round(0.6 * S["calib"][key] + 0.4 * ratio, 3)


# ---------------------------------------------------------------- night mode

def hm_to_min(s):
    m = re.match(r"^(\d{1,2}):(\d{2})$", str(s))
    if not m:
        return 0
    return (int(m.group(1)) % 24) * 60 + int(m.group(2)) % 60


def in_night_window(dt, start, end):
    s, e, t = hm_to_min(start), hm_to_min(end), dt.hour * 60 + dt.minute
    if s == e:
        return True
    if s < e:
        return s <= t < e
    return t >= s or t < e


def next_window_start(dt, start):
    s = hm_to_min(start)
    cand = dt.replace(hour=s // 60, minute=s % 60, second=0, microsecond=0)
    if cand <= dt:
        cand += timedelta(days=1)
    return cand


def allowed_to_run():
    st = S["settings"]
    if st["mode"] == "paused":
        return False
    if st["mode"] == "now":
        return True
    return in_night_window(datetime.now(), st["night_start"], st["night_end"])


# ---------------------------------------------------------------- ComfyUI

def comfy_get(path, timeout=6):
    with OPENER.open(COMFY_URL + path, timeout=timeout) as r:
        return json.loads(r.read().decode() or "null")


def comfy_post(path, obj, timeout=60):
    req = urllib.request.Request(COMFY_URL + path, data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with OPENER.open(req, timeout=timeout) as r:
            body = r.read().decode()
            return json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as e:
        raise JobFailed(explain_comfy_error(e.read().decode(errors="replace")))


def explain_comfy_error(body):
    try:
        d = json.loads(body)
    except ValueError:
        return body[:300]
    parts = []
    for nid, ne in (d.get("node_errors") or {}).items():
        for er in ne.get("errors", []):
            det = str(er.get("details", ""))
            if "not in" in str(er.get("message", "")) and "name" in det:
                parts.append("A model file is missing from ComfyUI: " + det[:160])
            else:
                parts.append(f"{ne.get('class_type', nid)}: {er.get('message', '')} {det}"[:200])
    if not parts and d.get("error"):
        parts.append(str(d["error"].get("message", d["error"]))[:300])
    return "; ".join(parts) or body[:300]


def comfy_up(timeout=3):
    try:
        comfy_get("/system_stats", timeout=timeout)
        return True
    except Exception:
        return False


def comfy_queue():
    """How many prompts are running and waiting in ComfyUI, how many of them are not this app's own (a film kit or
    ComfyUI's own page can talk to it directly), and how long ago the last such work ended: a film kit between two
    clips has nothing in the queue. The MCP server (mcp_server.py) starts no work while others have some there.
    None when the queue cannot be read."""
    try:
        q = comfy_get("/queue", timeout=4)
        running, waiting = list(q.get("queue_running") or []), list(q.get("queue_pending") or [])
    except Exception:
        return None

    def sender(item):  # (number, prompt id, prompt, extra data, outputs): the extra data names who sent it
        try:
            return str((item[3] or {}).get("client_id") or "")
        except (IndexError, KeyError, TypeError, AttributeError):
            return ""
    ended = None
    try:   # the latest work of others that ComfyUI has finished; an earlier run of this app is not "others"
        for h in (comfy_get("/history?max_items=8", timeout=4) or {}).values():
            if not sender(h.get("prompt")).startswith("storyboard-"):
                for m in (h.get("status") or {}).get("messages") or []:
                    if isinstance(m, (list, tuple)) and len(m) > 1 and isinstance(m[1], dict) and m[1].get("timestamp"):
                        ended = max(ended or 0, m[1]["timestamp"] / 1000)
    except Exception:
        pass
    return {"running": len(running), "waiting": len(waiting),
            "others": sum(1 for x in running + waiting if sender(x) != CLIENT_ID),
            "others_ended": round(max(0, time.time() - ended)) if ended else None}   # seconds ago


COMFY_START_LOCK = threading.Lock()


def install_nodes():
    """Copy the app's own small ComfyUI nodes (the comfy_nodes folder) into ComfyUI, if missing or out of date."""
    dest = COMFY_DIR / "custom_nodes"
    for f in (HERE / "comfy_nodes").glob("*.py"):
        try:
            if dest.is_dir() and (not (dest / f.name).exists() or (dest / f.name).read_bytes() != f.read_bytes()):
                shutil.copyfile(f, dest / f.name)
        except OSError as e:
            log("could not install", f.name, "into ComfyUI:", e)


def ensure_comfy():
    """Make sure ComfyUI is running; start it ourselves if it is not."""
    if comfy_up():
        RUNTIME["comfy"] = "up"
        return
    with COMFY_START_LOCK:
        if comfy_up():
            RUNTIME["comfy"] = "up"
            return
        py = models.engine_python()
        if not py.exists():
            RUNTIME["comfy"] = "down"
            raise ComfyDown(f"ComfyUI was not found at {COMFY_DIR}")
        models.stop_process(RUNTIME.get("comfy_proc"), 20)
        port = str(urlparse(COMFY_URL).port or 8188)
        install_nodes()
        RUNTIME["comfy"] = "starting"
        log("starting ComfyUI")
        logf = open(DATA / "comfyui.log", "ab")
        env = dict(os.environ, PYTORCH_ENABLE_MPS_FALLBACK="1")
        proc = subprocess.Popen([str(py), "main.py", "--port", port] + COMFY_EXTRA_ARGS, cwd=str(COMFY_DIR),
                                stdout=logf, stderr=subprocess.STDOUT, env=env)
        RUNTIME["comfy_proc"] = proc
        for _ in range(180):
            if comfy_up(timeout=2):
                RUNTIME["comfy"] = "up"
                log("ComfyUI is up")
                return
            if proc.poll() is not None:
                break
            time.sleep(1)
        RUNTIME["comfy"] = "down"
        raise ComfyDown("ComfyUI did not start. See storyboard/data/comfyui.log")


def qwen_graph(text, w, h, seed, prefix, refs=()):
    """A picture from words. `refs` are picture files in ComfyUI's input folder (character reference
    pictures); the prompt calls them <image1>, <image2>, ... in the same order."""
    # Which files do the work is chosen on the Models page. A GGUF prompt reader goes through the app's own
    # loader node (comfy_nodes/); the official one is loaded the ordinary way.
    reader = models.slot("picture_reader")
    g = {
        "2": {"class_type": "UNETLoader", "inputs": {"unet_name": models.slot("picture_model"), "weight_dtype": "default"}},
        "3": ({"class_type": "CLIPLoaderGGUFQwenImage21", "inputs": {"clip_name": reader}}
              if models.slot_kind("picture_reader") == "gguf" else
              {"class_type": "CLIPLoader", "inputs": {"clip_name": reader, "type": "qwen_image", "device": "default"}}),
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": models.slot("picture_vae")}},
        "6": {"class_type": "QwenImage21Cache", "inputs": {"device": "auto", "dtype": "default", "model": ["2", 0]}},
        "7": {"class_type": "TextEncodeQwenImage21",
              "inputs": {"prompt": text, "negative_prompt": "", "resolution": 1024, "clip": ["3", 0]}},
        "8": {"class_type": "EmptyLatentImage", "inputs": {"width": w, "height": h, "batch_size": 1}},
        "9": {"class_type": "RandomNoise", "inputs": {"noise_seed": seed}},
        "10": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "euler"}},
        "11": {"class_type": "ManualSigmas", "inputs": {"sigmas": QWEN_SIGMAS}},
        "12": {"class_type": "CFGGuider",
               "inputs": {"cfg": 1, "model": ["6", 0], "positive": ["7", 0], "negative": ["7", 1]}},
        "13": {"class_type": "SamplerCustomAdvanced",
               "inputs": {"noise": ["9", 0], "guider": ["12", 0], "sampler": ["10", 0], "sigmas": ["11", 0],
                          "latent_image": ["8", 0]}},
        "14": {"class_type": "VAEDecode", "inputs": {"samples": ["13", 0], "vae": ["4", 0]}},
        "15": {"class_type": "SaveImage", "inputs": {"filename_prefix": prefix, "images": ["14", 0]}},
    }
    if refs:
        g["3"] = {"class_type": "CLIPLoader",  # only an official reader can look at pictures
                  "inputs": {"clip_name": models.vision_reader(), "type": "qwen_image", "device": "default"}}
        enc = g["7"]["inputs"]
        enc["vae"], enc["resolution"] = ["4", 0], REF_RESOLUTION.get(len(refs), 512)
        for n, name in enumerate(refs, 1):
            g[str(20 + n)] = {"class_type": "LoadImage", "inputs": {"image": name}}
            enc[f"images.image_{n}"] = [str(20 + n), 0]
    return g


def wan_graph(text, w, h, frames, seed, prefix, start_image=None, fast=False):
    g = {
        "37": {"class_type": "UNETLoader", "inputs": {"unet_name": models.slot("video_model"), "weight_dtype": "default"}},
        "38": {"class_type": "CLIPLoader", "inputs": {"clip_name": models.slot("video_reader"), "type": "wan", "device": "default"}},
        "39": {"class_type": "VAELoader", "inputs": {"vae_name": models.slot("video_vae")}},
        "48": {"class_type": "ModelSamplingSD3", "inputs": {"shift": 8, "model": ["37", 0]}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"text": text, "clip": ["38", 0]}},
        "7": {"class_type": "CLIPTextEncode", "inputs": {"text": WAN_NEGATIVE, "clip": ["38", 0]}},
        "55": {"class_type": "Wan22ImageToVideoLatent",
               "inputs": {"width": w, "height": h, "length": frames, "batch_size": 1, "vae": ["39", 0]}},
        "3": {"class_type": "KSampler",
              "inputs": {"seed": seed, "steps": WAN_STEPS, "cfg": 5, "sampler_name": "uni_pc", "scheduler": "simple",
                         "denoise": 1, "model": ["48", 0], "positive": ["6", 0], "negative": ["7", 0],
                         "latent_image": ["55", 0]}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["3", 0], "vae": ["39", 0]}},
        "57": {"class_type": "CreateVideo",
               "inputs": {"fps": FPS, "bit_depth": "auto", "color_space": "sRGB", "chroma_subsampling": "auto",
                          "codec": "none", "images": ["8", 0]}},
        "58": {"class_type": "SaveVideo",
               "inputs": {"filename_prefix": prefix, "format": "auto", "format.codec": "auto", "codec": "auto",
                          "video": ["57", 0]}},
    }
    if start_image:
        g["56"] = {"class_type": "LoadImage", "inputs": {"image": start_image}}
        g["55"]["inputs"]["start_image"] = ["56", 0]
    if fast:
        if turbo_kind() == "merged":
            g["37"]["inputs"]["unet_name"] = WAN_TURBO_MODEL
        else:
            g["40"] = {"class_type": "LoraLoaderModelOnly",
                       "inputs": {"lora_name": WAN_TURBO_LORA, "strength_model": 1.0, "model": ["37", 0]}}
            g["48"]["inputs"]["model"] = ["40", 0]
        g["48"]["inputs"]["shift"] = FAST_SHIFT
        g["3"]["inputs"].update(steps=FAST_STEPS, cfg=1, sampler_name=FAST_SAMPLER)
    return g


def wan14_graph(text, w, h, frames, seed, prefix, start_image=None):
    """A video from Wan 2.2 A14B: the early half for the first steps, the late half for the rest, each with its
    4-step add-on, as in ComfyUI's own Wan 2.2 14B image-to-video template."""
    high = models.slot("video_model")
    low = models.wan14_low(high)
    unet = (lambda name: {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": name}} if name.lower().endswith(".gguf")
            else {"class_type": "UNETLoader", "inputs": {"unet_name": name, "weight_dtype": "default"}})
    n = lambda kind, **inputs: {"class_type": kind, "inputs": inputs}
    common = dict(add_noise="enable", noise_seed=seed, steps=WAN14_STEPS, cfg=1, sampler_name="euler", scheduler="simple",
                  positive=["7", 0], negative=["7", 1], return_with_leftover_noise="enable")
    g = {
        "1": unet(high), "2": unet(low),
        "3": n("LoraLoaderModelOnly", model=["1", 0], lora_name=models.WAN14_LORAS[0], strength_model=1.0),
        "4": n("LoraLoaderModelOnly", model=["2", 0], lora_name=models.WAN14_LORAS[1], strength_model=1.0),
        "5": n("ModelSamplingSD3", model=["3", 0], shift=WAN14_SHIFT),
        "6": n("ModelSamplingSD3", model=["4", 0], shift=WAN14_SHIFT),
        "8": n("CLIPLoader", clip_name=models.slot("video_reader"), type="wan", device="default"),
        "9": n("CLIPTextEncode", text=text, clip=["8", 0]),
        "10": n("CLIPTextEncode", text=WAN_NEGATIVE, clip=["8", 0]),
        "11": n("VAELoader", vae_name=models.WAN14_VAE),
        "7": n("WanImageToVideo", positive=["9", 0], negative=["10", 0], vae=["11", 0], width=w, height=h,
               length=frames, batch_size=1),
        "12": n("KSamplerAdvanced", model=["5", 0], latent_image=["7", 2], start_at_step=0, end_at_step=WAN14_SPLIT,
                **common),
        "13": n("KSamplerAdvanced", model=["6", 0], latent_image=["12", 0], start_at_step=WAN14_SPLIT,
                end_at_step=10000, **dict(common, add_noise="disable", noise_seed=0, return_with_leftover_noise="disable")),
        "14": n("VAEDecode", samples=["13", 0], vae=["11", 0]),
        "57": n("CreateVideo", fps=WAN14_FPS, bit_depth="auto", color_space="sRGB", chroma_subsampling="auto", codec="none",
                images=["14", 0]),
        "58": {"class_type": "SaveVideo",
               "inputs": {"filename_prefix": prefix, "format": "auto", "format.codec": "auto", "codec": "auto",
                          "video": ["57", 0]}},
    }
    if start_image:
        g["15"] = n("LoadImage", image=start_image)
        g["7"]["inputs"]["start_image"] = ["15", 0]
    return g


def ltx_graph(text, w, h, frames, seed, prefix, start_image=None, voice=None):
    """A video from LTX 2.5: w x h is the finished size, the first pass runs at half of it. The model makes sound
    along with the picture; the sound is left out, since a movie's sound here comes from its own tracks.
    voice: lip sync. A sound file in ComfyUI's input folder (the shot's spoken line, where the movie will play it)
    is put in as the clip's sound and kept as it is, so the model only makes the picture, and the speaker's mouth
    is made to fit the words. This is the recipe of ComfyUI's own LTX-2.3 image-and-audio-to-video template."""
    model = models.ltx_file() or models.slot("video_model")
    n = lambda kind, **inputs: {"class_type": kind, "inputs": inputs}
    g = {
        "1": (n("UnetLoaderGGUF", unet_name=model) if model.lower().endswith(".gguf") else
              n("UNETLoader", unet_name=model, weight_dtype="default")),
        "2": n("CLIPLoader", clip_name=models.LTX_READER, type="ltxv", device="default"),
        "3": n("VAELoader", vae_name=models.LTX_VAE),
        "4": n("VAELoader", vae_name=models.LTX_AUDIO_VAE),
        "5": n("CLIPTextEncode", text=text, clip=["2", 0]),
        "6": n("CLIPTextEncode", text=LTX_NEGATIVE, clip=["2", 0]),
        "7": n("LTXVConditioning", positive=["5", 0], negative=["6", 0], frame_rate=FPS),
        "8": n("EmptyLTXVLatentVideo", width=w // 2, height=h // 2, length=frames, batch_size=1),
        "9": n("LTXVEmptyLatentAudio", audio_vae=["4", 0], frames_number=frames, frame_rate=FPS, batch_size=1),
        "10": n("LTXVConcatAVLatent", video_latent=["8", 0], audio_latent=["9", 0]),
        "11": n("LTXVDualCFGGuider", model=["1", 0], positive=["7", 0], negative=["7", 1], video_cfg=1, audio_cfg=1),
        "12": n("KSamplerSelect", sampler_name="euler_ancestral"),
        "13": n("RandomNoise", noise_seed=seed),
        "14": n("ManualSigmas", sigmas=LTX_SIGMAS),
        "15": n("SamplerCustomAdvanced", noise=["13", 0], guider=["11", 0], sampler=["12", 0], sigmas=["14", 0],
                latent_image=["10", 0]),
        "16": n("LTXVSeparateAVLatent", av_latent=["15", 0]),
        "17": n("LatentUpscaleModelLoader", model_name=models.LTX_UPSCALER),
        "18": n("LTXVLatentUpsampler", samples=["16", 0], upscale_model=["17", 0], vae=["3", 0]),
        "19": n("LTXVConcatAVLatent", video_latent=["18", 0], audio_latent=["16", 1]),
        "20": n("RandomNoise", noise_seed=seed + 1),
        "21": n("ManualSigmas", sigmas=LTX_SIGMAS_2),
        "22": n("SamplerCustomAdvanced", noise=["20", 0], guider=["11", 0], sampler=["12", 0], sigmas=["21", 0],
                latent_image=["19", 0]),
        "23": n("LTXVSeparateAVLatent", av_latent=["22", 0]),
        "24": n("VAEDecodeTiled", samples=["23", 0], vae=["3", 0], tile_size=512, overlap=64, temporal_size=64,
                temporal_overlap=16),
        "57": n("CreateVideo", fps=FPS, bit_depth="auto", color_space="sRGB", chroma_subsampling="auto", codec="none",
                images=["24", 0]),
        "58": {"class_type": "SaveVideo",
               "inputs": {"filename_prefix": prefix, "format": "auto", "format.codec": "auto", "codec": "auto",
                          "video": ["57", 0]}},
    }
    if start_image:  # the picture is the first frame of both passes
        g["30"] = n("LoadImage", image=start_image)
        g["31"] = n("ImageScale", image=["30", 0], upscale_method="lanczos", width=w, height=h, crop="center")
        g["32"] = n("LTXVPreprocess", image=["31", 0], img_compression=18)
        g["33"] = n("LTXVImgToVideoInplace", vae=["3", 0], image=["32", 0], latent=["8", 0], strength=0.7, bypass=False)
        g["34"] = n("LTXVImgToVideoInplace", vae=["3", 0], image=["32", 0], latent=["18", 0], strength=1.0, bypass=False)
        g["10"]["inputs"]["video_latent"] = ["33", 0]
        g["19"]["inputs"]["video_latent"] = ["34", 0]
    if voice:  # the sound latents are marked as finished (a mask of 0); the second pass is handed them, mask and all
        g["40"] = n("LoadAudio", audio=voice)
        g["41"] = n("TrimAudioDuration", audio=["40", 0], start_index=0.0, duration=frames / FPS)
        g["42"] = n("LTXVAudioVAEEncode", audio=["41", 0], audio_vae=["4", 0])
        g["43"] = n("SolidMask", value=0.0, width=1024, height=1024)
        g["9"] = n("SetLatentNoiseMask", samples=["42", 0], mask=["43", 0])
    return g


def audio_out(latent, vae, prefix):
    """The last two steps of an audio graph: decode with the app's own node (comfy_nodes/storyboard_audio.py, which
    works around a Mac problem with the sound-effects model and leaves room for loud peaks) and save the file."""
    return {"7": {"class_type": "StoryboardDecodeAudio", "inputs": {"samples": latent, "vae": vae}},
            "8": {"class_type": "SaveAudio", "inputs": {"audio": ["7", 0], "filename_prefix": prefix}}}


def need_audio_node():
    """The audio graphs end in the app's own node. ComfyUI only has it when the app started ComfyUI itself (the node is
    copied in just before); say so plainly instead of failing with "unknown node"."""
    try:
        if "StoryboardDecodeAudio" in comfy_get("/object_info/StoryboardDecodeAudio"):
            return
    except Exception:
        pass
    install_nodes()
    raise JobFailed("ComfyUI was already running when the app started, so the app's sound helper is not loaded in it. "
                    "Close ComfyUI and this app, then start the app again: it starts ComfyUI itself.")


def song_graph(tags, lyrics, seconds, seed, prefix, bpm=96, key="D minor"):
    """A whole song with a sung voice (ACE-Step 1.5, the turbo model): `tags` say what it sounds like,
    `lyrics` are the words. The graph is the one in ComfyUI's own template for this model."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": SONG_MODEL}},
        "2": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3}},
        "3": {"class_type": "TextEncodeAceStepAudio1.5",
              "inputs": {"clip": ["1", 1], "tags": tags, "lyrics": lyrics, "seed": seed, "bpm": bpm, "duration": seconds,
                         "timesignature": "4", "language": "en", "keyscale": key, "generate_audio_codes": True,
                         "cfg_scale": 2.0, "temperature": 0.85, "top_p": 0.9, "top_k": 0, "min_p": 0.0}},
        "4": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["3", 0]}},
        "5": {"class_type": "EmptyAceStep1.5LatentAudio", "inputs": {"seconds": seconds, "batch_size": 1}},
        "6": {"class_type": "KSampler",
              "inputs": {"model": ["2", 0], "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0], "seed": seed,
                         "steps": 8, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "denoise": 1.0}},
        **audio_out(["6", 0], ["1", 2], prefix),
    }


def sfx_graph(text, seconds, seed, prefix):
    """The sounds of a shot from a description of them (Stable Audio 3, the small sound-effects model)."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": SFX_MODEL}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": SFX_READER, "type": "stable_audio", "device": "default"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": text}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["2", 0], "text": ""}},
        "5": {"class_type": "EmptyLatentAudio", "inputs": {"seconds": seconds, "batch_size": 1}},
        "6": {"class_type": "KSampler",
              "inputs": {"model": ["1", 0], "positive": ["3", 0], "negative": ["4", 0], "latent_image": ["5", 0], "seed": seed,
                         "steps": 8, "cfg": 1.0, "sampler_name": "lcm", "scheduler": "simple", "denoise": 1.0}},
        **audio_out(["6", 0], ["1", 2], prefix),
    }


def bake_fast_model():
    """Make the Fast video model: bake the Turbo add-on into its own copy of the video model (a 10 GB file).
    Applying the add-on on the fly instead makes ComfyUI hold two copies of the model, which swaps badly on a
    24 GB Mac. Runs in its own thread, one heavy thing at a time like everything else."""
    st = RUNTIME["bake"]
    out = COMFY_DIR / "models" / "diffusion_models" / WAN_TURBO_MODEL
    with HEAVY:
        st.update(state="running", error="", started=time.time())
        made = None
        try:
            if out.exists():
                st.update(state="done")
                return
            base, lora = COMFY_DIR / "models" / "diffusion_models" / WAN_MODEL, COMFY_DIR / "models" / "loras" / WAN_TURBO_LORA
            if not base.exists() or not lora.exists():
                raise ValueError("The video model and the Fast video add-on have to be downloaded first.")
            if shutil.disk_usage(out.parent).free < base.stat().st_size + 3 * 1024 ** 3:
                raise ValueError("There is not enough free disk space: this step writes a 10 GB file.")
            ensure_comfy()
            tag = "bake_" + uuid.uuid4().hex[:8]
            graph = {
                "1": {"class_type": "UNETLoader", "inputs": {"unet_name": WAN_MODEL, "weight_dtype": "default"}},
                "2": {"class_type": "LoraLoaderModelOnly",
                      "inputs": {"lora_name": WAN_TURBO_LORA, "strength_model": 1.0, "model": ["1", 0]}},
                "3": {"class_type": "ModelSave", "inputs": {"model": ["2", 0], "filename_prefix": f"storyboard/{tag}"}},
            }
            res = comfy_post("/prompt", {"prompt": graph, "client_id": CLIENT_ID})
            prompt_id = res.get("prompt_id")
            if not prompt_id:
                raise ValueError(explain_comfy_error(json.dumps(res)))
            deadline = time.time() + 3600
            while True:
                time.sleep(3)
                if time.time() > deadline:
                    raise ValueError("It took too long and was stopped.")
                entry = (comfy_get(f"/history/{prompt_id}") or {}).get(prompt_id)
                if not entry:
                    continue
                status = entry.get("status", {})
                if status.get("status_str") == "success":
                    break
                msg = "ComfyUI reported an error."
                for m in status.get("messages", []):
                    if m[0] == "execution_error":
                        msg = f"{m[1].get('node_type', '')}: {str(m[1].get('exception_message', '')).strip()[:300]}"
                raise ValueError(msg)
            files = sorted((COMFY_DIR / "output" / "storyboard").glob(tag + "*.safetensors"))
            if not files:
                raise ValueError("ComfyUI finished but the new model file was not found.")
            made = files[-1]
            shutil.move(str(made), str(out.with_name(out.name + ".part")))
            os.replace(out.with_name(out.name + ".part"), out)
            try:  # the model it just built is still in memory; hand that back
                comfy_post("/free", {"unload_models": True, "free_memory": True}, timeout=20)
            except Exception:
                pass
            st.update(state="done")
            log("the Fast video model is ready:", out.name)
        except Exception as e:
            st.update(state="failed", error=str(e) or "It did not work.")
            log("making the Fast video model failed:", e)
            if made is not None:
                Path(made).unlink(missing_ok=True)


def start_bake():
    """Queue the Fast video finishing step (see bake_fast_model). Returns at once."""
    st = RUNTIME["bake"]
    if st["state"] in ("waiting", "running"):
        return {"ok": True, "state": st["state"]}
    st.update(state="waiting", error="")
    threading.Thread(target=bake_fast_model, daemon=True).start()
    return {"ok": True, "state": "waiting"}


def progress_listener():
    """Follow ComfyUI's step-by-step progress over its websocket (for the progress bar only)."""
    try:
        import asyncio
        import aiohttp
    except ImportError:
        log("aiohttp not available; progress bar will be time-based")
        return
    ws_url = COMFY_URL.replace("http", "ws", 1) + "/ws?clientId=" + CLIENT_ID

    async def main():
        while True:
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(ws_url, heartbeat=30) as ws:
                        async for msg in ws:
                            if msg.type != aiohttp.WSMsgType.TEXT:
                                continue
                            d = json.loads(msg.data)
                            if d.get("type") == "progress":
                                dd = d.get("data", {})
                                pid, val, mx = dd.get("prompt_id"), dd.get("value", 0), dd.get("max", 0)
                                old = PROGRESS.get(pid)
                                first = old[2] if old and old[0] <= val else time.time()
                                first_val = old[4] if old and old[0] <= val else val
                                PROGRESS[pid] = (val, mx, first, time.time(), first_val)
            except Exception:
                pass
            await asyncio.sleep(3)

    asyncio.run(main())


# ---------------------------------------------------------------- the script writer (Ollama)

def ollama_call(path, obj=None, timeout=10):
    req = urllib.request.Request(OLLAMA_URL + path, data=None if obj is None else json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            body = json.loads(body).get("error", body)
        except ValueError:
            pass
        raise ValueError(str(body)[:300])


def ollama_up():
    try:
        ollama_call("/api/version", timeout=2)
        return True
    except Exception:
        return False


def ollama_bin():
    for cand in (shutil.which("ollama"), *models.ollama_places()):
        if cand and Path(cand).exists():
            return str(cand)
    return None


OLLAMA_START_LOCK = threading.Lock()


def ensure_ollama():
    """Make sure Ollama (the program that runs the writing models) is up; start it if it is installed."""
    if ollama_up():
        RUNTIME["ollama"] = "up"
        return True
    with OLLAMA_START_LOCK:
        if ollama_up():
            RUNTIME["ollama"] = "up"
            return True
        binary = ollama_bin()
        if not binary:
            RUNTIME["ollama"] = "missing"
            return False
        RUNTIME["ollama"] = "starting"
        log("starting Ollama")
        logf = open(DATA / "ollama.log", "ab")
        RUNTIME["ollama_proc"] = subprocess.Popen([binary, "serve"], stdout=logf, stderr=subprocess.STDOUT)
        for _ in range(60):
            if ollama_up():
                RUNTIME["ollama"] = "up"
                return True
            time.sleep(0.5)
        RUNTIME["ollama"] = "down"
        return False


def refresh_text_models():
    """The models Ollama has that can write text. Online ones are marked: using one sends the idea to ollama.com."""
    seen, out = set(), []
    for m in ollama_call("/api/tags", timeout=8).get("models", []):
        name = m.get("name", "")
        if not name or name in seen or name.startswith("llamacpp:") or "completion" not in (m.get("capabilities") or []):
            continue
        seen.add(name)
        out.append({"name": name, "gb": round(m.get("size", 0) / 1e9, 1), "online": bool(m.get("remote_host"))})
    # best first: on this Mac, not online, big enough to write well, small enough to load quickly
    out.sort(key=lambda m: (m["online"], abs(m["gb"] - 7.0)))
    RUNTIME["text_models"] = out
    return out


def default_text_model():
    names = [m["name"] for m in RUNTIME["text_models"]]
    chosen = S["settings"].get("text_model")
    if chosen in names:
        return chosen
    return names[0] if names else ""


def ollama_watch():
    ensure_ollama()
    while True:
        try:
            if ollama_up():
                RUNTIME["ollama"] = "up"
                refresh_text_models()
            elif RUNTIME["ollama"] not in ("missing", "starting"):
                RUNTIME["ollama"] = "down"
        except Exception:
            pass
        # look often while there is nothing to write with, so a model downloaded on the Models page shows up at once
        time.sleep(30 if RUNTIME.get("text_models") else 5)


def script_schema(n):
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "title": text, "look": text,
            "characters": {"type": "array", "items": {
                "type": "object", "properties": {"name": text, "appearance": text}, "required": ["name", "appearance"]}},
            "shots": {"type": "array", "minItems": n, "maxItems": n, "items": {
                "type": "object", "properties": {"who": {"type": "array", "items": text}, "picture": text,
                                                 "motion": text, "narration": text},
                "required": ["who", "picture", "motion", "narration"]}},
        },
        "required": ["title", "look", "characters", "shots"],
    }


KIND_NOTES = {
    "story": "It is a short story: the narration lines, read in order, tell the whole story.",
    "book": "It is a picture book: the narration lines are the words printed on each page.",
    "commercial": "It is a commercial: hook the viewer in the first shot and end on the product or message.",
    "movie": "It is a short film: show, don't tell, and give it a satisfying ending.",
    "music": "It is a music video: each narration line is a lyric, and the pictures should have rhythm and energy.",
    "other": "",
}


def script_messages(idea, kind, n, shot_seconds):
    total = n * shot_seconds
    system = ("You are a film director and storyboard artist. You turn an idea into a shot list for AI picture "
              "and video generators. You answer with JSON only.")
    user = f"""Write the storyboard for a {KINDS[kind]['label'].lower()}.

The idea: {idea}

It is {total} seconds long: exactly {n} shots of {shot_seconds} seconds each. Tell one complete story across the shots, with a clear beginning, middle and end. {KIND_NOTES.get(kind, '')}

Return JSON with:
- "title": a short title.
- "look": one sentence giving the visual style of the whole film (the medium or art style, the lighting, the colour palette). It is added to every shot, so keep it general.
- "characters": every character or important object that appears in more than one shot. For each one give "name" (one or two words) and "appearance": one sentence of plain visual facts only (what it is, age or size, build, colours, clothing, one distinctive feature). No personality, no backstory, and nothing about where they are or what they are doing (that belongs in the shots). Write it so that it reads correctly after "<name> is", for example "a small boxy silver robot with green glowing arms and round black eyes". That exact sentence is pasted into every shot the character is in, which is how they keep looking the same.
- "shots": exactly {n} items, in order. For each one:
  - "who": the names of the characters visible in this shot, exactly as written in "characters". An empty list if there are none.
  - "picture": what the camera sees in the first frame, written for a picture generator: who is there, what they are doing, where they are, where each of them is looking (at each other, at someone or something in the scene), the framing (wide shot, close-up and so on) and the time of day. 20 to 40 words. Always call characters by their names, never "the robot", "the girl" or "they". Do not describe what the characters look like again, and do not mention the art style.
  - "motion": one sentence saying what moves during these {shot_seconds} seconds and how the camera moves. One simple action.
  - "narration": the line a narrator would say over this shot, 18 words at most.

Rules: no text, captions or logos inside the pictures. Each shot is one continuous moment in one place. Keep the same characters all the way through."""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def clean(x, limit):
    return re.sub(r"\s+", " ", str(x or "")).strip()[:limit]


def write_script(idea, kind, n, shot_seconds, model):
    """Ask the chosen Ollama model for the whole script. Returns title, look, cast and shots."""
    if not ensure_ollama():
        raise ValueError("Ollama is not running and could not be started. Install it from ollama.com, then try again.")
    if not model:
        refresh_text_models()
        model = default_text_model()
    if not model:
        raise ValueError("There is no writing model on this computer yet. Open Models and download the Script writer.")
    body = {"model": model, "stream": False, "format": script_schema(n), "keep_alive": 0, "think": False,
            "options": {"temperature": 0.8, "num_ctx": 8192, "num_predict": 600 + 260 * n},
            "messages": script_messages(idea, kind, n, shot_seconds)}
    try:
        res = ollama_call("/api/chat", body, timeout=1800)
    except ValueError as e:
        if "think" not in str(e).lower():
            raise
        body.pop("think")  # some models cannot switch their thinking off
        res = ollama_call("/api/chat", body, timeout=1800)
    raw = (res.get("message") or {}).get("content", "")
    try:
        data = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            raise ValueError("The writing model did not return a script. Try again, or pick another model.")
        data = json.loads(m.group(0))
    cast = []
    for c in data.get("characters") or []:
        name, look = clean(c.get("name"), 40), clean(c.get("appearance"), 400)
        if look.lower().startswith(name.lower() + " is "):
            look = look[len(name) + 4:]
        if name and look:
            cast.append({"name": name, "look": look})
    names = {c["name"].lower(): c["name"] for c in cast}
    shots = [{"text": clean(x.get("picture"), 1500), "motion": clean(x.get("motion"), 600),
              "caption": clean(x.get("narration"), 600),
              "who": [names[w] for w in dict.fromkeys(clean(v, 40).lower() for v in (x.get("who") or [])) if w in names]}
             for x in (data.get("shots") or [])[:n] if isinstance(x, dict)]
    shots = [x for x in shots if x["text"]]
    if not shots:
        raise ValueError("The writing model returned an empty script. Try again, or pick another model.")
    return {"title": clean(data.get("title"), 80), "look": clean(data.get("look"), 600), "cast": cast, "shots": shots}


def script_task(pid, model, n, shot_seconds, begin):
    """Runs in its own thread: waits for the picture/video job in progress (if any), then writes the script."""
    with HEAVY:
        with LOCK:
            p = P.get(pid)
            if not p:
                return
            p["writing"] = "writing"
            idea, kind = p.get("idea", ""), p.get("kind", "other")
        try:
            try:  # hand ComfyUI's memory back first so the writing model has room
                if comfy_up(timeout=2):
                    comfy_post("/free", {"unload_models": True, "free_memory": True}, timeout=20)
            except Exception:
                pass
            log("writing script for", pid, "with", model or "(default model)")
            sc = write_script(idea, kind, n, shot_seconds, model)
            with LOCK:
                p = P.get(pid)
                if not p:
                    return
                p["name"] = sc["title"] or p["name"]
                p["style"] = sc["look"]
                merge_cast(p, sc["cast"], rewritten=True)
                p["shots"] = []
                for x in sc["shots"]:
                    shot = new_shot(p)
                    shot.update(text=x["text"], motion=x["motion"], caption=x["caption"], who=x["who"],
                                seconds=shot_seconds)
                    p["shots"].append(shot)
                p.pop("writing", None)
                p.pop("script_error", None)
                if (p.get("music") or {}).get("current") == "piece":
                    # music that was written for the old script no longer fits; Begin has new music written
                    p.pop("soundtrack", None)
                    p.pop("soundtrack_name", None)
                    p["music"]["current"] = None
                save_project(p)
                log("script written for", pid, "-", len(p["shots"]), "shots")
                if begin:
                    try:
                        begin_project(pid)
                    except ValueError as e:  # the script is fine: say why nothing was started
                        log("could not begin", pid, e)
                        p["begin_error"] = str(e)
                        save_project(p)
        except Exception as e:
            log("script failed for", pid, e)
            with LOCK:
                p = P.get(pid)
                if p:
                    p.pop("writing", None)
                    p["script_error"] = str(e) or "The script could not be written."
                    save_project(p)


def start_script(pid, model, total_seconds, shot_seconds, begin):
    with LOCK:
        p = P[pid]
        n = max(1, min(60, math.ceil(total_seconds / shot_seconds)))
        p["writing"] = "waiting"
        p.pop("script_error", None)
        p.pop("begin_error", None)
        p["length"], p["shot_seconds"] = n * shot_seconds, shot_seconds
        if model:
            S["settings"]["text_model"] = model
            save_state()
        save_project(p)
    threading.Thread(target=script_task, args=(pid, model, n, shot_seconds, begin), daemon=True).start()
    return n


# ---------------------------------------------------------------- a song (or voiceover) of your own, made into shots

SONG_NOTES = {
    "music": ("a music video for the song below", "the singer", "sings",
              "Give the song a look and a story that fits its words and the idea. The STORY shots tell that story, a "
              "different moment each time, building from the start of the song to its end; show the idea happening, "
              "not only a mood."),
    "commercial": ("a commercial for the voiceover below", "the presenter", "says",
                   "Hook the viewer in the first shot and end on the product or the message. The STORY shots show the "
                   "product, the place or the people it is for."),
}


def song_schema(n):
    """n: the number of STORY shots (the shots of the singer are put together from "places")."""
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "title": text, "look": text, "performer": text,
            "characters": {"type": "array", "items": {
                "type": "object", "properties": {"name": text, "appearance": text}, "required": ["name", "appearance"]}},
            "places": {"type": "array", "minItems": 2, "maxItems": SONG_PLACES, "items": text},
            "shots": {"type": "array", "minItems": n, "maxItems": n, "items": {
                "type": "object", "properties": {"who": {"type": "array", "items": text}, "picture": text,
                                                 "motion": text},
                "required": ["who", "picture", "motion"]}},
        },
        "required": ["title", "look", "performer", "characters", "places", "shots"],
    }


SONG_PLACES = 5  # at most this many places the singer sings in, each for a stretch of the song


def song_rows(items):
    """The STORY shots as the script writer reads them, numbered in order, with the words heard over each one."""
    rows = []
    for k, x in enumerate((x for x in items if not x.get("on_camera")), 1):
        rows.append(f"{k}. {x['seconds']:.1f} s: " + (f'over the words "{x["words"]}"' if x["words"] else "music only"))
    return "\n".join(rows)


def song_messages(idea, kind, items):
    what, who, verb, note = SONG_NOTES.get(kind, SONG_NOTES["music"])
    n = sum(1 for x in items if not x.get("on_camera"))
    words = " / ".join(dict.fromkeys(x["words"] for x in items if x["words"]))
    system = ("You are a music video and commercial director and storyboard artist. You turn a song or a voiceover, "
              "already cut into shots, into a shot list for AI picture and video generators. You answer with JSON only.")
    user = f"""Write the storyboard for {what}.

The words: {words or "(none)"}

The idea: {idea or "(none given: take it from the words)"}

Between the shots of {who} {verb[:-1]}ing to the camera, which are already planned, come {n} STORY shots, in this order:

{song_rows(items)}

{note}

Return JSON with:
- "title": a short title.
- "look": one sentence giving the visual style of the whole video (the medium or art style, the lighting, the colour palette). It is added to every shot, so keep it general.
- "performer": the first name of {who}, exactly as in "characters".
- "characters": the people (or creatures) who appear in more than one shot, {who} first, with a first name. Only people or creatures: objects, places and effects are described in each shot's "picture" instead. For each one give "name" (one or two words) and "appearance": one sentence of plain visual facts only (age, build, hair, clothing, one distinctive feature), taken from the idea when it describes them. Write it so that it reads correctly after "<name> is". That exact sentence is pasted into every shot the character is in.
- "places": 2 to {SONG_PLACES} places where {who} {verb} to the camera, in the order of the song (the first for its start, the last for its end), following the story. Each one is a short phrase of what is around and behind {who} and the light there, such as "at a desk in a dark dorm room, lit by an amber lamp, rain on the window behind".
- "shots": exactly {n} items, one for each STORY shot, in the order above. For each one:
  - "who": the names of the characters visible in this shot, exactly as written in "characters" (may be empty).
  - "picture": what the camera sees in the first frame, written for a picture generator: who is there, what they are doing, where they are and the time of day. 20 to 40 words. Show the story happening; {who} may be in it, but not {verb[:-1]}ing to the camera. Always call characters by their names. Do not describe what they look like again, and do not mention the art style.
  - "motion": one sentence: one simple action, and how the camera moves, if it does.

Rules: no text, captions or logos inside the pictures. Each shot is one continuous moment in one place. Do not repeat a picture: every shot shows something new."""
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def singer_shot(performer, place, again, verb):
    """A shot of the singer singing to the camera, put together rather than written: the lips follow a face that is
    seen from the chest up, turned to the camera, eyes open and lit; a line that goes on is seen closer, from the side."""
    who = performer or "The singer"
    frame = ("seen closer, the face and shoulders, from slightly to one side" if again else
             "seen from the chest up, facing the camera, head up and eyes open")
    return {"text": f"{who} {frame}, {verb[:-1]}ing, {place}.".replace(", ,", ","),
            "motion": f"{who} {verb} the words straight to the camera with feeling, the mouth opening wide and clearly "
                      "shaping every word, the face lit and in full view.",
            "who": [performer] if performer else []}


def write_song_script(idea, kind, items, model=""):
    """The script writer fills in the shots of a song: the STORY shots one by one, and the places the singer sings in;
    the shots of the singer are put together from those (songs.plan decides which shots they are). Returns title,
    look, cast, performer, shots (one for every item)."""
    if not ensure_ollama():
        raise ValueError("Ollama is not running and could not be started.")
    refresh_text_models()
    model = model or default_text_model()
    if not model:
        raise ValueError("There is no writing model on this computer yet. Open Models and download the Script writer.")
    n = sum(1 for x in items if not x.get("on_camera"))
    body = {"model": model, "stream": False, "format": song_schema(n), "keep_alive": 0, "think": False,
            "options": {"temperature": 0.8, "num_ctx": 16384, "num_predict": 900 + 240 * n},
            "messages": song_messages(idea, kind, items)}
    try:
        res = ollama_call("/api/chat", body, timeout=2400)
    except ValueError as e:
        if "think" not in str(e).lower():
            raise
        body.pop("think")
        res = ollama_call("/api/chat", body, timeout=2400)
    raw = (res.get("message") or {}).get("content", "")
    try:
        data = json.loads(raw)
    except ValueError:
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            raise ValueError("The writing model did not return a script. Try again, or pick another model.")
        data = json.loads(m.group(0))
    cast = []
    for c in data.get("characters") or []:
        name, look = clean(c.get("name"), 40), clean(c.get("appearance"), 400)
        if look.lower().startswith(name.lower() + " is "):
            look = look[len(name) + 4:]
        if name and look:
            cast.append({"name": name, "look": look})
    names = {c["name"].lower(): c["name"] for c in cast}
    performer = names.get(clean(data.get("performer"), 40).lower()) or (cast[0]["name"] if cast else "")
    story = []
    for x in (data.get("shots") or [])[:n]:
        x = x if isinstance(x, dict) else {}
        who = [names[w] for w in dict.fromkeys(clean(v, 40).lower() for v in (x.get("who") or [])) if w in names]
        story.append({"text": clean(x.get("picture"), 1500), "motion": clean(x.get("motion"), 600), "who": who})
    while len(story) < n:  # a model that stopped short: the shots it did not fill stay empty to write by hand
        story.append({"text": "", "motion": "", "who": []})
    places = [clean(x, 300).rstrip(".") for x in (data.get("places") or []) if clean(x, 300)][:SONG_PLACES]
    places = places or ["against a plain dark background, softly lit"]
    verb = SONG_NOTES.get(kind, SONG_NOTES["music"])[2]
    sing = [k for k, x in enumerate(items) if x.get("on_camera")]
    story_it, shots = iter(story), []
    for k, x in enumerate(items):
        if x.get("on_camera"):  # the places follow the song: each one for an equal run of the singer's shots
            place = places[min(len(places) - 1, sing.index(k) * len(places) // max(1, len(sing)))]
            shots.append(singer_shot(performer, place, x.get("again"), verb))
        else:
            shots.append(next(story_it))
    return {"title": clean(data.get("title"), 80), "look": clean(data.get("look"), 600), "cast": cast,
            "performer": performer, "shots": shots}


def song_slice(src, dst, start, seconds):
    """`seconds` of the song's voice from `start` (before the song begins: silence), for one shot's lip sync."""
    a = voices.load(src)
    if a is None:
        raise JobFailed("The song's voice could not be read back.")
    rate, out = voices.RATE, array.array("h", bytes(2 * int(round(seconds * voices.RATE))))
    k0 = int(round(start * rate))
    for k in range(len(out)):
        j = k0 + k
        if 0 <= j < len(a):
            out[k] = a[j]
    # A sung verse split from the music is often far quieter than a line read aloud, and the lips follow a quiet
    # voice only weakly: the slice is raised so its loudest moment is as loud as a spoken line's (at most 4 times)
    peak = max((abs(x) for x in out), default=0)
    if peak:
        gain = min(4.0, 23000 / peak)
        if gain > 1.05:
            out = array.array("h", (max(-32768, min(32767, int(x * gain))) for x in out))
    voices.save(out, dst)


def run_listen_job(job):
    """Listen to the project's song (or voiceover): separate the voice, write down the words with their times, cut
    the song into shots, have the script writer fill them in, and (when asked) begin the whole movie."""
    with LOCK:
        p = P[job["project"]]
        mdir = media_dir(p["id"])
        src = mdir / (p.get("song") or {}).get("file", "")
        idea, kind, language = p.get("idea", ""), p.get("kind", "music"), (p.get("song") or {}).get("language")
    if not src.is_file():
        raise JobFailed("The song file is missing. Add it again.")
    if not songs.ready():
        job["stage"] = f"Setting up the song tools (once, about {songs.DOWNLOAD_GB:.0f} GB)"
        try:
            songs.install(lambda t: log("song tools:", t[-500:]))
        except RuntimeError as e:
            raise JobFailed(str(e))
    stages = {"separating": "Taking the voice apart from the music", "transcribing": "Writing down the words"}
    work = DATA / f"_listen_{job['id']}"
    try:
        try:
            free_engine_memory()
        except Exception:
            pass
        try:
            words, total = songs.listen(src, work, FFMPEG, stage=lambda st: job.update(stage=stages.get(st, st)),
                                        language=language, log=lambda t: log("song listener:", t))
        except RuntimeError as e:
            raise JobFailed(str(e))
        stamp = int(time.time())
        vocals, backing = f"song_voice_{stamp}.wav", f"song_music_{stamp}.wav"
        shutil.move(str(work / "vocals.wav"), str(mdir / vocals))
        shutil.move(str(work / "backing.wav"), str(mdir / backing))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    # the voice as the lip sync takes it (one channel, the narrator's rate): each lip-synced shot gets its slice
    lips_src = mdir / f"song_voice_{stamp}_lips.wav"
    r = subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(mdir / vocals), "-ac", "1", "-ar", str(voices.RATE),
                        "-sample_fmt", "s16", str(lips_src)], capture_output=True, text=True)
    if r.returncode != 0:
        raise JobFailed("The song's voice could not be prepared for lip sync: " + r.stderr[-200:])
    plan = songs.plan(words, total, FPS)
    if not plan:
        raise JobFailed("The song seems to be empty.")
    with LOCK:
        p = P[job["project"]]
        p["song"].update(voice=vocals, music=backing, words=words, seconds=round(total, 3), lyrics=songs.lyric_sheet(plan))
        save_project(p)
    # the script writer fills in the shots that start a new picture; a shot that carries on is the same scene
    items = []
    for x in plan:
        if x["goes_on"] and items:
            items[-1]["seconds"] += x["len"]
        else:
            items.append({"seconds": x["len"], "words": x["words"], "again": x.get("again", False),
                          "on_camera": x.get("on_camera", False)})
    script = None
    if (S["settings"].get("text_model") or default_text_model()):
        job["stage"] = f"Writing what the {len(items)} shots show"
        try:
            script = write_song_script(idea, kind, items, S["settings"].get("text_model") or "")
        except Exception as e:  # the shots are still cut to the song: their pictures can be written by hand
            log("song script failed:", e)
            with LOCK:
                P[job["project"]]["script_error"] = str(e) or "The shots could not be written."
    with LOCK:
        p = P[job["project"]]
        if script:
            p["name"] = script["title"] or p["name"]
            p["style"] = script["look"] or p.get("style", "")
            merge_cast(p, script["cast"], rewritten=True)
            p.pop("script_error", None)
        filled = iter(script["shots"]) if script else iter(())
        shots, cur = [], None
        for x in plan:
            s = new_shot(p)
            if not x["goes_on"]:
                cur = next(filled, {"text": "", "motion": "", "who": []})
            sings = bool(x["sung"] and x.get("on_camera", True))
            who = list(cur.get("who") or [])
            if sings and script and script["performer"] and script["performer"] not in who:
                who.insert(0, script["performer"])
            s.update(text=cur.get("text", ""), motion=cur.get("motion", ""), who=who, caption=x["words"],
                     seconds=songs.clip_seconds(x["len"]), start_from="previous" if x["goes_on"] else "picture",
                     steady=True, song_at=round(x["at"], 4), song_len=round(x["len"], 4), lips=sings, camera="still" if sings else "")
            if sings:  # its slice of the song's voice, which the mouth is filmed to (the movie plays the song itself)
                name = f"{s['id']}_own_1_song.wav"
                early = 1.0 / FPS if x["goes_on"] else 0.0  # a carried-on clip loses its first frame (scenes.carry_on)
                song_slice(lips_src, mdir / name, x["at"] - early, s["seconds"] + 0.2)
                s.update(own=name, owns=[name], own_seconds=s["seconds"], own_from="the song")
            shots.append(s)
        p["shots"] = shots
        p["length"] = round(total, 3)
        p["song"]["state"] = "done"
        p.setdefault("music", {})["on"] = True
        save_project(p)
        begin = job.get("begin") and script
    if begin:
        try:
            begin_project(job["project"])
        except ValueError as e:
            with LOCK:
                P[job["project"]]["begin_error"] = str(e)
                save_project(P[job["project"]])


def song_upload(pid, raw, filename, begin=False, language=None):
    """Your song (or voiceover) for a music video or commercial: it becomes the project's soundtrack, and a job
    listens to it and cuts it into shots."""
    ext = Path(filename or "").suffix.lower()
    if ext not in AUDIO_EXT:
        raise ValueError("Use a sound file: " + ", ".join(AUDIO_EXT))
    if not raw:
        raise ValueError("That file was empty.")
    if len(raw) > 300_000_000:
        raise ValueError("That file is too big (over 300 MB).")
    with LOCK:
        p = P[pid]
        if any(j["project"] == pid and j["kind"] == "listen" and j["status"] in ("waiting", "running") for j in S["jobs"]):
            raise ValueError("The song is already being listened to.")
        name = f"soundtrack_{int(time.time())}{ext}"
        media_dir(pid).mkdir(parents=True, exist_ok=True)
        (media_dir(pid) / name).write_bytes(raw)
        p["soundtrack"], p["soundtrack_name"] = name, Path(filename).name[:80]
        p.setdefault("music", {})["current"] = "file"
        p["song"] = {"file": name, "name": Path(filename).name[:80], "state": "listening",
                     "language": language if language and re.match(r"^[a-z]{2,3}$", language) else None}
        p.pop("script_error", None)
        add_job(pid, None, "listen", front=True, begin=bool(begin))
        save_project(p)
        save_state()
    return {"ok": True}


# ---------------------------------------------------------------- the queue

def job_label(job):
    p = P.get(job["project"])
    if not p:
        return "(deleted project)"
    if job["kind"] == "play":
        return play.label(job)
    if job["kind"] == "world":
        return worlds.label(job)
    if job["kind"] == "ugc":
        return ugc.label(job)
    if job["kind"] == "movie":
        return f"Finished movie: {p['name']}"
    if job["kind"] == "listen":
        return f"Listening to the song: {p['name']}"
    if job["kind"] == "music":
        return ("Music: " if job.get("compose", True) else "Music from the studio: ") + p["name"]
    if job["kind"] == "ref":
        c = find_cast(p, job.get("cast"))
        return f"Character picture: {(c or {}).get('name') or '(removed character)'}, {p['name']}"
    i, s = find_shot(p, job["shot"])
    unit = KINDS.get(p.get("kind"), KINDS["other"])["unit"].lower()
    if job["kind"] == "sfx":
        return f"Sounds: {p['name']}, {unit} {i + 1}" if s else f"Sounds: {p['name']} (deleted {unit})"
    if job["kind"] == "voice":
        if s and s.get("own"):  # the shot's own recording, turned into one of your voices
            return f"Your line in {voices.name_of(s.get('own_as'))}: {p['name']}, {unit} {i + 1}"
        return f"Narration: {p['name']}, {unit} {i + 1}" if s else f"Narration: {p['name']} (deleted {unit})"
    what = "Picture" if job["kind"] == "image" else f"Video ({job_params(job)[0]} s{', fast' if job_params(job)[2] else ''})"
    return f"{what}: {p['name']}, {unit} {i + 1}" if s else f"{what}: {p['name']} (deleted {unit})"


def pending(pid, sid, kind):
    return any(j["project"] == pid and j["shot"] == sid and j["kind"] == kind and j["status"] in ("waiting", "running")
               for j in S["jobs"])


def pending_ref(pid, cid):
    return any(j["project"] == pid and j["kind"] == "ref" and j.get("cast") == cid and j["status"] in ("waiting", "running")
               for j in S["jobs"])


def shots_needing_picture(p):
    return [s for s in p["shots"] if (s.get("text") or "").strip() and not s.get("image")
            and not pending(p["id"], s["id"], "image")
            and (s.get("start_from") == "picture" or p.get("kind") in ("book", "story"))]


def refs_to_make(p, shots=None):
    """The characters who still need a picture of their own: they have a description, no picture yet,
    and are in one of `shots` (default: every shot that still needs its picture)."""
    if not uses_refs(p):
        return []
    shots = shots_needing_picture(p) if shots is None else shots
    wanted = {c["id"] for s in shots if (s.get("text") or "").strip() for c in shot_cast(p, s)}
    return [c for c in p.get("cast") or []
            if c["id"] in wanted and can_draw(c) and not has_ref(p, c) and not pending_ref(p["id"], c["id"])]


def queue_refs(pid, shots=None):
    """Queue the character pictures that are still missing. They go in before the pictures that use them."""
    todo = refs_to_make(P[pid], shots)
    for c in todo:
        add_job(pid, None, "ref", cast=c["id"])
    return len(todo)


def add_job(pid, sid, kind, front=False, cast=None, **extra):
    p = P[pid]
    _, s = find_shot(p, sid)
    job = {"id": new_id("j"), "project": pid, "shot": sid, "kind": kind, "status": "waiting",
           "created": time.time(), "attempts": 0, **extra}
    if kind == "ref":
        job["cast"] = cast
    if kind == "video" and s:
        job["seconds"] = int(s.get("seconds", 3))
        job["start_from"] = s.get("start_from", "picture")
    if front:
        first_wait = next((i for i, j in enumerate(S["jobs"]) if j["status"] == "waiting"), len(S["jobs"]))
        S["jobs"].insert(first_wait, job)
    else:
        S["jobs"].append(job)
    return job


def queue_shot(pid, sid, what):
    """Queue a picture or a video for one shot. A video that starts from the shot's picture
    gets the picture queued first when there is none yet."""
    with LOCK:
        p = P[pid]
        _, s = find_shot(p, sid)
        if s is None:
            raise ValueError("That shot no longer exists.")
        if not (s.get("text") or "").strip():
            raise ValueError("Describe what happens in this shot first.")
        added = []
        if what == "image":
            need_models("picture")
            queue_refs(pid, [s])
            added.append(add_job(pid, sid, "image"))
        else:
            picture_first = s.get("start_from") == "picture" and not s.get("image") and not pending(pid, sid, "image")
            need_models(*(["picture"] if picture_first else []), "video")
            if picture_first:
                queue_refs(pid, [s])
                added.append(add_job(pid, sid, "image"))
            added.append(add_job(pid, sid, "video"))
        save_state()
        return added


def queue_everything(pid, videos=None):
    """Queue whatever is still missing: all pictures first (one model), then all videos (the other).
    Loading a model takes a while, so doing each kind in one run is the quickest order."""
    with LOCK:
        p = P[pid]
        n = 0
        if videos is None:
            videos = p.get("make_videos", True)
        need = shots_needing_picture(p)
        films = [s for s in p["shots"] if (s.get("text") or "").strip() and not s.get("video")
                 and not pending(pid, s["id"], "video")] if videos else []
        need_models(*(["picture"] if need else []), *(["video"] if films else []))
        n += queue_refs(pid, need)  # character pictures first: the shots' pictures are drawn from them
        for s in need:
            add_job(pid, s["id"], "image")
            n += 1
        for s in films:
            add_job(pid, s["id"], "video")
            n += 1
        save_state()
        return n


def begin_project(pid):
    """The one button: every missing picture, then every missing video, then join it all into one movie."""
    with LOCK:
        p = P[pid]
        if not any((s.get("text") or "").strip() for s in p["shots"]):
            raise ValueError("There is nothing to make yet. Write the script first.")
        n = queue_everything(pid, videos=True)
        p.pop("begin_error", None)
        if (p.get("sounds") or {}).get("on") and models.kit_ready("effects"):
            n += queue_sounds(pid)
        read = (p.get("narrator") or {}).get("on") and voices.state()["ready"]
        maker = voices.maker_state()["ready"]  # without it a recording is heard as it was recorded
        for s in narration_todo(p):
            if (maker if s.get("own") else read):
                add_job(pid, s["id"], "voice", if_unread=True)
                n += 1
        if (p.get("music") or {}).get("on") and not p.get("soundtrack") and not pending(pid, None, "music"):
            add_job(pid, None, "music", compose=True)  # after the videos, before the movie is put together
            n += 1
        S["jobs"] = [j for j in S["jobs"]
                     if not (j["project"] == pid and j["kind"] == "movie" and j["status"] == "waiting")]
        add_job(pid, None, "movie")
        save_state()
        return n + 1


def queue_sounds(pid, again=False):
    """Queue the sounds of every shot that has none yet (or of every shot, to make them all again)."""
    p = P[pid]
    todo = [s for s in p["shots"] if (s.get("text") or "").strip() and (again or not s.get("sfx"))
            and not pending(pid, s["id"], "sfx")]
    for s in todo:
        add_job(pid, s["id"], "sfx")
    return len(todo)


def voice_print_of(voice, words):
    return hashlib.sha1(f"{voice}\n{words}".encode()).hexdigest()[:12] if words else ""


def line_voice(p, s):
    """Whose voice reads a shot's line: the character who says it (the shot's "Spoken by"), else the narrator."""
    return s.get("speaker") or (p.get("narrator") or {}).get("voice") or ""


def spoken(p, text):
    """A line as the voice reads it: the project's "say it like this" words swapped in (p["say"], e.g. a made-up
    name spelled the way it sounds: {"Comedeez": "Comma deez"}). The captions keep the line as it is written.
    A word is found whole, also when it starts or ends with a sign ("C++", "Dr.", ".NET"), and the way to say it
    goes in exactly as typed, backslashes too."""
    for word, say in (p.get("say") or {}).items():
        if not word.strip():
            continue
        text = re.sub(r"(?<!\w)" + re.escape(word) + r"(?!\w)", lambda _m, say=say: say, text, flags=re.I)
    return text


def reply_voice(p, s):
    """Whose voice reads the answer to a shot's line: the one chosen for it, else the narrator's."""
    return s.get("reply_speaker") or (p.get("narrator") or {}).get("voice") or ""


CAST_TAG = "cast:"   # a line "Spoken by" a character: read in that character's own voice, set in Characters


def cast_of(p, v):
    """The character whose own voice `v` names ("cast:<id>"), or None."""
    v = str(v or "")
    return find_cast(p, v[len(CAST_TAG):]) if v.startswith(CAST_TAG) else None


def resolve_voice(p, v):
    """A voice as chosen for a line -> (the voice, its pitch). A character's own voice is the voice and pitch set
    for them in Characters ("" when they have none); any other choice is itself, at its own pitch."""
    if str(v or "").startswith(CAST_TAG):
        c = cast_of(p, v)
        return (c.get("voice") or "", voices.clean_pitch(c.get("pitch") or 1.0)) if c else ("", 1.0)
    return (v or "", 1.0)


def voice_key(voice, pitch):
    """A voice and its pitch as one word, for the print of a line. A voice at its own pitch is just its name, so
    the lines read before characters had voices keep their prints."""
    return voice if abs(pitch - 1) < 1e-3 else f"{voice}@{pitch:g}"


def line_voice_of(p, s):
    return resolve_voice(p, line_voice(p, s))


def reply_voice_of(p, s):
    return resolve_voice(p, reply_voice(p, s))


def silent_speaker(p, s):
    """Why a shot's line (or its answer) cannot be read in the character voice chosen for it, or ""."""
    for v in (s.get("speaker"), s.get("reply_speaker") if reply_of(s) else ""):
        if str(v or "").startswith(CAST_TAG):
            c = cast_of(p, v)
            if c is None:
                return "A character this line (or its answer) is spoken by was removed. Choose another voice for it."
            if not c.get("voice"):
                return f"{c.get('name') or 'That character'} has no voice yet. Choose one under their name in Characters."
    return ""


def check_line_voice(p, v):
    """A voice chosen for a line on the page: a character's own voice needs the character, with a voice set."""
    if str(v or "").startswith(CAST_TAG):
        c = cast_of(p, v)
        if c is None:
            raise ValueError("That character is not in Characters any more.")
        if not c.get("voice"):
            raise ValueError(f"{c.get('name') or 'That character'} has no voice yet. Choose one under their name in Characters.")
        v = c["voice"]
    check_voice_choice(v)


def voice_print_of_line(voice, words, reply_voice="", reply=""):
    """The print of a line read in `voice` (and of its answer read in `reply_voice`, when it has one). A line without
    an answer keeps the print it always had."""
    if reply:
        return voice_print_of(f"{voice}|{reply_voice}", f"{words}\n{reply}")
    return voice_print_of(voice, words)


def voice_print(p, s):
    """What a shot's spoken line is made from now: the words as the voice reads them and the voice (and the answer's,
    when it has one). When any of them changes, the line is stale."""
    return voice_print_of_line(voice_key(*line_voice_of(p, s)), spoken(p, " ".join((s.get("caption") or "").split())),
                               voice_key(*reply_voice_of(p, s)), spoken(p, reply_of(s)))


def own_stale(s):
    """Is this shot's own recording still to be turned into the voice chosen for it (or chosen since)? A turned line
    remembers what it was made from: [the recording, the voice] (own_voice_for)."""
    return bool(s.get("own") and s.get("own_as")) and (
        not s.get("own_voice") or s.get("own_voice_for") != [s.get("own"), s.get("own_as")])


def heard(p, s, mdir):
    """What the movie plays over this shot, and how long it lasts: the shot's own recording when it has one (always
    heard: as it was recorded, or turned into one of your voices once that is made), else its line read aloud when
    the project's narrator is on. (None, None) when nothing is said over it."""
    if s.get("own"):
        if s.get("own_as") and not own_stale(s) and (mdir / s["own_voice"]).exists():
            return mdir / s["own_voice"], s.get("own_voice_seconds")
        if (mdir / s["own"]).exists():
            return mdir / s["own"], s.get("own_seconds")
    if ((p.get("narrator") or {}).get("on") and s.get("voice") and (s.get("caption") or "").strip()
            and (mdir / s["voice"]).exists()):
        return mdir / s["voice"], s.get("voice_seconds")
    return None, None


def check_voice_choice(v):
    """A voice of your own can be chosen for a line only where the voice maker can speak in it: a plain no otherwise."""
    if voices.is_mine(v):
        if not voices.voice_info(v):
            raise ValueError("That voice of yours is not on this computer.")
        maker = voices.maker_state()
        if not maker["ready"]:
            raise ValueError(maker["why"])


def uses_maker(job):
    """Does this voice job need the voice maker (one of your own voices)? It takes about 20 seconds to start."""
    p = P.get(job["project"])
    _, s = find_shot(p, job["shot"]) if p else (-1, None)
    if not s:
        return False
    if s.get("own"):
        return bool(s.get("own_as"))
    return voices.is_mine(line_voice_of(p, s)[0]) or bool(reply_of(s)) and voices.is_mine(reply_voice_of(p, s)[0])


def wants_lips(p, s):
    """Is this shot's clip to be filmed to its spoken line (lip sync)? When a character says it ("Spoken by"), or the
    line is the shot's own recording, and its "Lips move with the line" box is left ticked. Only LTX 2.5 can do it;
    the Wan models film as before."""
    if s.get("lips", True) is False:
        return False
    return bool(s.get("own")) or (bool(s.get("speaker")) and bool((s.get("caption") or "").strip()))


def lips_tracks(line, parts, folder, stem, lead=None):
    """A shot's spoken line as the video model hears it, one sound file per part of the clip: silence, then the line
    from voices.LEAD seconds after the shot begins (where the finished movie plays a line it was filmed to), then
    silence to the part's end. Part n starts where the parts before it end (the join drops the frame they share)."""
    a = voices.load(line)
    if a is None:
        raise JobFailed("The spoken line of this shot could not be read back, so the lips cannot be fitted to it.")
    total = (sum(parts) * FPS + 1) / FPS
    full = array.array("h", bytes(2 * int(round(total * voices.RATE))))
    k = int(round((voices.LEAD if lead is None else lead) * voices.RATE))
    piece = a[:max(0, len(full) - k)]
    full[k:k + len(piece)] = piece
    names, at = [], 0
    for n, part in enumerate(parts):
        start, length = int(round(at * voices.RATE)), int(round(video_frames(part) / FPS * voices.RATE))
        names.append(f"{stem}_line{n}.wav")
        voices.save(full[start:start + length], folder / names[-1])
        at += part
    return names


def line_unread(p, s):
    """Does this shot's spoken line still have to be made: never read aloud, or changed since? (For a recording of your
    own: not turned yet into the voice chosen for it.)"""
    if s.get("own"):
        return bool(s.get("own_as") and own_stale(s))
    if s.get("song_at") is not None:  # a shot of a song of your own: its words are the song's, never read aloud
        return False
    return bool((s.get("caption") or "").strip()) and (not s.get("voice") or s.get("voice_print") != voice_print(p, s)
                                                       or not (media_dir(p["id"]) / s["voice"]).exists())


def narration_todo(p, again=False):
    """The shots whose spoken line still has to be made: a narration line never read aloud or changed since, and a
    recording of your own still to be turned into the voice chosen for it (or all of them, again). A shot with your
    own recording is never read aloud: the recording is its line."""
    todo = []
    for s in p["shots"]:
        if pending(p["id"], s["id"], "voice"):
            continue
        has_line = s.get("own_as") if s.get("own") else (s.get("caption") or "").strip()
        if again and has_line or line_unread(p, s):
            todo.append(s)
    return todo


def queue_narration(pid, again=False):
    """Queue the reading of every narration line that has not been read yet, or has changed since."""
    todo = narration_todo(P[pid], again)
    for s in todo:
        add_job(pid, s["id"], "voice", if_unread=not again)
    return len(todo)


def requeue_movie(pid):
    """Put the movie together again after whatever is now in the queue for it, when there are videos to join."""
    p = P[pid]
    if any(s.get("video") for s in p["shots"]) or any(
            j["project"] == pid and j["kind"] == "video" and j["status"] in ("waiting", "running") for j in S["jobs"]):
        S["jobs"] = [j for j in S["jobs"]
                     if not (j["project"] == pid and j["kind"] == "movie" and j["status"] == "waiting")]
        add_job(pid, None, "movie")


def queue_music(pid, compose=True):
    """Queue the music for a project, and the movie again after it when there are videos to lay it under."""
    p = P[pid]
    add_job(pid, None, "music", compose=compose)
    if any(s.get("video") for s in p["shots"]) or any(
            j["project"] == pid and j["kind"] == "video" and j["status"] in ("waiting", "running") for j in S["jobs"]):
        S["jobs"] = [j for j in S["jobs"]
                     if not (j["project"] == pid and j["kind"] == "movie" and j["status"] == "waiting")]
        add_job(pid, None, "movie")
    save_state()


def remake_plan(p):
    """What a remake makes again, as (shots that get a new picture, shots that get a new video).
    A shot with a character in it gets a new picture drawn from the character pictures, and a new video
    filmed from that picture. A shot that starts from the end of a remade shot gets a new video too.
    Shots without characters are left alone: nothing about them would change."""
    pics, vids, redone = [], [], set()
    for i, s in enumerate(p["shots"]):
        if not (s.get("text") or "").strip():
            continue
        from_pic = s.get("start_from") == "picture"
        new_pic = (from_pic or p.get("kind") in ("book", "story")) and refs_expected(p, s) > 0
        if new_pic:
            pics.append(s)
        chained = s.get("start_from") == "previous" and i > 0 and p["shots"][i - 1]["id"] in redone
        if (s.get("video") or p.get("make_videos", True)) and ((new_pic and from_pic) or chained):
            vids.append(s)
            redone.add(s["id"])
    return pics, vids


def remake_project(pid, preview=False):
    """Make a project's shots again from the character pictures. The pictures and videos it has now
    stay as earlier versions. With preview=True it only reports what would be made."""
    with LOCK:
        p = P[pid]
        need_models("picture")
        if not refs_available():
            raise ValueError(NO_REFS)
        if not uses_refs(p):
            raise ValueError("Character pictures are switched off for this project. Tick the box under Characters first.")
        if p.get("writing"):
            raise ValueError("The script is being written. Try again when it is done.")
        if any(j["project"] == pid and j["status"] in ("waiting", "running") for j in S["jobs"]):
            raise ValueError("This project has work in the queue. Remove it or let it finish first.")
        pics, vids = remake_plan(p)
        if not pics:
            raise ValueError("No shot has one of the characters in it. Use their names in the shots, "
                             "or list them under “Who is in it?”, and give each a description or a picture.")
        chars = refs_to_make(p, pics)
        shape, fast = p.get("shape", "wide"), is_fast(p)
        secs = (len(chars) * estimate("image", "square")
                + sum(estimate("image", shape, refs=refs_expected(p, s)) for s in pics)
                + sum(estimate("video", shape, int(s.get("seconds", 3)), fast) for s in vids) + (30 if vids else 0))
        out = {"characters": len(chars), "pictures": len(pics), "videos": len(vids), "seconds": round(secs),
               "shots": sum(1 for s in p["shots"] if (s.get("text") or "").strip())}
        if preview:
            return out
        queue_refs(pid, pics)
        for s in pics:
            add_job(pid, s["id"], "image")
        for s in vids:
            add_job(pid, s["id"], "video")
        if vids:
            add_job(pid, None, "movie")
        save_state()
        log("remake", pid, out)
        return out


def blocked(job):
    """None = ready to run, 'wait' = something it needs is still in the queue, other text = cannot run."""
    p = P.get(job["project"])
    if not p:
        return "The project was deleted."
    if job["kind"] == "play":
        return play.blocked(job)
    if job["kind"] == "world":
        return worlds.blocked(job)
    if job["kind"] == "ugc":
        return ugc.blocked(job)
    if job["kind"] == "movie":
        if any(j["project"] == p["id"] and j["kind"] in ("image", "video", "music", "sfx", "voice", "listen") and j["status"] in ("waiting", "running")
               for j in S["jobs"]):
            return "wait"
        return None if any(s.get("video") for s in p["shots"]) else "There are no finished videos to join."
    if job["kind"] == "music":
        return None if any((s.get("text") or "").strip() for s in p["shots"]) else "There are no shots to write music for."
    if job["kind"] == "listen":
        return None
    if job["kind"] == "ref":
        c = find_cast(p, job.get("cast"))
        if c is None:
            return "The character was removed."
        return None if can_draw(c) else "Give this character a name and a description first."
    i, s = find_shot(p, job["shot"])
    if s is None:
        return "The shot was deleted."
    if job["kind"] == "image":  # its characters' pictures come first
        return "wait" if any(pending_ref(p["id"], c["id"]) for c in shot_cast(p, s)) else None
    if job["kind"] != "video":
        return None
    # A video waits for whatever it starts from, also when that is being made again (a remake):
    # otherwise it would be filmed from the old picture.
    src = job_params(job)[1]
    if src == "picture":
        if pending(p["id"], s["id"], "image") or ugc.frames_pending(p["id"]):
            return "wait"
        if not s.get("image"):
            return "This shot has no picture to start from."
    if src == "previous" and i > 0:
        prev = p["shots"][i - 1]
        if pending(p["id"], prev["id"], "video"):
            return "wait"
        if not prev.get("video"):
            return "The shot before this one has no video yet."
    return None


def next_job():
    with LOCK:
        for j in S["jobs"]:
            if j["status"] != "waiting":
                continue
            b = blocked(j)
            if b is None:
                return j
            if b != "wait":
                j["status"] = "failed"
                j["error"] = b
                j["finished"] = time.time()
                save_state()
    return None


def lower_first(look):
    """'A tall robot' -> 'a tall robot', so it reads on after 'Name is'."""
    if look and (look.split(" ", 1)[0].lower() in ("a", "an", "the") or (look[0].isupper() and look[1:2].islower())):
        return look[0].lower() + look[1:]
    return look


def cast_for(p, s, refs=()):
    """The characters in a shot, each with its fixed description. The picture model has no memory, so
    the same words go into every prompt the character is in. A character whose reference picture is
    shown to the model (`refs`, in order) is also pointed at as <image1>, <image2>, ..."""
    out = []
    shown = {c["id"]: n for n, c in enumerate(refs, 1)}
    for c in shot_cast(p, s):
        name, look = c["name"].strip(), (c.get("look") or "").strip().rstrip(".")
        n = shown.get(c["id"])
        if n and look:
            out.append(f"{name} is the character shown in <image{n}>: {lower_first(look)}.")
        elif n:
            out.append(f"{name} is the character shown in <image{n}>.")
        elif look:
            out.append(f"{name} is {lower_first(look)}.")
    return " ".join(out)


def sentence(text):
    text = (text or "").strip().rstrip(".").strip()
    return text + "." if text else ""


def picture_prompt(p, s, refs=()):
    lead = REF_LEAD if refs else ""
    return " ".join(x for x in (lead, sentence(s.get("text")), eyeline(p, s), cast_for(p, s, refs),
                                sentence(p.get("style"))) if x)


def partner(p, s, speaker):
    """Whom a character speaking in this shot talks to: the one chosen to answer, else another character in the shot,
    else whoever speaks in the shot just before or after (a conversation filmed as one close-up per line)."""
    chosen = cast_named(p, s.get("reply_by")) or cast_of(p, s.get("reply_speaker"))
    if chosen and chosen["name"].strip() != speaker:
        return chosen["name"].strip()
    named = {"who": s.get("who"), "text": f"{s.get('motion') or ''} {s.get('text') or ''}"}
    other = next((c["name"].strip() for c in shot_cast(p, named) if c["name"].strip() != speaker), None)
    if other:
        return other
    shots = p.get("shots") or []
    i = next((k for k, x in enumerate(shots) if x.get("id") == s.get("id")), None)
    for k in ((i - 1, i + 1) if i is not None else ()):
        if 0 <= k < len(shots) and shots[k].get("speaker") and (shots[k].get("caption") or "").strip():
            c = (cast_named(p, shots[k].get("line_by")) or cast_of(p, shots[k].get("speaker"))
                 or next(iter(shot_cast(p, shots[k])), None))
            if c and c["name"].strip() != speaker:
                return c["name"].strip()
    return None


def eyeline(p, s):
    """Where the people in a conversation look: at each other, as in a film, not into the lens (with nothing said
    about it the models had every speaker stare into the camera). Of two people, the one listed first in the
    characters always looks toward the right of the picture and the other toward the left, so that close-ups of the
    two cut together as if they face each other. Said without naming the camera: the video model has no negative
    prompt, and naming a thing puts it in. "" for a shot with no character's line, and for a music video's singer."""
    if s.get("song_at") is not None or not s.get("speaker") or not (s.get("caption") or "").strip():
        return ""
    first, _ = talkers(p, s)
    if not cast_named(p, first):
        return ""
    other = partner(p, s, first)
    if not other:
        return f"{first} looks at the person {first} is talking to, who stands just out of the picture to one side."
    order = [c["name"].strip() for c in p.get("cast") or []]
    side = "right" if order.index(first) < order.index(other) else "left"
    named = {"who": s.get("who"), "text": f"{s.get('motion') or ''} {s.get('text') or ''}"}
    if any(c["name"].strip() == other for c in shot_cast(p, named)):
        return f"{first} and {other} face each other and look into each other's eyes as they talk."
    # (the listener's description is left out: given it, the picture model drew the listener whole in the picture
    # and turned the speaker away into profile, the mouth hidden)
    return (f"{first} is turned three-quarters toward the {side} of the picture and keeps looking at {other}, "
            f"who stands just out of the picture on the {side}.")


def ref_prompt(p, c):
    """The words for a character's own picture: alone, whole body, plain background, in the project's look."""
    look = (c.get("look") or "").strip().rstrip(".")
    return " ".join(x for x in (f"Character design picture of {c['name'].strip()}: {lower_first(look)}.", REF_POSE,
                                sentence(p.get("style"))) if x)


def short_look(look, limit=80):
    """What kind of thing a character is, in a few words: the description up to its first detail
    ("a small penguin astronaut" from "a small penguin astronaut with an orange beak, wearing ...")."""
    text = (look or "").strip().rstrip(" .,;")
    t = text
    for m in re.finditer(r"[,;.]| with | wearing | who | that | holding | carrying ", text):
        start = text[:m.start()].strip(" .,;")
        if len(start.split()) >= 4:  # "a tall, thin woman with ..." must not stop at "a tall"
            t = start
            break
    return t if len(t) <= limit else t[:limit].rsplit(" ", 1)[0].rstrip(" ,;")


def who_is_who(p, s):
    """One short sentence per character in a shot, for the video model. It sees the picture but has never
    heard the names, so without this "Waddle waves" can make the rocket beside him grow an arm and wave."""
    named = {"who": s.get("who"), "text": f"{s.get('motion') or ''} {s.get('text') or ''}"}
    kinds = [(c["name"].strip(), short_look(c.get("look"))) for c in shot_cast(p, named)]
    return " ".join(f"{name} is {lower_first(kind)}." for name, kind in kinds if kind)


def video_prompt(p, s, lips=False, engine=None):
    """lips: the shot is filmed to its spoken line (lip sync), so the words and who says them are part of it.
    engine "ltx": the look is given without its "no ..." parts (positive_only)."""
    style = positive_only(p.get("style")) if engine == "ltx" else p.get("style")
    camera = CAMERAS.get(s.get("camera") or "", CAMERAS[""])[1]
    return " ".join(x for x in (camera, sentence(s.get("motion")), lips_sentence(p, s) if lips else "", who_is_who(p, s),
                                sentence(s.get("text")), sentence(style)) if x)


def positive_only(words):
    """The words without their "no ..." parts: "Soft light, no text, no watermark" -> "Soft light". LTX 2.5 films here
    without a negative prompt (a guidance of 1), so naming what should not be in a clip only puts it there: a look
    that said "no captions, no subtitles" gave a speaking character's clip made-up subtitles."""
    out = re.sub(r"(?:^|(?<=[,.;]))\s*(?:no|not|without|never)\b[^,.;]*[,.;]?", "", words or "", flags=re.I)
    return re.sub(r"\s*[,;]\s*$", "", out.strip()).strip()


def cast_named(p, name):
    """The project's character called `name` (any case), or None."""
    want = (name or "").strip().lower()
    return next((c for c in p.get("cast") or [] if want and c.get("name", "").strip().lower() == want), None)


def reply_of(s):
    """The answer to a shot's line, said by someone else in the same shot ("" when there is none). Only a line a
    character says has one, the same rule by which the page shows the answer box: when the line goes back to the
    narrator, or the shot plays your own recording (the recording is the whole line), its answer stays written but is
    not read, captioned or filmed, until a character says the line again."""
    if s.get("own") or not s.get("speaker") or not (s.get("caption") or "").strip():
        return ""
    return " ".join((s.get("reply") or "").split())


def talkers(p, s):
    """Who says the shot's line and who answers it, as the video model is told: the character chosen for each ("Said
    by" and "Answered by"), else the first character in the shot for the line and the next one for the answer."""
    named = {"who": s.get("who"), "text": f"{s.get('motion') or ''} {s.get('text') or ''}"}
    names = [c["name"].strip() for c in shot_cast(p, named)]
    # in the order of the shot's Who box (shot_cast gives them in the order of Characters, which made the first
    # character of the project speak every two-person line)
    order = [str(w).strip().lower() for w in s.get("who") or ()]
    names.sort(key=lambda n: order.index(n.lower()) if n.lower() in order else len(order))
    # "Said by" first; else the character whose own voice speaks the line (and answers it)
    chosen = cast_named(p, s.get("line_by")) or cast_of(p, s.get("speaker"))
    first = chosen["name"].strip() if chosen else (names[0] if names else "The person in the picture")
    chosen = cast_named(p, s.get("reply_by")) or cast_of(p, s.get("reply_speaker"))
    second = chosen["name"].strip() if chosen else next((n for n in names if n != first), "Someone off-screen")
    return first, second


def lips_sentence(p, s):
    """Who speaks the shot's line, and the words; then who answers, and how, when the shot has an answer."""
    first, second = talkers(p, s)
    words = " ".join((s.get("caption") or "").split())
    verb = "sings" if s.get("song_at") is not None and p.get("kind") == "music" else "speaks"  # a music video's singer
    out = f'{first} {verb}, saying: "{words}"' if words else f"{first} {verb}."   # (a recording of your own may have no words written)
    reply = reply_of(s)
    if reply:
        out += f' Then {second} answers, saying: "{reply}"'
    look = eyeline(p, s)
    return f"{out} {look}" if look else out


def shot_seed(p, s, key):
    """Every shot's first picture uses the project's one seed (same starting noise, closer-looking results).
    Making a shot again moves to a new seed so the retake is different."""
    return (int(p.get("seed") or 1) + 1000 * len(s.get(key, []))) % (2 ** 48)


def last_frame(video_path, out_path, at=None):
    """The clip's last frame, or (at: seconds) the last frame shown before that time: where a shot cut to the length
    of its part of a song ends in the movie."""
    seek = ["-sseof", "-1"] if at is None else ["-ss", f"{max(0.0, at - 1.5 / FPS):.4f}"]
    one = [] if at is None else ["-frames:v", "1"]
    r = subprocess.run([FFMPEG, "-y", "-v", "error", *seek, "-i", str(video_path), "-update", "1", *one,
                        "-q:v", "1", str(out_path)], capture_output=True, text=True)
    if r.returncode != 0 or not out_path.exists():
        raise JobFailed("Could not read the last frame of the previous video. " + r.stderr[-200:])


def wait_for(job, prompt_id):
    misses = 0
    while True:
        time.sleep(2)
        if job.get("cancel"):
            # First out of ComfyUI's queue, so that it cannot start between the two calls; then stopped, if it is the
            # one being made. Without its number ComfyUI stops whatever it is making, also another program's picture.
            for path, what in (("/queue", {"delete": [prompt_id]}), ("/interrupt", {"prompt_id": prompt_id})):
                try:
                    comfy_post(path, what)
                except Exception:
                    pass
            raise JobCancelled()
        try:
            h = comfy_get(f"/history/{prompt_id}")
            misses = 0
        except Exception:
            misses += 1
            if misses >= 15:
                raise ComfyDown("ComfyUI stopped answering.")
            continue
        entry = (h or {}).get(prompt_id)
        if not entry:
            continue
        status = entry.get("status", {})
        if status.get("status_str") == "success":
            for out in entry.get("outputs", {}).values():
                for f in out.get("images", []) + out.get("gifs", []) + out.get("video", []) + out.get("audio", []):
                    if f.get("type") == "output":
                        return f
            raise JobFailed("ComfyUI finished but saved no file.")
        msg = "ComfyUI reported an error."
        for m in status.get("messages", []):
            if m[0] == "execution_error":
                msg = f"{m[1].get('node_type', '')}: {str(m[1].get('exception_message', '')).strip()[:300]}"
            if m[0] == "execution_interrupted":
                msg = "It was interrupted."
        raise JobFailed(msg)


def submit_and_wait(job, graph):
    res = comfy_post("/prompt", {"prompt": graph, "client_id": CLIENT_ID})
    prompt_id = res.get("prompt_id")
    if not prompt_id:
        raise JobFailed(explain_comfy_error(json.dumps(res)))
    job["prompt_id"] = prompt_id
    out = wait_for(job, prompt_id)
    PROGRESS.pop(prompt_id, None)
    produced = COMFY_DIR / "output" / out.get("subfolder", "") / out["filename"]
    if not produced.exists():
        raise JobFailed("The finished file was not found in ComfyUI's output folder.")
    return produced


def join_parts(parts, out_path):
    """Join the parts of a long clip. Each later part starts on the frame the one before ended on,
    so its first frame is dropped."""
    cmd = [FFMPEG, "-y", "-v", "error"]
    for part in parts:
        cmd += ["-i", str(part)]
    chain = "".join(f"[{n}:v]{'trim=start_frame=1,' if n else ''}setpts=PTS-STARTPTS[v{n}];" for n in range(len(parts)))
    chain += "".join(f"[v{n}]" for n in range(len(parts))) + f"concat=n={len(parts)}:v=1:a=0[out]"
    cmd += ["-filter_complex", chain, "-map", "[out]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-crf", "16", "-movflags", "+faststart", str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0 or not out_path.exists():
        raise JobFailed("Joining the parts of the clip failed. " + r.stderr[-200:])


def to_png(src, dst, limit=1536):
    """Any picture file -> a PNG no bigger than `limit` on its long side (macOS's own converter, else ffmpeg)."""
    scale = f"scale='min({limit},iw)':'min({limit},ih)':force_original_aspect_ratio=decrease"
    for cmd in (["/usr/bin/sips", "-s", "format", "png", str(src), "--out", str(dst)],
                [FFMPEG, "-y", "-v", "error", "-i", str(src), "-vf", scale, "-frames:v", "1", str(dst)]):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            if r.returncode == 0 and dst.exists() and dst.stat().st_size > 0:
                if cmd[0].endswith("sips"):  # shrink only when it is too big (sips -Z would also enlarge)
                    q = subprocess.run([cmd[0], "-g", "pixelWidth", "-g", "pixelHeight", str(dst)],
                                       capture_output=True, text=True, timeout=30)
                    dims = [int(x) for x in re.findall(r"pixel(?:Width|Height): (\d+)", q.stdout)]
                    if dims and max(dims) > limit:
                        subprocess.run([cmd[0], "-Z", str(limit), str(dst)], capture_output=True, timeout=90)
                return
        except (OSError, subprocess.TimeoutExpired):
            continue
    raise ValueError("That file could not be read as a picture.")


def run_ref_job(job):
    """Make a character's own picture. Shots that character is in are then drawn with it as a reference."""
    with LOCK:
        p = P[job["project"]]
        c = find_cast(p, job.get("cast"))
        if c is None:
            raise JobFailed("The character was removed.")
        text = ref_prompt(p, c)
        seed = (int(p.get("seed") or 1) + 1000 * len(c.get("refs", []))) % (2 ** 48)
        mdir = media_dir(p["id"])
        mdir.mkdir(parents=True, exist_ok=True)
    produced = submit_and_wait(job, qwen_graph(text, REF_SIZE[0], REF_SIZE[1], seed, f"storyboard/{job['id']}"))
    try:
        with LOCK:
            p = P.get(job["project"])
            c = find_cast(p, job.get("cast"))
            if c is None:
                raise JobFailed("The character was removed while the picture was being made.")
            set_ref(p, c, produced)
    finally:
        produced.unlink(missing_ok=True)


def set_ref(p, c, src, own=False):
    """Store `src` as the character's reference picture (keeping the earlier ones as versions)."""
    name = f"{c['id']}_ref_{len(c.get('refs', [])) + 1}{Path(src).suffix.lower()}"
    shutil.copyfile(src, media_dir(p["id"]) / name)
    c.setdefault("refs", []).append(name)
    c["ref"] = name
    c["ref_own"] = bool(own)
    c.pop("ref_from", None)  # the gallery says where its pictures came from (gallery.py)
    save_project(p)


GALLERY = gallery.Gallery(P, LOCK, DATA, media_dir, save_project, set_ref, new_id,
                          voice_label=lambda v, pt: voices.name_of(v) + ("" if abs(pt - 1) < 1e-3 else ", " + voices.pitch_name(pt)))


def music_brief(idea, kind, look, shots):
    """The feeling of the movie, shot by shot, in a few neutral words, written by the local writing model.
    It is all the composer is told about the story: Claude runs online, and the script stays on this computer.
    Returns (overall feeling, [(first shot, feeling), ...]); both empty when there is no local model to ask."""
    try:
        if not ensure_ollama():
            return "", []
        refresh_text_models()
        model = default_text_model()
        if not model:
            return "", []
        n = len(shots)
        schema = {"type": "object", "required": ["overall", "shots"], "properties": {
            "overall": {"type": "string"},
            "shots": {"type": "array", "minItems": n, "maxItems": n, "items": {"type": "string"}}}}
        system = ("You help a composer score a short film. You are given the film's shots in order. For each shot, answer "
                  "with three to six plain words for the feeling the music should have there: mood, energy and pace only, "
                  "for example 'quiet, curious, slow' or 'fast, tense, building'. Never mention people, bodies, animals, "
                  "objects, places, names or anything that happens. 'overall' is one short phrase for the mood of the "
                  "whole film, in the same kind of words. Give exactly one answer per shot, in order.")
        listing = "\n".join(f"{i}. {s['text']}" + (f" ({s['motion']})" if s.get("motion") else "") for i, s in enumerate(shots, 1))
        body = {"model": model, "stream": False, "format": schema, "keep_alive": 0, "think": False,
                "options": {"temperature": 0.4, "num_ctx": 8192, "num_predict": 200 + 40 * n},
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": f"Kind of film: {kind}\nThe idea: {idea}\nThe look: {look}\n\nThe shots:\n{listing}"}]}
        try:
            res = ollama_call("/api/chat", body, timeout=900)
        except ValueError as e:
            if "think" not in str(e).lower():
                raise
            body.pop("think")
            res = ollama_call("/api/chat", body, timeout=900)
        raw = (res.get("message") or {}).get("content", "")
        try:
            data = json.loads(raw)
        except ValueError:
            data = json.loads(re.search(r"\{.*\}", raw, re.S).group(0))

        def mood(x):  # a handful of plain words, nothing else gets through
            return " ".join(re.sub(r"[^A-Za-z ,'\-]", " ", str(x or "")).lower().split()[:8])[:70].strip(" ,")

        sections, last = [], None
        for i, f in enumerate([mood(x) for x in (data.get("shots") or [])][:n], 1):
            if f and f != last:
                sections.append((i, f))
                last = f
        while len(sections) > 16:  # a long movie: every other turn is enough for the composer
            sections = sections[::2]
        return mood(data.get("overall")), sections
    except Exception as e:
        log("the mood brief for the music could not be written:", e)
        return "", []


def run_music_job(job):
    """Write the music for a movie (or record the piece again after it was changed in the studio) and make it
    the project's soundtrack. The length comes from the shots, so the music ends with the picture."""
    def stage(text):
        job["stage"] = text

    def stop_if_asked():
        if job.get("cancel"):
            raise JobCancelled()

    with LOCK:
        p = P[job["project"]]
        shots = [s for s in p["shots"] if (s.get("text") or "").strip()]
        if not shots:
            raise JobFailed("There are no shots to write music for.")
        secs = [int(s.get("seconds", 3)) for s in shots]
        m = dict(p.get("music") or {})
        style = m.get("style") if m.get("style") in MUSIC_STYLES else "film"
        note = clean(m.get("note"), 300)
        piece_id = None if job.get("compose", True) else m.get("piece")
        snap = {"idea": p.get("idea", ""), "kind": p.get("kind", "other"), "look": p.get("style", ""), "name": p["name"],
                "shots": [{"text": s.get("text", ""), "motion": s.get("motion", "")} for s in shots]}
        mdir = media_dir(p["id"])
        mdir.mkdir(parents=True, exist_ok=True)
    target, brief = float(sum(secs)), None
    try:
        if not piece_id:
            t = music.tools()
            why = music.missing_for_composing(t)
            if why:
                raise JobFailed(why)
            plan = music.cue_plan(secs, style)
            stage("Working out the mood")
            try:  # hand ComfyUI's memory back first so the writing model has room
                if comfy_up(timeout=2):
                    comfy_post("/free", {"unload_models": True, "free_memory": True}, timeout=20)
            except Exception:
                pass
            feel, sections = music_brief(snap["idea"], KINDS.get(snap["kind"], KINDS["other"])["label"], snap["look"], snap["shots"])
            stop_if_asked()
            brief = music.cue_message(plan, sections, feel, note, KIND_WORDS.get(snap["kind"], "film"))
            log("composing music for", job["project"], f"({style}, {plan['bars']} bars at {plan['tempo']} bpm)")
            cue = music.write_cue(plan, style, brief, on_stage=stage)
            stop_if_asked()
            rec = music.save_piece(None, {
                "name": cue["name"], "origin": f"Soundtrack for “{snap['name']}” ({music.STYLE_LABEL[style].lower()})",
                "movie": job["project"], "ly": cue["ly"], "sound": cue["sound"], "beat": cue["beat"], "desk": cue["desk"],
                "film": cue.get("film"), "withFilm": True, "scoreBpm": cue["scoreBpm"], "withBeat": cue["withBeat"]})
            piece_id = rec["id"]
        stage("Recording the audio")
        piece = music.read_piece(piece_id)
        wav, info = music.piece_audio(piece_id, tail=4.0)
        off = abs(info["music"] - target) / target
        if 0.002 < off <= 0.04:  # a hair off: nudge the speed so the last bar ends exactly with the picture
            wav, info = music.piece_audio(piece_id, seconds=target, tail=4.0)
        stop_if_asked()
        name = f"soundtrack_{int(time.time())}.m4a"
        music.encode(wav, mdir / name)
    except (RuntimeError, ValueError) as e:
        raise JobFailed(str(e))
    with LOCK:
        p = P.get(job["project"])
        if not p:
            raise JobFailed("The project was deleted.")
        p["soundtrack"], p["soundtrack_name"] = name, piece.get("name") or "Soundtrack"
        mm = p.setdefault("music", {})
        mm.update(piece=piece_id, title=piece.get("name") or "Soundtrack", current="piece", made=time.time(),
                  print=music.fingerprint(piece_id), seconds=round(info["music"], 2), target=target)
        if brief:
            mm["brief"] = brief
        save_project(p)
    log("music ready for", job["project"], f"piece {piece_id}, {info['music']:.1f}s of music for a {target:.0f}s movie")


def ask_writer(system, user, schema, tokens):
    """One question to the local writing model, answered as JSON in the given shape. None when there is no
    writing model on this computer (or it could not answer)."""
    if not ensure_ollama():
        return None
    refresh_text_models()
    model = default_text_model()
    if not model:
        return None
    body = {"model": model, "stream": False, "format": schema, "keep_alive": 0, "think": False,
            "options": {"temperature": 0.6, "num_ctx": 8192, "num_predict": tokens},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    try:
        res = ollama_call("/api/chat", body, timeout=900)
    except ValueError as e:
        if "think" not in str(e).lower():
            raise
        body.pop("think")
        res = ollama_call("/api/chat", body, timeout=900)
    raw = (res.get("message") or {}).get("content", "")
    try:
        return json.loads(raw)
    except ValueError:
        return json.loads(re.search(r"\{.*\}", raw, re.S).group(0))


def free_engine_memory():
    """Hand ComfyUI's memory back, so the writing model has room next to it."""
    try:
        if comfy_up(timeout=2):
            comfy_post("/free", {"unload_models": True, "free_memory": True}, timeout=20)
    except Exception:
        pass


def song_words(idea, kind, look, shots, note, seconds):
    """A song for the movie, written on this computer by the local writing model: (title, tags, lyrics, bpm, key).
    The tags tell the song maker what it should sound like; the lyrics are the words it sings. Without a
    writing model the film maker's note becomes the description and the song has no words."""
    plain = ("Soundtrack", clean(note, 300) or "cinematic, emotional, a slow build, strings and piano", "[Instrumental]", 96, "D minor")
    try:
        lines = max(2, min(24, round(seconds / 5.5)))   # sung words need room: about one line every five or six seconds
        schema = {"type": "object", "required": ["title", "tags", "lyrics", "bpm", "key"], "properties": {
            "title": {"type": "string"}, "tags": {"type": "string"}, "lyrics": {"type": "string"},
            "bpm": {"type": "integer"}, "key": {"type": "string", "enum": SONG_KEYS}}}
        system = ("You write the song for a short film. Its music will be made by a song generator from your description and "
                  "your words. Answer with: 'title', a short title for the song. 'tags', one line that tells the generator "
                  "what the song sounds like: the genre, the mood, the main instruments, the kind of singing voice and the "
                  "tempo in words, separated by commas, for example 'slow dark folk ballad, fingerpicked guitar, sparse piano, "
                  "soft female vocals, melancholic'. 'lyrics', the words to sing: put a label in square brackets on a line "
                  "of its own before each part ([Verse], [Chorus], [Bridge], [Outro]), write two to four short lines to a "
                  "part, in simple words that sing well, about what the film is about and in its mood, without naming the "
                  f"film. The song lasts only {int(seconds)} seconds, so write no more than {lines} lines of words in all "
                  "(fewer for a slow song: words that do not fit are rushed or cut off), and repeat the chorus only if "
                  "there is room. 'bpm', the "
                  "tempo, between 60 and 160. 'key', the key the song is in.")
        listing = "\n".join(f"{i}. {s['text']}" for i, s in enumerate(shots, 1))
        user = (f"Kind of film: {kind}\nThe idea: {idea}\nThe look: {look}\n\nThe shots:\n{listing}"
                + (f"\n\nThe film maker asks for this music: {note}" if note else ""))
        data = ask_writer(system, user, schema, 900)
        if not data:
            return plain
        key = data.get("key") if data.get("key") in SONG_KEYS else "D minor"
        try:
            bpm = int(min(160, max(60, int(data.get("bpm") or 96))))
        except (TypeError, ValueError):
            bpm = 96
        return (clean(data.get("title"), 60) or "Soundtrack", clean(data.get("tags"), 400) or plain[1],
                str(data.get("lyrics") or "").strip()[:3000] or "[Instrumental]", bpm, key)
    except Exception as e:
        log("the words for the song could not be written:", e)
        return plain


def run_song_job(job):
    """Make a song with a sung voice for the movie and make it the project's soundtrack. Everything happens on
    this computer: the local writing model writes the words, the song maker (ACE-Step 1.5) sings them."""
    if not models.kit_ready("songs"):
        raise JobFailed(NO_SONGS)
    with LOCK:
        p = P[job["project"]]
        shots = [s for s in p["shots"] if (s.get("text") or "").strip()]
        if not shots:
            raise JobFailed("There are no shots to write music for.")
        target = float(sum(int(s.get("seconds", 3)) for s in shots))
        note = clean((p.get("music") or {}).get("note"), 300)
        snap = {"idea": p.get("idea", ""), "kind": p.get("kind", "other"), "look": p.get("style", ""),
                "shots": [{"text": s.get("text", "")} for s in shots]}
        mdir = media_dir(p["id"])
        mdir.mkdir(parents=True, exist_ok=True)
    job["stage"] = "Writing the words"
    free_engine_memory()
    title, tags, words, bpm, key = song_words(snap["idea"], KINDS.get(snap["kind"], KINDS["other"])["label"], snap["look"],
                                              snap["shots"], note, target)
    if job.get("cancel"):
        raise JobCancelled()
    job["stage"] = "Making the song"
    ensure_comfy()
    need_audio_node()
    log("making a song for", job["project"], f"({target:.0f}s, {bpm} bpm, {key}): {tags[:120]}")
    produced = submit_and_wait(job, song_graph(tags, words, round(target, 1), int(time.time()) % (2 ** 31),
                                               f"storyboard/{job['id']}", bpm, key))
    name = f"soundtrack_{int(time.time())}.m4a"
    try:
        music.encode(produced, mdir / name)
    except RuntimeError as e:
        raise JobFailed(str(e))
    finally:
        produced.unlink(missing_ok=True)
    with LOCK:
        p = P.get(job["project"])
        if not p:
            raise JobFailed("The project was deleted.")
        p["soundtrack"], p["soundtrack_name"] = name, title
        mm = p.setdefault("music", {})
        for k in ("piece", "print", "brief"):
            mm.pop(k, None)
        mm.update(title=title, current="song", made=time.time(), seconds=target, target=target, words=words, sound=tags)
        save_project(p)
    log("song ready for", job["project"], f"“{title}”")


def write_sounds(pid):
    """What is heard in each shot that has no description of its sounds yet, in a few words, written by the
    local writing model. Without one, the start of the shot's own text has to do."""
    with LOCK:
        p = P[pid]
        todo = [s for s in p["shots"] if (s.get("text") or "").strip() and not (s.get("sound") or "").strip()]
        snap = [(s["id"], s.get("text", ""), s.get("motion", "")) for s in todo]
        kind, idea = KINDS.get(p.get("kind"), KINDS["other"])["label"], p.get("idea", "")
    if not snap:
        return
    lines = {}
    try:
        n = len(snap)
        schema = {"type": "object", "required": ["sounds"], "properties": {
            "sounds": {"type": "array", "minItems": n, "maxItems": n, "items": {"type": "string"}}}}
        system = ("You are the sound designer of a short film. You are given its shots in order. For each shot, write one "
                  "plain sentence that says what is HEARD there, for a sound-effects generator that knows the names sound "
                  "libraries use. Name the steady sound of the place first (rain, wind, traffic, a quiet room, a crowd, "
                  "waves, birds in a forest), then one or two things that happen in the shot (footsteps on a named "
                  "surface, a door, paper rustling, an engine), then the space (outdoors or indoors, close or distant). "
                  "Use common, concrete words; nothing poetic, no feelings, no music, no speech or voices, no names, and "
                  "no hums, drones or rumbles unless a machine is in the shot. Leave out everything that can only be seen: "
                  "light, colours, reflections, signs, fog, shadows, the camera and its focus. If a shot is silent, name "
                  "the quiet of the place (a quiet empty street at night, faint wind). "
                  "Examples: 'Light rain on a city street at night, cars passing on wet asphalt, slow footsteps, close "
                  "perspective.' 'Quiet forest at dawn, birds chirping, soft wind through leaves.' 'Busy cafe interior, "
                  "cups clinking, muffled conversations.' 'Footsteps on gravel, steady walking pace, close perspective.' "
                  "Give exactly one entry per shot, in order.")
        listing = "\n".join(f"{i}. {text}" + (f" ({motion})" if motion else "") for i, (_, text, motion) in enumerate(snap, 1))
        free_engine_memory()
        data = ask_writer(system, f"Kind of film: {kind}\nThe idea: {idea}\n\nThe shots:\n{listing}", schema, 200 + 60 * n)
        for (sid, _, _), line in zip(snap, (data or {}).get("sounds") or []):
            lines[sid] = clean(line, 240)
    except Exception as e:
        log("the sounds of the shots could not be written:", e)
    with LOCK:
        p = P.get(pid)
        if not p:
            return
        for sid, text, _ in snap:
            _, s = find_shot(p, sid)
            if s is not None and not (s.get("sound") or "").strip():
                s["sound"] = lines.get(sid) or clean(re.split(r"(?<=[.;:])\s", text.strip())[0], 200)
        save_project(p)


def run_sfx_job(job):
    """Make the sounds of one shot (footsteps, rain, traffic ...) from a description of them, on this computer."""
    if not models.kit_ready("effects"):
        raise JobFailed(NO_SOUNDS)
    with LOCK:
        p = P[job["project"]]
        _, s = find_shot(p, job["shot"])
        need_words = s is not None and not (s.get("sound") or "").strip()
    if need_words:
        job["stage"] = "Working out what is heard"
        write_sounds(job["project"])
    with LOCK:
        p = P.get(job["project"])
        _, s = find_shot(p, job["shot"]) if p else (-1, None)
        if s is None:
            raise JobFailed("The shot was deleted while this was being made.")
        text = (s.get("sound") or "").strip()
        seconds = min(SFX_MAX, max(2, int(s.get("seconds", 5))))
        seed = shot_seed(p, s, "sfxs")
        mdir = media_dir(p["id"])
        mdir.mkdir(parents=True, exist_ok=True)
    if not text:
        raise JobFailed("Say what is heard in this shot first.")
    job["stage"] = "Making the sounds"
    ensure_comfy()
    need_audio_node()
    # The sound-effects model was taught with descriptions that end in the length of the sound.
    produced = submit_and_wait(job, sfx_graph(f"{text.rstrip(' .')}. Length: {seconds} seconds", seconds + 0.5, seed, f"storyboard/{job['id']}"))
    try:
        with LOCK:
            p = P.get(job["project"])
            _, s = find_shot(p, job["shot"]) if p else (-1, None)
            if s is None:
                raise JobFailed("The shot was deleted while this was being made.")
            name = f"{s['id']}_sfx_{len(s.get('sfxs', [])) + 1}.m4a"
        # Every shot's sounds are brought to the same loudness, so no shot jumps out of the mix.
        # ... after the deepest rumble is taken out: it is felt more than heard, fights the music, and would otherwise
        # be turned up a long way by the loudness step, which hardly hears it.
        r = subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(produced), "-af", "highpass=f=75,highpass=f=75,loudnorm=I=-24:TP=-3:LRA=11",
                            "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "160k", str(mdir / name)],
                           capture_output=True, text=True)
        if r.returncode != 0 or not (mdir / name).exists():
            raise JobFailed("The sounds could not be saved. " + r.stderr[-200:])
        with LOCK:
            p = P.get(job["project"])
            _, s = find_shot(p, job["shot"]) if p else (-1, None)
            if s is None:
                raise JobFailed("The shot was deleted while this was being made.")
            s.setdefault("sfxs", []).append(name)
            s["sfx"] = name
            save_project(p)
    finally:
        produced.unlink(missing_ok=True)


def run_voice_job(job):
    """Make one shot's spoken line on this computer: its narration line read aloud in the project's voice (or in the
    voice of whoever says it, which may be one of your own), or the shot's own recording turned into one of yours."""
    with LOCK:
        p = P[job["project"]]
        _, s = find_shot(p, job["shot"])
        if s is None:
            raise JobFailed("The shot was deleted while this was being made.")
        own = bool(s.get("own"))
        words = " ".join((s.get("caption") or "").split())
        (want, wpitch), spoken_by = line_voice_of(p, s), s.get("speaker") or ""
        reply, (want2, rpitch) = reply_of(s), reply_voice_of(p, s)
        silent = silent_speaker(p, s)
        said, answered = spoken(p, words), spoken(p, reply)   # as the voices read them ("say it like this" words)
        mdir = media_dir(p["id"])
        mdir.mkdir(parents=True, exist_ok=True)
        name = f"{s['id']}_voice_{len(s.get('voices', [])) + 1}.wav"
    if own:
        return run_own_job(job)
    if not words:
        raise JobFailed("Write this shot's narration line first.")
    if silent:
        raise JobFailed(silent)
    job["stage"] = "Reading the line aloud"
    for v in (want, want2) if reply else (want,):
        if voices.is_mine(v):
            if not voices.voice_info(v):
                raise JobFailed("The voice this line (or its answer) is set to was removed. Choose another voice for it.")
            job["stage"] = f"Reading the line aloud in {voices.name_of(v)}"
    ensure_ollama()
    st = voices.state(block=True)
    if not st["ready"]:
        raise JobFailed(st["why"])
    voice = voices.pick(want)
    split = None
    try:
        length = voices.speak(said, voice, mdir / name)
        if abs(wpitch - 1) > 1e-3:   # a character's own voice, made higher or lower
            voices.pitched(mdir / name, wpitch)
            length = voices.seconds(mdir / name)
        if reply:
            # the answer, read in its own voice and put after the line with a short pause: one sound file, so the
            # movie, the captions and lip sync handle the exchange as they handle one line
            job["stage"] = "Reading the answer aloud"
            part = mdir / (name[:-4] + "_answer.wav")
            voices.speak(answered, voices.pick(want2), part)
            voices.pitched(part, rpitch)
            a, b = voices.load(mdir / name), voices.load(part)
            part.unlink(missing_ok=True)
            if a is None or b is None:
                raise JobFailed("The line and its answer could not be put together.")
            split = round(len(a) / voices.RATE + REPLY_GAP, 2)
            a.extend(array.array("h", bytes(2 * int(REPLY_GAP * voices.RATE))))
            a.extend(b)
            voices.save(a, mdir / name)
            length = len(a) / voices.RATE
    except ValueError as e:
        raise JobFailed(str(e))
    with LOCK:
        p = P.get(job["project"])
        _, s = find_shot(p, job["shot"]) if p else (-1, None)
        if s is None:
            (mdir / name).unlink(missing_ok=True)
            raise JobFailed("The shot was deleted while this was being made.")
        nar = p.setdefault("narrator", {"on": True, "voice": "", "music": "medium"})
        chosen = voice if not nar.get("voice") and not spoken_by else ""
        if chosen:
            nar["voice"] = chosen          # the first line read decides the voice, until another is chosen
        s.setdefault("voices", []).append(name)
        s["voice"] = name
        # what this reading was made from: the words and voices as they were when it began, a voice left to a
        # narrator who had none counted as the one just chosen (or the first line read would count as unread)
        s["voice_print"] = voice_print_of_line(voice_key(want, wpitch) if want else chosen, said,
                                               voice_key(want2, rpitch) if want2 else chosen, answered)
        s["voice_seconds"] = round(length, 2)
        if split:
            s["voice_split"] = split   # where the answer begins, from the start of the line
        else:
            s.pop("voice_split", None)
        save_project(p)


def run_own_job(job):
    """Turn a shot's own recording into the voice chosen for it (the voice maker, voices.convert). The timing of
    the recording is kept, so a clip filmed to the recording fits the new voice as well."""
    with LOCK:
        p = P[job["project"]]
        _, s = find_shot(p, job["shot"])
        if s is None:
            raise JobFailed("The shot was deleted while this was being made.")
        own, target = s.get("own"), s.get("own_as") or ""
        mdir = media_dir(p["id"])
        name = f"{s['id']}_ownvoice_{len(s.get('own_voices', [])) + 1}.wav"
    if not (mdir / own).exists():
        raise JobFailed("Your recording of this shot's line is missing. Record it again.")
    if not target:
        return  # it is played as it was recorded: there is nothing to make
    info = voices.voice_info(target)
    if not info:
        raise JobFailed("The voice your recording is to be turned into was removed. Choose another for it.")
    job["stage"] = f"Turning your line into {info['name']}"
    try:
        length = voices.convert(mdir / own, target, mdir / name)
    except ValueError as e:
        raise JobFailed(str(e))
    with LOCK:
        p = P.get(job["project"])
        _, s = find_shot(p, job["shot"]) if p else (-1, None)
        if s is None:
            (mdir / name).unlink(missing_ok=True)
            raise JobFailed("The shot was deleted while this was being made.")
        s.setdefault("own_voices", []).append(name)
        s["own_voice"], s["own_voice_for"], s["own_voice_seconds"] = name, [own, target], round(length, 2)
        save_project(p)


def run_job(job):
    if job["kind"] == "voice":
        if job.get("if_unread"):
            # Queued because the line was unread. A clip filmed to it since then (lip sync) has read it, and a second
            # reading has other timing: the movie would play that one over a mouth that moves to the first.
            with LOCK:
                p = P[job["project"]]
                _, s = find_shot(p, job["shot"])
                if s is not None and not line_unread(p, s):
                    return
        return run_voice_job(job)
    if job["kind"] == "movie":
        try:
            export_movie(job["project"])
        except ValueError as e:
            raise JobFailed(str(e))
        return
    if job["kind"] == "music":
        with LOCK:
            style = (P[job["project"]].get("music") or {}).get("style")
        if style == "song" and job.get("compose", True):
            job["song"] = True
            return run_song_job(job)
        return run_music_job(job)
    if job["kind"] == "sfx":
        return run_sfx_job(job)
    if job["kind"] == "listen":
        return run_listen_job(job)
    if job["kind"] == "play":
        return play.run_turn(job)
    if job["kind"] == "world":
        return worlds.run(job)
    if job["kind"] == "ugc":
        return ugc.run(job)
    why = why_no("video" if job["kind"] == "video" else "picture")
    if job["kind"] == "video" and not why and engine_for(P.get(job["project"])) == "ltx" and video_engine() != "ltx":
        missing = models.ltx_missing()   # a UGC short films with LTX even when another video model is chosen
        why = ("LTX 2.5 also needs " + ", ".join(missing) + ".") if missing else ""
    if why:  # say it in plain words before the engine answers with a list of file names
        raise JobFailed(why)
    ensure_comfy()
    if job["kind"] == "ref":
        return run_ref_job(job)
    with LOCK:
        p = P[job["project"]]
        i, s = find_shot(p, job["shot"])
        refs = shot_refs(p, s) if job["kind"] == "image" else []
        job["nrefs"] = len(refs)
        text = picture_prompt(p, s, refs) if job["kind"] == "image" else video_prompt(p, s)
        seed = shot_seed(p, s, "images" if job["kind"] == "image" else "videos")
        shape = SHAPES[p.get("shape", "wide")]
        mdir = media_dir(p["id"])
        mdir.mkdir(parents=True, exist_ok=True)
        ref_files = [mdir / c["ref"] for c in refs]
        src_image = None
        steady = s.get("steady", True) is not False
        if job["kind"] == "video":
            job["seconds"], job["start_from"] = int(s.get("seconds", 3)), s.get("start_from", "picture")
            job["fast"] = is_fast(p)
            job["engine"] = engine_for(p)
            job["lips"] = job["engine"] == "ltx" and wants_lips(p, s)
            if job["engine"] == "ltx":  # the look without its "no ..." parts, and the spoken line for lip sync
                text = video_prompt(p, s, lips=job["lips"], engine="ltx")
            src = job["start_from"]
            if src == "picture" and s.get("image"):
                src_image = ("copy", mdir / s["image"])
            elif src == "previous" and i > 0 and p["shots"][i - 1].get("video"):
                src_image = ("frame", mdir / p["shots"][i - 1]["video"], p["shots"][i - 1].get("song_len"))
    prefix = f"storyboard/{job['id']}"
    leftovers = []  # temporary files to remove whatever happens
    input_dir = COMFY_DIR / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    try:
        if job["kind"] == "image":
            w, h = shape["image"]
            ref_names = []
            for n, f in enumerate(ref_files, 1):  # ComfyUI reads pictures from its own input folder
                ref_names.append(f"storyboard_{job['id']}_ref{n}{f.suffix}")
                leftovers.append(input_dir / ref_names[-1])
                shutil.copyfile(f, input_dir / ref_names[-1])
            produced = submit_and_wait(job, qwen_graph(text, w, h, seed, prefix, ref_names))
            leftovers.append(produced)
        else:
            engine = job.get("engine") or "wan"
            w, h = LTX_VIDEO[p.get("shape", "wide")] if engine == "ltx" else shape["video"]
            start_name = None
            if src_image:
                start_name = f"storyboard_{job['id']}_0.png"
                leftovers.append(input_dir / start_name)
                if src_image[0] == "copy":
                    shutil.copyfile(src_image[1], input_dir / start_name)
                else:  # (a shot of a song ends in the movie where its part of the song ends: carry on from there)
                    last_frame(src_image[1], input_dir / start_name, src_image[2])
            parts = split_seconds(job["seconds"])
            lines = []
            if job.get("lips"):  # lip sync: the line is read first (in a second or two) if it is not read as it is now
                with LOCK:
                    p = P[job["project"]]
                    _, s = find_shot(p, job["shot"])
                    # your own recording is filmed to as it is: turned into one of your voices it keeps its timing
                    own = s.get("own") if s and s.get("own") and (mdir / s["own"]).exists() else None
                    fresh = bool(own or s and s.get("voice") and (mdir / s["voice"]).exists()
                                 and s.get("voice_print") == voice_print(p, s))
                if not fresh:
                    run_voice_job(job)
                    job.pop("stage", None)
                    voices.rest()  # a line read in one of your voices: the voice maker makes room for the video model
                with LOCK:
                    _, s = find_shot(P[job["project"]], job["shot"])
                    if s is None:
                        raise JobFailed("The shot was deleted while this was being made.")
                    job["lips_voice"] = own or s["voice"]
                # a shot of a song: its slice of the voice starts with the clip (the movie plays the song itself)
                lines = lips_tracks(mdir / job["lips_voice"], parts, input_dir, f"storyboard_{job['id']}",
                                    lead=0.0 if s.get("song_at") is not None else None)
                leftovers += [input_dir / x for x in lines]
            made = []
            for n, part in enumerate(parts):
                job["part"], job["parts"] = n + 1, len(parts)
                if engine == "ltx":
                    graph = ltx_graph(text, w, h, video_frames(part), seed + n, f"{prefix}_{n}", start_name,
                                      voice=lines[n] if lines else None)
                elif engine == "wan14":
                    graph = wan14_graph(text, w, h, part * WAN14_FPS + 1, seed + n, f"{prefix}_{n}", start_name)
                else:
                    graph = wan_graph(text, w, h, video_frames(part), seed + n, f"{prefix}_{n}", start_name,
                                      fast=bool(job.get("fast")))
                clip = submit_and_wait(job, graph)
                made.append(clip)
                leftovers.append(clip)
                if n + 1 < len(parts):  # the next part picks up where this one ended
                    start_name = f"storyboard_{job['id']}_{n + 1}.png"
                    leftovers.append(input_dir / start_name)
                    last_frame(clip, input_dir / start_name)
            if len(made) == 1:
                produced = made[0]
            else:
                produced = made[0].with_name(f"{job['id']}_joined.mp4")
                leftovers.append(produced)
                join_parts(made, produced)
            if src_image and src_image[0] == "frame":  # a scene carried on from the shot before (scenes.py)
                fixed = produced.with_name(f"{job['id']}_continued.mp4")
                leftovers.append(fixed)
                try:
                    log(f"{job['id']}: continued clip: {scenes.carry_on(produced, fixed, FPS, steady)}")
                except ValueError as e:
                    raise JobFailed(str(e))
                produced = fixed
        with LOCK:
            p = P.get(job["project"])
            _, s = find_shot(p, job["shot"]) if p else (-1, None)
            if s is None:
                raise JobFailed("The shot was deleted while this was being made.")
            key, hist = ("image", "images") if job["kind"] == "image" else ("video", "videos")
            tag = f"_{ENGINE_TAGS.get(job.get('engine') or video_engine(), 'Wan2.2-5B')}" if key == "video" else ""
            name = f"{s['id']}_{key}_{len(s.get(hist, [])) + 1}{tag}{produced.suffix}"
            shutil.move(str(produced), str(mdir / name))
            s.setdefault(hist, []).append(name)
            s[key] = name
            if key == "video" and job.get("lips"):  # the movie plays this line exactly where the mouth expects it
                s["lips_video"], s["lips_voice"] = name, job.get("lips_voice")
            save_project(p)
    finally:
        for f in leftovers:
            f.unlink(missing_ok=True)


def worker():
    while True:
        time.sleep(1.5)
        try:
            if not allowed_to_run():
                continue
            job = next_job()
            if job is None:
                continue
            with LOCK:
                if job["kind"] == "video":
                    job["seconds"], job["start_from"], job["fast"] = job_params(job)
                    job["engine"] = engine_for(P.get(job["project"]))
                job["status"] = "running"
                job["started"] = time.time()
                job["attempts"] = job.get("attempts", 0) + 1
                job.pop("error", None)
                job.pop("cancel", None)
                save_state()
            log("start", job["id"], job_label(job))
            try:
                # the voice maker, if it is up, gives its memory back before a job that loads a model (putting the
                # movie together loads none, so a line made again right after stays quick)
                if job["kind"] not in ("voice", "movie"):
                    voices.rest()
                with HEAVY:
                    run_job(job)
                with LOCK:
                    job["status"] = "done"
                    job["finished"] = time.time()
                    calibrate(job, job["finished"] - job["started"])
                log("done", job["id"], f"{job['finished'] - job['started']:.0f}s")
            except JobCancelled:
                with LOCK:
                    job["status"] = "cancelled"
                    job["finished"] = time.time()
                log("cancelled", job["id"])
            except ComfyDown as e:
                with LOCK:
                    if job["attempts"] < 3:
                        job["status"] = "waiting"  # ComfyUI crashed or was closed: restart it and try again
                        job["note"] = "ComfyUI stopped; trying again."
                    else:
                        job["status"] = "failed"
                        job["error"] = str(e)
                        job["finished"] = time.time()
                log("comfy down during", job["id"], e)
                time.sleep(5)
            except JobFailed as e:
                with LOCK:
                    job["status"] = "failed"
                    job["error"] = str(e)
                    job["finished"] = time.time()
                log("failed", job["id"], e)
            except Exception as e:  # never let one bad job stop the night's work
                with LOCK:
                    job["status"] = "failed"
                    job["error"] = f"Unexpected problem: {e}"
                    job["finished"] = time.time()
                log("error", job["id"], traceback.format_exc())
            finally:
                PROGRESS.pop(job.get("prompt_id"), None)
                job.pop("part", None)
                job.pop("parts", None)
                job.pop("stage", None)
                save_state()
        except Exception:
            log("worker loop error", traceback.format_exc())
            time.sleep(5)


def keep_awake():
    """Hold the computer awake (caffeinate on a Mac, models.awake_command() says what elsewhere) while there is
    work queued and the queue is not paused."""
    while True:
        time.sleep(4)
        try:
            with LOCK:
                work = any(j["status"] in ("waiting", "running") for j in S["jobs"])
                want = work and S["settings"]["mode"] != "paused"
            proc = RUNTIME.get("awake_proc")
            alive = proc is not None and proc.poll() is None
            if want and not alive:
                awake = models.awake_command()
                if awake:
                    RUNTIME["awake_proc"] = subprocess.Popen(awake)
            elif not want and alive:
                models.stop_process(proc, None)
                RUNTIME["awake_proc"] = None
        except Exception:
            log("keep_awake error", traceback.format_exc())


def comfy_watch():
    while True:
        proc = RUNTIME.get("comfy_proc")
        if RUNTIME["comfy"] != "starting":
            RUNTIME["comfy"] = "up" if comfy_up() else "down"
        RUNTIME["comfy_queue"] = comfy_queue() if RUNTIME["comfy"] == "up" else None
        time.sleep(6 if proc is None else 4)


# ---------------------------------------------------------------- views for the page

def job_view(job, now):
    v = {k: job.get(k) for k in ("id", "project", "shot", "cast", "kind", "status", "error", "started", "finished")}
    v["label"] = job_label(job)
    est = estimate_job(job)
    v["estimate"] = round(est)
    if job["status"] == "running":
        elapsed = now - job.get("started", now)
        v["elapsed"] = round(elapsed)
        remaining = max(est - elapsed, 20)
        pr = PROGRESS.get(job.get("prompt_id"))
        frac = min(elapsed / est, 0.97) if est else 0
        phase = ("Joining the clips" if job["kind"] == "movie" else job.get("stage") or "Getting ready"
                 if job["kind"] in ("music", "sfx", "voice", "world", "ugc") else "Getting the model ready")
        part, parts = job.get("part", 1), job.get("parts", 1)
        later = est * (parts - part) / parts  # parts of a long clip that have not started yet
        if pr and pr[1]:
            step, steps, first, last, first_val = pr
            phase = f"Step {step} of {steps}"
            tail = (30 + video_frames(split_seconds(job_params(job)[0])[part - 1]) * 0.8 if job["kind"] == "video" else
                    20 + worlds.FINISH_SECONDS if job["kind"] == "world" else 20)
            if step > first_val and last > first:
                per = (last - first) / (step - first_val)
                remaining = (steps - step) * per + tail + later
            if step >= steps:
                phase = "Finishing up"
                remaining = max(tail - (now - last), 5) + later
            frac = max(0.02, min(0.99, elapsed / (elapsed + remaining)))
        elif job.get("painted_at"):      # a world whose picture is painted: the long part is behind it
            remaining = max(worlds.FINISH_SECONDS - (now - job["painted_at"]), 10)
            frac = min(0.99, elapsed / (elapsed + remaining))
        if parts > 1:
            phase = f"Part {part} of {parts}: {phase[0].lower()}{phase[1:]}"
        v["phase"], v["progress"], v["remaining"] = phase, round(frac, 3), round(remaining)
    b = blocked(job) if job["status"] == "waiting" else None
    if b == "wait":
        v["note"] = "Waits for an earlier job"
    if job["kind"] == "world":   # a click on it in the queue opens the world, not the project
        v["link"] = worlds.link(job)
    if job["kind"] == "ugc":
        v["link"] = ugc.link(job)
    return v


def state_view():
    now = time.time()
    with LOCK:
        jobs = [job_view(j, now) for j in S["jobs"]]
        left = 0.0
        for v in jobs:
            if v["status"] == "running":
                left += v.get("remaining", v["estimate"])
            elif v["status"] == "waiting":
                left += v["estimate"]
        st = S["settings"]
        dt = datetime.now()
        night = {"active": in_night_window(dt, st["night_start"], st["night_end"])}
        if st["mode"] == "night" and not night["active"]:
            nxt = next_window_start(dt, st["night_start"])
            night["starts_in"] = round((nxt - dt).total_seconds())
            start_at = nxt.timestamp()
        else:
            start_at = now
        proc = RUNTIME.get("awake_proc")
        return {
            "now": now, "system": models.SYSTEM, "settings": st, "jobs": jobs, "seconds_left": round(left),
            "finish_at": start_at + left if left else None, "night": night,
            "running": allowed_to_run(), "comfy": RUNTIME["comfy"],
            "comfy_queue": RUNTIME["comfy_queue"],   # {running, waiting, others, others_ended}, None when not read
            "awake": proc is not None and proc.poll() is None,
            "projects": list(P.values()), "shapes": {k: v["label"] for k, v in SHAPES.items()},
            "kinds": KINDS, "seconds_choices": SECONDS_CHOICES,
            "cameras": [[k, v[0]] for k, v in CAMERAS.items()],
            "turbo": turbo_available() and video_engine() == "wan",  # only Wan 5B has a separate fast mode
            "video_engine": video_engine(),  # "ltx" can film a character's line with lip sync
            "kits": models.summary().get("kits", {}),  # which model kits are here (the Models page has the details)
            # music: can it be written here, in which styles, and whose score was changed in the studio since
            "music": dict(zip(("ready", "why"), music.composer_ready()),
                          styles=[[k, music.STYLE_LABEL[k]] for k in MUSIC_STYLES]),
            # the two extras: can a song be made here, can the sounds of the shots be made here
            "songs": models.kit_ready("songs"), "sounds": models.kit_ready("effects"),
            # the narrator: is a voice here and which ones, and how many of each project's lines are read and up to date
            "narrator": voices.state(),
            # words on the movie: can they be drawn here, and the looks, sizes and places to choose from
            "captions": captions.state(),
            "narration": {p["id"]: {"lines": sum(1 for s in p["shots"] if (s.get("caption") or "").strip() and not s.get("own")),
                                    "read": sum(1 for s in p["shots"] if (s.get("caption") or "").strip() and not s.get("own")
                                                and s.get("voice") and s.get("voice_print") == voice_print(p, s)),
                                    "own": sum(1 for s in p["shots"] if s.get("own"))}   # lines in your own recordings
                          for p in P.values()},
            "music_stale": {p["id"]: True for p in P.values()
                            if (p.get("music") or {}).get("current") == "piece" and p["music"].get("print")
                            and music.fingerprint(p["music"].get("piece") or "") not in ("", p["music"]["print"])},
            # character pictures: is the add-on installed, and how many each shot's picture will use
            "refs": refs_available(),
            "ref_counts": {p["id"]: {s["id"]: refs_expected(p, s) for s in p["shots"]} for p in P.values()},
            "ref_todo": {p["id"]: len(refs_to_make(p)) for p in P.values()},
            "ollama": RUNTIME["ollama"], "text_models": RUNTIME["text_models"], "text_model": default_text_model(),
            "estimates": {k: {"image": round(estimate("image", k)),
                              "image_refs": [round(estimate("image", k, refs=n)) for n in range(MAX_REFS + 1)],
                              "ref": round(estimate("image", "square")),
                              "video": {str(n): round(estimate("video", k, n)) for n in SECONDS_CHOICES},
                              "video_fast": {str(n): round(estimate("video", k, n, True)) for n in SECONDS_CHOICES}}
                          for k in SHAPES},
        }


# ---------------------------------------------------------------- exports

def show_in_folder(path, select=False):
    """Open a folder in Finder (File Explorer on Windows); with select, open the folder a file is in and mark the file."""
    path = Path(path)
    try:
        if models.WINDOWS:
            if select:
                subprocess.Popen(f'explorer /select,"{path}"')
            else:
                os.startfile(str(path))  # noqa: only exists on Windows
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(path)] if select else ["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path.parent if select else path)])
    except OSError as e:
        log("could not show", path, "in the file manager:", e)


def safe_name(name):
    return re.sub(r"[^A-Za-z0-9 _-]+", "", name).strip().replace(" ", "_")[:60] or "project"


def clip_size(path):
    """(width, height) of a video file, or None if it cannot be read."""
    r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0:s=x", str(path)], capture_output=True, text=True)
    try:
        w, h = r.stdout.strip().split("x")[:2]
        return int(w), int(h)
    except ValueError:
        return None


def media_seconds(path):
    """How long a video or audio file lasts, in seconds (0 if it cannot be read)."""
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def export_movie(pid):
    with LOCK:
        p = P[pid]
        mdir = media_dir(pid)
        used = [s for s in p["shots"] if s.get("video") and (mdir / s["video"]).exists()]
        clips = [mdir / s["video"] for s in used]
        audio = mdir / p["soundtrack"] if p.get("soundtrack") else None
        mm = p.get("music") or {}
        # the music itself, without its ring-out (a piece from the studio or a song: both are made to the movie's length)
        music_len = mm.get("seconds") if mm.get("current") in ("piece", "song") else None
        sounds = dict(p.get("sounds") or {})
        sfx = [mdir / s["sfx"] if sounds.get("on") and s.get("sfx") and (mdir / s["sfx"]).exists() else None for s in used]
        narrator = dict(p.get("narrator") or {})
        # what is said over each shot, and how long: its own recording, or its line read aloud (heard)
        # (a shot of a song of your own says nothing of its own: the song plays under the whole movie)
        spoken_lines = [heard(p, s, mdir) if s.get("song_at") is None else (None, None) for s in used]
        # a shot of a song is cut to its part of the song, to the frame; any other shot is as long as its clip
        cut = [s.get("song_len") for s in used]
        said = [f for f, _ in spoken_lines]
        # a line whose clip was filmed to it (lip sync) starts exactly where the mouth expects it
        pinned = [bool(v) and s.get("lips_video") == s.get("video") for s, v in zip(used, said)]
        caps, shape = captions.settings(p), p.get("shape", "wide")
        lines = [{"caption": s.get("caption") or "", "title": s.get("title") or "", "reply": reply_of(s),
                  "split": s.get("voice_split") if v and v.name == s.get("voice") else None,
                  "voice": (float(sec or 0) or None) if v else None} for s, (v, sec) in zip(used, spoken_lines)]
    if not clips:
        raise ValueError("There are no finished videos to join yet.")
    out_dir = PROJECTS / pid / "exports"
    out_dir.mkdir(exist_ok=True)
    # the movie's name says which video model(s) filmed its clips, e.g. Anime_Claus_LTX-2.5_20261126_101500.mp4
    tags = list(dict.fromkeys(t for t in (clip_model(c.name) for c in clips) if t))
    label = "_" + "+".join(tags) if tags else ""
    out = out_dir / f"{safe_name(p['name'])}{label}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.mp4"
    audio = audio if audio and audio.exists() else None
    picture = out.with_name(out.stem + "_picture.mp4") if audio or any(sfx) or any(said) else out
    listing = out_dir / "_join.txt"
    # (forward slashes in the names: ffmpeg takes those on every system, and a backslash means something in this list)
    listing.write_text("".join("file '" + c.as_posix().replace("'", "'\\''") + "'\n" for c in clips))
    lengths = [x or media_seconds(c) for c, x in zip(clips, cut)]
    # Words on the picture: the narration lines as captions (when the project's Captions switch is on) and the
    # titles of the shots. They are drawn as see-through pictures (captions.py) and laid over the movie in the
    # same pass that joins it, so the picture is still encoded only once.
    words, work = [], out_dir / ("_words_" + out.stem)
    if (caps["on"] and any(x["caption"].strip() for x in lines)) or any(x["title"].strip() for x in lines):
        try:
            at = 0.0
            for x, d in zip(lines, lengths):
                x["begin"], x["seconds"] = at, d
                at += x["seconds"]
            size = scenes.video_size(clips[0]) or SHAPES[shape if shape in SHAPES else "wide"]["video"]
            words = captions.render(captions.events(lines, caps, size, at), caps, size, work)
        except Exception as e:  # the movie is still joined, without its words
            log(f"captions: they could not be drawn ({e})")
            words = []
    sizes = [clip_size(c) for c in clips]
    if (len(set(sizes)) > 1 or any(cut)) and sizes[0]:
        # Clips filmed by different video models differ in size: bring every one to the size of the first,
        # join them in the filter, then lay the words over the joined picture. (Here too the shots of a song are
        # cut to their part of it, to the frame.)
        w, h = sizes[0]
        cmd = [FFMPEG, "-y", "-v", "error"]
        for c in clips:
            cmd += ["-i", str(c)]
        chain = "".join(f"[{n}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps={FPS},"
                        + (f"trim=end_frame={round(cut[n] * FPS)}," if cut[n] else "") + f"setpts=PTS-STARTPTS[v{n}];" for n in range(len(clips)))
        chain += "".join(f"[v{n}]" for n in range(len(clips))) + f"concat=n={len(clips)}:v=1:a=0[joined]"
        extra, over, last = captions.overlay(words, len(clips), FPS, source="[joined]") if words else ([], "", "[joined]")
        r = subprocess.run(cmd + extra + ["-filter_complex", chain + (";" + over if over else ""), "-map", last, "-an",
                                          "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS), "-crf", "17",
                                          "-movflags", "+faststart", str(picture)], capture_output=True, text=True)
    else:
        extra, chain, last = captions.overlay(words, 1, FPS) if words else ([], "", "")
        r = subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing)] + extra
                           + (["-filter_complex", chain, "-map", last] if words else [])
                           + ["-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(FPS), "-crf", "17", "-movflags", "+faststart",
                              str(picture)], capture_output=True, text=True)
    listing.unlink(missing_ok=True)
    shutil.rmtree(work, ignore_errors=True)
    if r.returncode != 0 or not picture.exists():
        raise ValueError("Joining the videos failed: " + r.stderr[-300:])
    spoken_words = [e for e in words if e["kind"] == "caption"]
    if spoken_words:  # the captions once more as a file, for sites that take them separately
        out.with_suffix(".srt").write_text(captions.srt(spoken_words), encoding="utf-8")
    spoken = None
    if audio or any(sfx) or any(said):
        length = media_seconds(picture)
        cmd, chains, tracks = [FFMPEG, "-y", "-v", "error", "-i", str(picture)], [], []
        stereo = "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo"
        under = ""   # while the narrator speaks, the music and the sounds of the shots are turned down (voices.dip)
        if any(said):
            # The narration: every line starts just after its own shot begins, on one track as long as the movie.
            begins, at = [], 0.0
            for d in lengths:
                begins.append(at)
                at += d
            spoken = out.with_name(out.stem + "_narration.wav")
            spans = voices.track(list(zip(begins, said, pinned)), length, spoken)
            if spans:
                under = ",volume='" + voices.dip(spans, VOICE_DIPS.get(narrator.get("music"), VOICE_DIPS["medium"])) + "':eval=frame"
            else:
                spoken.unlink(missing_ok=True)
                spoken = None
        if audio:
            # The music runs under the whole picture and never changes its length: silence is added if the music is
            # shorter, and it fades out with the last shot if it is longer.
            runs_on = media_seconds(audio) > length + 5 or (music_len or length) > length + 0.75
            fade = min(2.5 if runs_on else 1.2, length / 3)
            cmd += ["-i", str(audio)]
            chains.append(f"[1:a]{stereo},apad,afade=t=out:st={max(0.0, length - fade):.3f}:d={fade:.3f}{under}[music]")
            tracks.append("[music]")
        if any(sfx):
            # The sounds of the shots: each one starts with its own shot and is faded at both ends.
            louder = 20 * math.log10(SOUND_LEVELS.get(sounds.get("level"), SOUND_LEVELS["medium"]) / SOUND_LEVELS["medium"])
            at, beds = 0.0, []
            for d, f in zip(lengths, sfx):
                if f:
                    n, fade = (len(cmd) - 4) // 2, min(0.3, d / 4)  # the number of this input: the picture is 0
                    cmd += ["-i", str(f)]
                    chains.append(f"[{n}:a]{stereo},atrim=0:{d:.3f},afade=t=in:d=0.08,afade=t=out:st={max(0.0, d - fade):.3f}:d={fade:.3f},"
                                  f"adelay={int(at * 1000)}:all=1,volume={louder:.1f}dB[s{n}]")
                    beds.append(f"[s{n}]")
                at += d
            chains.append("".join(beds) + (f"amix=inputs={len(beds)}:normalize=0," if len(beds) > 1 else "") + "apad" + under + "[sounds]")
            tracks.append("[sounds]")
        if spoken:
            n = (len(cmd) - 4) // 2
            cmd += ["-i", str(spoken)]
            # (a little above the level the lines are kept at: the limiter at the end catches the few peaks this lifts too far)
            chains.append(f"[{n}:a]{stereo},volume=2.5dB,apad[voice]")
            tracks.append("[voice]")
        chains.append("".join(tracks) + (f"amix=inputs={len(tracks)}:normalize=0," if len(tracks) > 1 else "")
                      + "alimiter=limit=0.95:level=false[out]")
        cmd += ["-filter_complex", ";".join(chains), "-map", "0:v:0", "-map", "[out]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-t", f"{length:.3f}", "-movflags", "+faststart", str(out)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        picture.unlink(missing_ok=True)
        if spoken:
            spoken.unlink(missing_ok=True)
        if r.returncode != 0 or not out.exists():
            raise ValueError("Putting the sound under the movie failed: " + r.stderr[-300:])
    with LOCK:
        p = P.get(pid)
        if p:
            p["movie"] = out.name
            save_project(p)
    return out


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def export_book(pid):
    with LOCK:
        p = json.loads(json.dumps(P[pid]))
        mdir = media_dir(pid)
    pages = [s for s in p["shots"] if s.get("image") and (mdir / s["image"]).exists()]
    if not pages:
        raise ValueError("There are no finished pictures to put in a book yet.")
    out_dir = PROJECTS / pid / "exports" / f"{safe_name(p['name'])}_book"
    out_dir.mkdir(parents=True, exist_ok=True)
    body = []
    for n, s in enumerate(pages, 1):
        jpg = f"page_{n:02d}.jpg"
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(mdir / s["image"]), "-q:v", "2", str(out_dir / jpg)],
                       capture_output=True)
        words = esc(s.get("caption") or "").replace("\n", "<br>")
        body.append(f'<section><img src="{jpg}" alt="">' + (f"<p>{words}</p>" if words else "") + "</section>")
    html = ("<!doctype html><html lang=en><meta charset=utf-8><title>" + esc(p["name"]) + "</title><style>"
            "body{margin:0;font:20px/1.6 Georgia,serif;color:#222;background:#fbf8f1}"
            "h1{text-align:center;font-size:44px;margin:14vh 8vw}"
            "section{max-width:900px;margin:0 auto;padding:40px 24px;page-break-after:always;break-after:page}"
            "img{width:100%;border-radius:10px;display:block}p{margin:22px 6px 0}"
            "@media print{body{background:#fff}}</style><h1>" + esc(p["name"]) + "</h1>" + "".join(body) + "</html>")
    (out_dir / "index.html").write_text(html)
    return out_dir / "index.html"


# ---------------------------------------------------------------- web server

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200, raw=None):
        body = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def fail(self, msg, code=400):
        self.send_json({"error": msg}, code)

    def host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def send_file(self, path, download=False):
        if not path.is_file():
            return self.fail("Not found", 404)
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        start, end = 0, size - 1
        rng = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range") or "")
        if rng and (rng.group(1) or rng.group(2)):
            if rng.group(1):
                start = int(rng.group(1))
                end = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
            else:
                start = max(size - int(rng.group(2)), 0)
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "max-age=3600" if self.path.startswith(("/media/", "/movie/")) else "no-store")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except ConnectionError:  # the browser went away (broken pipe, reset; on Windows: aborted)
            pass

    def do_GET(self):
        if not self.host_ok():
            return self.fail("Forbidden", 403)
        # Another web site may link here, but it may not fetch things in the background: some GETs do work
        # (an instrument is downloaded the first time it is asked for, a piece is turned into audio).
        if self.headers.get("Sec-Fetch-Site") == "cross-site" and self.headers.get("Sec-Fetch-Mode") != "navigate":
            return self.fail("Forbidden", 403)
        path = unquote(urlparse(self.path).path)
        if path == "/music" or path.startswith("/music/"):
            return music.handle_get(self, path, parse_qs(urlparse(self.path).query))
        if path == "/models" or path.startswith("/models/"):
            if models.handle_get(self, path, parse_qs(urlparse(self.path).query)):
                return
            return self.fail("Not found", 404)
        if path in ("/", "/index.html"):
            return self.send_file(HERE / "index.html")
        if path in ("/characters", "/characters/"):
            return self.send_file(HERE / "characters.html")
        if path == "/api/gallery":
            return self.send_json(GALLERY.view())
        if path == "/api/state":
            with LOCK:
                body = json.dumps(state_view()).encode()
            return self.send_json(None, raw=body)
        if path == "/api/voice/sample":  # one sentence in a voice, to listen to before choosing it
            q = parse_qs(urlparse(self.path).query)
            return self.voice_sample(q.get("voice", [""])[0], q.get("pitch", ["1"])[0])
        m = re.match(r"^/api/voices/(v[0-9a-f]{8})/sample\.wav$", path)
        if m:  # the recording one of your own voices was made from
            return self.voice_sample(voices.MINE_TAG + m.group(1))
        m = re.match(r"^/api/project/([A-Za-z0-9]+)/shot/([A-Za-z0-9]+)/(words|start)\.jpg$", path)
        if m and m.group(1) in P:
            return self.shot_picture(*m.groups())
        m = re.match(r"^/(media|movie)/([A-Za-z0-9]+)/([A-Za-z0-9_.\-]+)$", path)
        if m and m.group(2) in P:
            folder = media_dir(m.group(2)) if m.group(1) == "media" else PROJECTS / m.group(2) / "exports"
            return self.send_file(folder / m.group(3))
        if path.startswith("/play/") and play.handle_get(self, path, parse_qs(urlparse(self.path).query)):
            return
        if path.startswith("/worlds") and worlds.handle_get(self, path, parse_qs(urlparse(self.path).query)):
            return
        if path.startswith(("/ugc", "/api/ugc")) and ugc.handle_get(self, path, parse_qs(urlparse(self.path).query)):
            return
        self.fail("Not found", 404)

    def voice_sample(self, voice, pitch=1.0):
        pitch = voices.clean_pitch(pitch)
        if voices.is_mine(voice):  # one of your own voices: the recording it was made from (nothing is made to listen)
            f = voices.sample_file(voice)
            if not f or not f.exists():
                return self.fail("That voice of yours is not on this computer.", 404)
            return self.send_file(self.pitched_sample(voice, f, pitch))
        st = voices.state(block=True)
        if not st["ready"] or voice not in st["voices"]:
            return self.fail(st["why"] or "That voice is not on this computer.", 404)
        f = DATA / "voices" / (re.sub(r"[^A-Za-z0-9]+", "_", voice) + ".wav")   # kept: the same sentence next time
        if not f.exists():
            who = "the voice this model was made with" if voice == "default" else voice
            try:
                voices.speak(f"This is {who}. I can read your movie's narration aloud.", voice, f)
            except ValueError as e:
                return self.fail(str(e), 500)
        try:
            return self.send_file(self.pitched_sample(voice, f, pitch))
        except ValueError as e:
            return self.fail(str(e), 500)

    def pitched_sample(self, voice, f, pitch):
        """The sample `f` made higher or lower, as a character's own voice sounds (kept for next time)."""
        if abs(pitch - 1) < 1e-3:
            return f
        out = DATA / "voices" / "pitched" / f"{re.sub(r'[^A-Za-z0-9]+', '_', voice)}_{round(pitch * 100)}.wav"
        if not out.exists() or out.stat().st_mtime < f.stat().st_mtime:
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_name(out.stem + "_new" + f.suffix)
            shutil.copyfile(f, tmp)
            try:
                voices.pitched(tmp, pitch)
                os.replace(tmp, out)
            finally:
                tmp.unlink(missing_ok=True)
        return out

    def shot_picture(self, pid, sid, what):
        """start.jpg: the frame a shot starts from when it carries on from the shot before it.
        words.jpg: the shot's picture with its caption and its title on it, as they will look in the movie."""
        with LOCK:
            p = P.get(pid)
            i, s = find_shot(p, sid) if p else (-1, None)
            if s is None:
                return self.fail("Not found", 404)
            mdir = media_dir(pid)
            prev = p["shots"][i - 1] if i > 0 else None
            before = mdir / prev["video"] if prev and prev.get("video") and s.get("start_from") == "previous" else None
            own = mdir / s["image"] if s.get("image") else None
            caps, shape = captions.settings(p), p.get("shape", "wide")
            caption, title = s.get("caption") or "", s.get("title") or ""
        start = None
        if before is not None and before.exists():
            start = before.with_name(before.stem + "_last.jpg")  # kept: the same frame next time
            if not start.exists():
                try:
                    last_frame(before, start)
                except JobFailed:
                    start = None
        if what == "start":
            return self.send_file(start) if start else self.fail("Not found", 404)
        try:
            data = captions.preview(start or own, caption, title, caps, SHAPES[shape if shape in SHAPES else "wide"]["video"])
        except Exception as e:
            return self.fail("The words could not be drawn: " + str(e)[:200], 500)
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def do_POST(self):
        if not self.host_ok() or self.headers.get("X-Storyboard") != "1":
            self.read_body()
            return self.fail("Forbidden", 403)
        path = unquote(urlparse(self.path).path)
        raw = self.read_body()
        if path.startswith("/music/"):
            return music.handle_post(self, path, raw)
        try:
            if path.startswith("/api/gallery/"):
                return self.send_json(GALLERY.handle_post(path, json.loads(raw.decode() or "{}") if raw else {}))
            if path.startswith("/models/api/"):
                return self.send_json(models.handle_post(self, path, json.loads(raw.decode() or "{}") if raw else {}))
            if path.startswith("/api/play/"):
                return self.send_json(play.handle_post(self, path, json.loads(raw.decode() or "{}") if raw else {}))
            if path.startswith("/api/worlds/"):
                return self.send_json(worlds.handle_post(self, path, json.loads(raw.decode() or "{}") if raw else {}))
            if path == "/api/ugc/product":   # a photo of a real product (the body is the file)
                return self.send_json(ugc.add_product(self, raw))
            if path.startswith("/api/ugc/"):
                return self.send_json(ugc.handle_post(self, path, json.loads(raw.decode() or "{}") if raw else {}))
            if re.match(r"^/api/project/[A-Za-z0-9]+/soundtrack$", path):
                return self.send_json(self.soundtrack(path.split("/")[3], raw))
            m = re.match(r"^/api/project/([A-Za-z0-9]+)/song$", path)
            if m:  # your song or voiceover, to be listened to and cut into shots (a music video or a commercial)
                if m.group(1) not in P:
                    raise ValueError("That project no longer exists.")
                return self.send_json(song_upload(m.group(1), raw, unquote(self.headers.get("X-Filename") or ""),
                                                  begin=self.headers.get("X-Begin") == "1",
                                                  language=(self.headers.get("X-Language") or "").strip().lower() or None))
            m = re.match(r"^/api/project/([A-Za-z0-9]+)/cast/([A-Za-z0-9]+)/picture$", path)
            if m:
                return self.send_json(self.cast_picture(m.group(1), m.group(2), raw))
            m = re.match(r"^/api/project/([A-Za-z0-9]+)/shot/([A-Za-z0-9]+)/own$", path)
            if m:
                return self.send_json(self.own_line(m.group(1), m.group(2), raw))
            if path == "/api/voices/make":
                return self.send_json(self.make_voice(raw))
            body = json.loads(raw.decode() or "{}") if raw else {}
            self.send_json(self.route(path, body))
        except (ValueError, KeyError) as e:
            self.fail(str(e) or "That did not work.")
        except Exception as e:
            log("request error", path, traceback.format_exc())
            self.fail(f"Something went wrong: {e}", 500)

    def soundtrack(self, pid, raw):
        ext = Path(self.headers.get("X-Filename") or "").suffix.lower()
        if ext not in AUDIO_EXT:
            raise ValueError("Use a music file: " + ", ".join(AUDIO_EXT))
        if not raw:
            raise ValueError("That file was empty.")
        with LOCK:
            p = P[pid]
            name = f"soundtrack_{int(time.time())}{ext}"
            (media_dir(pid) / name).write_bytes(raw)
            p["soundtrack"] = name
            p.setdefault("music", {})["current"] = "file"
            p["soundtrack_name"] = Path(unquote(self.headers.get("X-Filename"))).name[:80]
            save_project(p)
        return {"ok": True}

    def upload_name(self):
        """The name of a file sent from the page ("" for a recording made on the page), and an ending to keep it under."""
        name = "" if self.headers.get("X-Recorded") == "1" else Path(unquote(self.headers.get("X-Filename") or "")).name[:80]
        ext = Path(unquote(self.headers.get("X-Filename") or "")).suffix.lower()
        return name, ext if re.match(r"^\.[a-z0-9]{1,5}$", ext) else ".audio"

    def own_line(self, pid, sid, raw):
        """A shot's spoken line in your own recording: recorded on the page, or a sound file dropped on the shot. The
        movie plays it as it is (or turned into one of your voices), and lip sync films the mouth to it."""
        name, ext = self.upload_name()
        if not raw:
            raise ValueError("That recording was empty.")
        if len(raw) > 200_000_000:
            raise ValueError("That file is too big (over 200 MB). A spoken line needs only a few seconds.")
        with LOCK:
            p = P.get(pid)
            _, s = find_shot(p, sid) if p else (-1, None)
            if s is None:
                raise ValueError("That shot no longer exists.")
            mdir = media_dir(pid)
            mdir.mkdir(parents=True, exist_ok=True)
            out = mdir / f"{sid}_own_{len(s.get('owns', [])) + 1}_{new_id('r')[-4:]}.wav"
        tmp = DATA / f"_upload_{new_id('u')}{ext}"
        try:
            tmp.write_bytes(raw)
            seconds = voices.prepare(tmp, out, longest=OWN_MAX)
        finally:
            tmp.unlink(missing_ok=True)
        with LOCK:
            p = P.get(pid)
            _, s = find_shot(p, sid) if p else (-1, None)
            if s is None:
                out.unlink(missing_ok=True)
                raise ValueError("That shot no longer exists.")
            s.setdefault("owns", []).append(out.name)
            s.update(own=out.name, own_seconds=round(seconds, 2), own_from=name)
            queued = 0
            if s.get("own_as") and voices.maker_state()["ready"] and not pending(pid, sid, "voice"):
                add_job(pid, sid, "voice")  # turned into the voice chosen for it, as the last one was
                queued = 1
            requeue_movie(pid)
            save_project(p)
            save_state()
        return {"ok": True, "seconds": round(seconds, 2), "added": queued}

    def make_voice(self, raw):
        """One of your own voices, made from 10 to 30 seconds of someone speaking (yourself, or someone who said yes)."""
        if self.headers.get("X-Consent") != "yes":
            raise ValueError("Tick the box first: a voice may only be made from your own voice, or from the voice "
                             "of someone who said yes.")
        name, ext = self.upload_name()
        if not raw:
            raise ValueError("That recording was empty.")
        if len(raw) > 200_000_000:
            raise ValueError("That file is too big (over 200 MB). Ten to thirty seconds of voice is enough.")
        tmp = DATA / f"_upload_{new_id('u')}{ext}"
        try:
            tmp.write_bytes(raw)
            return voices.make_voice(unquote(self.headers.get("X-Voice-Name") or ""), tmp, origin=name)
        finally:
            tmp.unlink(missing_ok=True)

    def cast_picture(self, pid, cid, raw):
        """Use the person's own picture as a character's reference picture."""
        ext = Path(unquote(self.headers.get("X-Filename") or "")).suffix.lower()
        if ext not in IMAGE_EXT:
            raise ValueError("Use a picture file: PNG, JPEG, WebP or HEIC.")
        if not raw:
            raise ValueError("That file was empty.")
        if len(raw) > 60_000_000:
            raise ValueError("That picture is too big (over 60 MB).")
        with LOCK:
            if find_cast(P[pid], cid) is None:
                raise ValueError("That character no longer exists.")
        tmp_in = DATA / f"_upload_{new_id('u')}{ext}"
        tmp_out = tmp_in.with_name(tmp_in.stem + "_out.png")
        try:
            tmp_in.write_bytes(raw)
            to_png(tmp_in, tmp_out)
            with LOCK:
                p = P.get(pid)
                c = find_cast(p, cid)
                if c is None:
                    raise ValueError("That character no longer exists.")
                set_ref(p, c, tmp_out, own=True)
        finally:
            tmp_in.unlink(missing_ok=True)
            tmp_out.unlink(missing_ok=True)
        return {"ok": True}

    def route(self, path, b):
        parts = [x for x in path.split("/") if x]
        if len(parts) < 2 or parts[0] != "api":
            raise ValueError("Unknown request")
        what = parts[1]
        with LOCK:
            if what == "settings":
                st = S["settings"]
                if b.get("mode") in ("now", "night", "paused"):
                    st["mode"] = b["mode"]
                for k in ("night_start", "night_end"):
                    if re.match(r"^\d{1,2}:\d{2}$", str(b.get(k, ""))):
                        st[k] = b[k]
                if "text_model" in b:
                    st["text_model"] = str(b["text_model"])[:200]
                save_state()
                return {"ok": True}

            if what == "voices" and len(parts) >= 3:  # one of your own voices: rename it, pick its reader, put it away
                voice = voices.MINE_TAG + parts[2]
                if not voices.voice_info(voice):
                    raise ValueError("That voice of yours is not on this computer.")
                if parts[3:] == ["remove"]:
                    voices.remove_voice(voice)
                    return {"ok": True}
                if parts[3:]:
                    raise ValueError("Unknown request")
                return voices.change_voice(voice, name=b.get("name"), reader=b.get("reader"))

            if what == "idea":  # prompt to movie: make a project and let the writing model fill it in
                idea = str(b.get("idea") or "").strip()[:4000]
                if not idea and not b.get("from_song"):  # (a song's own words can be the whole idea)
                    raise ValueError("Say what the movie is about first.")
                kind = b.get("kind") if b.get("kind") in KINDS else "movie"
                shape = b.get("shape") if b.get("shape") in SHAPES else "wide"
                shot_seconds = int(b.get("shot_seconds") or 5)
                if shot_seconds not in SECONDS_CHOICES:
                    shot_seconds = 5
                total = max(shot_seconds, min(600, int(b.get("seconds") or 30)))
                if b.get("begin"):  # say now what is missing, not after the script has been written
                    need_models("picture", "video")
                p = new_project(" ".join(idea.split()[:6])[:60] or ("New music video" if kind == "music" else "New movie"), kind, shape)
                p["idea"], p["make_videos"] = idea, True
                style = b.get("music") if b.get("music") in MUSIC_STYLES else ""
                p["music"] = {"on": bool(style), "style": style or "film", "note": ""}
                P[p["id"]] = p
                if b.get("from_song"):  # the page sends the song next (/song): the shots are cut to it, then written
                    p["music"]["on"] = True
                    if b.get("model"):
                        S["settings"]["text_model"] = str(b["model"])[:200]
                    save_project(p)
                    return {"id": p["id"], "shots": 0}
                save_project(p)
                n = start_script(p["id"], str(b.get("model") or ""), total, shot_seconds, bool(b.get("begin")))
                return {"id": p["id"], "shots": n}

            if what == "projects":  # create
                name = str(b.get("name") or "").strip()[:80] or "Untitled"
                kind = b.get("kind") if b.get("kind") in KINDS else "other"
                shape = b.get("shape") if b.get("shape") in SHAPES else "wide"
                p = new_project(name, kind, shape)
                p["shots"] = [new_shot(p) for _ in range(3)]
                P[p["id"]] = p
                save_project(p)
                return {"id": p["id"]}

            if what == "project":
                p = P[parts[2]]
                pid = p["id"]
                rest = parts[3:]
                if not rest:  # update project fields
                    if "name" in b:
                        p["name"] = str(b["name"]).strip()[:80] or p["name"]
                    if "style" in b:
                        p["style"] = str(b["style"])[:1000]
                    if b.get("shape") in SHAPES:
                        p["shape"] = b["shape"]
                    if "make_videos" in b:
                        p["make_videos"] = bool(b["make_videos"])
                    if b.get("speed") in ("fast", "best"):
                        p["speed"] = b["speed"]
                    if "idea" in b:
                        p["idea"] = str(b["idea"])[:4000]
                    if isinstance(b.get("cast"), list):
                        merge_cast(p, b["cast"])
                    if "refs" in b:
                        p["refs"] = bool(b["refs"])
                    if isinstance(b.get("say"), dict):  # words the voices read differently from how they are written
                        p["say"] = {clean(k, 60): clean(v, 120) for k, v in list(b["say"].items())[:50]
                                    if clean(k, 60) and clean(v, 120)}
                    if isinstance(b.get("music"), dict):
                        mm = p.setdefault("music", {})
                        if "on" in b["music"]:
                            mm["on"] = bool(b["music"]["on"])
                        if b["music"].get("style") in MUSIC_STYLES:
                            mm["style"] = b["music"]["style"]
                        if "note" in b["music"]:
                            mm["note"] = str(b["music"]["note"])[:300]
                    if isinstance(b.get("sounds"), dict):  # the sounds of the shots, under the music
                        so = p.setdefault("sounds", {"on": False, "level": "medium"})
                        if "on" in b["sounds"]:
                            so["on"] = bool(b["sounds"]["on"])
                        if b["sounds"].get("level") in SOUND_LEVELS:
                            so["level"] = b["sounds"]["level"]
                    if isinstance(b.get("narrator"), dict):  # the narration lines read aloud over the movie
                        nar = p.setdefault("narrator", {"on": False, "voice": "", "music": "medium"})
                        if "on" in b["narrator"]:
                            nar["on"] = bool(b["narrator"]["on"])
                        if "voice" in b["narrator"]:
                            check_voice_choice(clean(b["narrator"]["voice"], 60))
                            nar["voice"] = clean(b["narrator"]["voice"], 60)
                        if b["narrator"].get("music") in VOICE_DIPS:
                            nar["music"] = b["narrator"]["music"]
                    if isinstance(b.get("captions"), dict):  # the narration lines shown on the movie
                        was = captions.settings(p)
                        p["captions"] = captions.settings({"captions": {**was, **b["captions"]}})
                        if p["captions"] != was and p.get("movie") and (was["on"] or p["captions"]["on"]):
                            requeue_movie(pid)  # the finished movie is put together again, with or without them
                            save_state()
                    save_project(p)
                    return {"ok": True}
                if rest == ["captions", "make"]:  # put the movie together again now, with its words on it
                    if not any(s.get("video") for s in p["shots"]):
                        raise ValueError("There are no finished videos to join yet.")
                    requeue_movie(pid)
                    save_state()
                    return {"ok": True}
                if len(rest) == 3 and rest[0] == "cast":  # a character's reference picture
                    c = find_cast(p, rest[1])
                    if c is None:
                        raise ValueError("That character no longer exists.")
                    if rest[2] == "make":
                        need_models("picture")
                        if not refs_available():
                            raise ValueError(NO_REFS)
                        if not can_draw(c):
                            raise ValueError("Give this character a name and a description first.")
                        if not pending_ref(pid, c["id"]):
                            add_job(pid, None, "ref", cast=c["id"])
                            save_state()
                        return {"ok": True}
                    if rest[2] == "remove_picture":
                        c["ref"], c["ref_own"] = None, False
                        save_project(p)
                        return {"ok": True}
                    if rest[2] == "voice":  # the character's own voice and pitch: lines "Spoken by" them use it
                        if "voice" in b:
                            v = clean(b.get("voice"), 60)
                            if v:
                                check_voice_choice(v)
                            c["voice"] = v
                        if "pitch" in b:
                            c["pitch"] = voices.clean_pitch(b.get("pitch"))
                        save_project(p)
                        return {"ok": True}
                    if rest[2] == "pick":  # flip between the versions of the picture
                        lst = [f for f in c.get("refs", []) if (media_dir(pid) / f).exists()]
                        if lst:
                            cur = lst.index(c["ref"]) if c.get("ref") in lst else len(lst) - 1
                            c["ref"] = lst[(cur + int(b.get("dir", 1))) % len(lst)]
                            save_project(p)
                        return {"ok": True}
                    raise ValueError("Unknown request")
                if rest == ["delete"]:
                    for j in S["jobs"]:
                        if j["project"] == pid and j["status"] in ("waiting", "running"):
                            j["cancel"] = True
                            if j["status"] == "waiting":
                                j["status"] = "cancelled"
                    S["jobs"] = [j for j in S["jobs"] if j["project"] != pid or j["status"] == "running"]
                    dest = TRASH / f"{pid}_{int(time.time())}"
                    shutil.move(str(PROJECTS / pid), str(dest))
                    del P[pid]
                    save_state()
                    return {"ok": True}
                if rest == ["make_all"]:
                    return {"added": queue_everything(pid)}
                if rest == ["begin"]:
                    return {"added": begin_project(pid)}
                if rest == ["remake"]:
                    return remake_project(pid, preview=bool(b.get("preview")))
                if rest == ["rewrite"]:
                    if p.get("writing"):
                        raise ValueError("The script is already being written.")
                    if not (p.get("idea") or "").strip():
                        raise ValueError("Write the idea for this project first.")
                    if any(j["project"] == pid and j["status"] in ("waiting", "running") for j in S["jobs"]):
                        raise ValueError("This project has work in the queue. Remove it or let it finish first.")
                    shot_seconds = int(b.get("shot_seconds") or p.get("shot_seconds") or 5)
                    total = int(b.get("seconds") or p.get("length") or max(len(p["shots"]), 1) * shot_seconds)
                    n = start_script(pid, str(b.get("model") or ""), total, shot_seconds, False)
                    return {"shots": n}
                if rest == ["add_shot"]:
                    s = new_shot(p)
                    if p["shots"]:
                        s["seconds"] = p["shots"][-1].get("seconds", 3)
                    i, _ = find_shot(p, b.get("after"))
                    p["shots"].insert(i + 1 if i >= 0 else len(p["shots"]), s)
                    save_project(p)
                    return {"id": s["id"]}
                if rest == ["remove_soundtrack"]:
                    p.pop("soundtrack", None)
                    p.pop("soundtrack_name", None)
                    p.setdefault("music", {})["current"] = None
                    save_project(p)
                    return {"ok": True}
                if rest == ["music", "make"]:  # have the music written now
                    if p.get("writing"):
                        raise ValueError("The script is still being written. Try again when it is done.")
                    if pending(pid, None, "music"):
                        raise ValueError("The music is already in the queue.")
                    if not any((s.get("text") or "").strip() for s in p["shots"]):
                        raise ValueError("Write the shots first: the music is written to their length.")
                    if (p.get("music") or {}).get("style") == "song":
                        if not models.kit_ready("songs"):
                            raise ValueError(NO_SONGS)
                    else:
                        ok, why = music.composer_ready()
                        if ok is False:
                            raise ValueError(why)
                    queue_music(pid, compose=True)
                    return {"ok": True}
                if rest == ["sounds", "make"]:  # make the sounds of the shots now ({"again": true} = every shot anew)
                    if not models.kit_ready("effects"):
                        raise ValueError(NO_SOUNDS)
                    p.setdefault("sounds", {"on": False, "level": "medium"})["on"] = True
                    n = queue_sounds(pid, again=bool(b.get("again")))
                    if not n:
                        raise ValueError("Every shot has its sounds already.")
                    requeue_movie(pid)
                    save_project(p)
                    save_state()
                    return {"added": n}
                if rest == ["narrator", "make"]:  # read the narration lines aloud now ({"again": true} = every line anew)
                    if not any((s.get("caption") or "").strip() or s.get("own") for s in p["shots"]):
                        raise ValueError("There is nothing to read yet. Write a narration line for at least one shot.")
                    todo = narration_todo(p, again=bool(b.get("again")))
                    st = voices.state(block=True)
                    if any(not s.get("own") for s in todo) and not st["ready"]:
                        raise ValueError(st["why"])
                    if any(s.get("own") or voices.is_mine(line_voice_of(p, s)[0]) for s in todo) and not st["maker"]["ready"]:
                        raise ValueError(st["maker"]["why"])
                    p.setdefault("narrator", {"on": False, "voice": "", "music": "medium"})["on"] = True
                    for s in todo:
                        add_job(pid, s["id"], "voice", if_unread=not b.get("again"))
                    n = len(todo)
                    if not n:
                        raise ValueError("Every narration line has been read aloud already.")
                    requeue_movie(pid)
                    save_project(p)
                    save_state()
                    return {"added": n}
                if rest == ["music", "use"]:  # use a piece from the Music studio (again) as this movie's music
                    piece = str(b.get("piece") or (p.get("music") or {}).get("piece") or "")
                    music.read_piece(piece)
                    if pending(pid, None, "music"):
                        raise ValueError("The music is already in the queue.")
                    p.setdefault("music", {})["piece"] = piece
                    save_project(p)
                    queue_music(pid, compose=False)
                    return {"ok": True}
                if rest == ["reveal"]:
                    show_in_folder(PROJECTS / pid)
                    return {"ok": True}
                if rest and rest[0] == "shot" and len(rest) >= 2:
                    i, s = find_shot(p, rest[1])
                    if s is None:
                        raise ValueError("That shot no longer exists.")
                    act = rest[2] if len(rest) > 2 else "update"
                    if act == "update":
                        if "text" in b:
                            s["text"] = str(b["text"])[:2000]
                        if "caption" in b:
                            s["caption"] = str(b["caption"])[:4000]
                        if "motion" in b:
                            s["motion"] = str(b["motion"])[:1000]
                        if "sound" in b:
                            s["sound"] = str(b["sound"])[:240]
                        if "speaker" in b:  # a character's line: read in that character's voice, not the narrator's
                            check_line_voice(p, clean(b["speaker"], 60))
                            s["speaker"] = clean(b["speaker"], 60)
                        if "camera" in b:  # how the camera moves in this shot's video
                            if str(b["camera"]) not in CAMERAS:
                                raise ValueError("That camera move is not one of the choices.")
                            s["camera"] = str(b["camera"])
                        for key in ("line_by", "reply_by"):  # the character on screen who says the line / answers it
                            if key in b:
                                who = clean(b[key], 40)
                                if who and not cast_named(p, who):
                                    raise ValueError(f"There is no character called {who} in Characters.")
                                s[key] = who
                        if "reply" in b:  # the answer to the line, said by someone else in the shot
                            s["reply"] = str(b["reply"])[:400]
                        if "reply_speaker" in b:  # whose voice reads the answer
                            check_line_voice(p, clean(b["reply_speaker"], 60))
                            s["reply_speaker"] = clean(b["reply_speaker"], 60)
                        if "lips" in b:  # lip sync: with LTX 2.5 the clip is filmed to the character's line
                            s["lips"] = bool(b["lips"])
                        if "own_as" in b:  # your own recording played as it is ("") or turned into one of your voices
                            to = clean(b["own_as"], 60)
                            if to and not voices.is_mine(to):
                                raise ValueError("That voice of yours is not on this computer.")
                            check_voice_choice(to)
                            s["own_as"] = to
                            if own_stale(s) and not pending(pid, s["id"], "voice"):
                                add_job(pid, s["id"], "voice")
                            if s.get("own"):
                                requeue_movie(pid)
                            save_state()
                        if "title" in b:  # big words over this shot in the finished movie
                            s["title"] = str(b["title"])[:300]
                        if "steady" in b:  # a continued scene keeps the light it starts with
                            s["steady"] = bool(b["steady"])
                        if "who" in b:
                            raw = b["who"] if isinstance(b["who"], list) else str(b["who"]).split(",")
                            s["who"] = [w for w in (clean(x, 40) for x in raw[:20]) if w]
                        if "seconds" in b and int(b["seconds"]) in SECONDS_CHOICES:
                            s["seconds"] = int(b["seconds"])
                        if b.get("start_from") in START_FROM:
                            s["start_from"] = b["start_from"]
                        save_project(p)
                        return {"ok": True}
                    if act == "own" and rest[3:] == ["remove"]:  # back to the line read aloud; the recording stays on disk
                        for k in ("own", "own_seconds", "own_from", "own_voice", "own_voice_for", "own_voice_seconds"):
                            s.pop(k, None)
                        S["jobs"] = [j for j in S["jobs"] if not (j["project"] == pid and j["shot"] == s["id"]
                                                                   and j["kind"] == "voice" and j["status"] == "waiting")]
                        if (p.get("narrator") or {}).get("on") and voices.state()["ready"] and s in narration_todo(p):
                            add_job(pid, s["id"], "voice")
                        requeue_movie(pid)
                        save_project(p)
                        save_state()
                        return {"ok": True}
                    if act == "continue":  # a new shot right after this one that carries the scene on from its last frame
                        if p.get("writing"):
                            raise ValueError("The script is still being written. Try again when it is done.")
                        new = new_shot(p)
                        new.update(text=s.get("text") or "", who=list(s.get("who") or []), start_from="previous",
                                   seconds=min(int(s.get("seconds", MAX_PART)), MAX_PART), steady=True)
                        p["shots"].insert(i + 1, new)
                        save_project(p)
                        return {"id": new["id"]}
                    if act == "delete":
                        for j in S["jobs"]:
                            if j["project"] == pid and j["shot"] == s["id"] and j["status"] in ("waiting", "running"):
                                j["cancel"] = True
                                if j["status"] == "waiting":
                                    j["status"] = "cancelled"
                        p["shots"].pop(i)
                        save_project(p)
                        save_state()
                        return {"ok": True}
                    if act == "move":
                        k = i + (1 if int(b.get("dir", 1)) > 0 else -1)
                        if 0 <= k < len(p["shots"]):
                            p["shots"][i], p["shots"][k] = p["shots"][k], p["shots"][i]
                            save_project(p)
                        return {"ok": True}
                    if act == "pick":  # flip between earlier versions of the picture or video
                        key, hist = ("image", "images") if b.get("kind") == "image" else ("video", "videos")
                        lst = s.get(hist, [])
                        if lst:
                            cur = lst.index(s[key]) if s.get(key) in lst else len(lst) - 1
                            s[key] = lst[(cur + int(b.get("dir", 1))) % len(lst)]
                            save_project(p)
                        return {"ok": True}
                    if act == "make":
                        if b.get("what") == "sound":  # the sounds of this one shot (again)
                            if not models.kit_ready("effects"):
                                raise ValueError(NO_SOUNDS)
                            if not (s.get("text") or "").strip():
                                raise ValueError("Describe what happens in this shot first.")
                            if pending(pid, s["id"], "sfx"):
                                raise ValueError("The sounds of this shot are already in the queue.")
                            add_job(pid, s["id"], "sfx")
                            requeue_movie(pid)
                            save_state()
                            return {"added": 1}
                        if b.get("what") == "voice":  # this one shot's narration line read aloud (again)
                            st = voices.state(block=True)
                            if s.get("own"):  # your own recording: turned into the voice chosen for it (again)
                                if not s.get("own_as"):
                                    raise ValueError("This shot plays your own recording as it is. Choose one of your "
                                                     "voices for it, or take the recording away to have the line read aloud.")
                                if not st["maker"]["ready"]:
                                    raise ValueError(st["maker"]["why"])
                            else:
                                if not st["ready"]:
                                    raise ValueError(st["why"])
                                if not (s.get("caption") or "").strip():
                                    raise ValueError("Write this shot's narration line first.")
                                if voices.is_mine(line_voice_of(p, s)[0]) and not st["maker"]["ready"]:
                                    raise ValueError(st["maker"]["why"])
                            if pending(pid, s["id"], "voice"):
                                raise ValueError("This line is already in the queue.")
                            add_job(pid, s["id"], "voice")
                            if (p.get("narrator") or {}).get("on") or s.get("own"):
                                requeue_movie(pid)
                            save_state()
                            return {"added": 1}
                        # (anything else used to film a video: a script asking for a "picture" queued videos instead)
                        what = {"image": "image", "picture": "image", "video": "video", None: "video"}.get(b.get("what"))
                        if not what:
                            raise ValueError(f"Unknown thing to make: {b.get('what')!r}")
                        added = queue_shot(pid, s["id"], what)
                        return {"added": len(added)}
                raise ValueError("Unknown request")

            if what == "job" and len(parts) >= 4:
                job = next((j for j in S["jobs"] if j["id"] == parts[2]), None)
                if job is None:
                    raise ValueError("That job is no longer in the queue.")
                act = parts[3]
                if act == "cancel":
                    if job["status"] == "running":
                        job["cancel"] = True
                    elif job["status"] == "waiting":
                        job["status"] = "cancelled"
                        job["finished"] = time.time()
                    else:
                        S["jobs"].remove(job)
                elif act == "retry" and job["status"] in ("failed", "cancelled"):
                    job.update(status="waiting", attempts=0)
                    job.pop("error", None)
                    job.pop("cancel", None)
                elif act == "first" and job["status"] == "waiting":
                    S["jobs"].remove(job)
                    k = next((n for n, j in enumerate(S["jobs"]) if j["status"] == "waiting"), len(S["jobs"]))
                    S["jobs"].insert(k, job)
                save_state()
                return {"ok": True}

            if what == "jobs" and parts[2:] == ["clear"]:
                S["jobs"] = [j for j in S["jobs"] if j["status"] in ("waiting", "running")]
                save_state()
                return {"ok": True}

        # slower things run outside the lock
        if what == "export" and len(parts) == 4 and parts[2] in P:
            out = export_movie(parts[2]) if parts[3] == "movie" else export_book(parts[2])
            show_in_folder(out, select=True)
            return {"file": out.name}
        raise ValueError("Unknown request")


def calm_console():
    """Windows only. In the classic console window a click selects text, and while anything is selected whatever
    the program prints has to wait, and the whole app with it. Switch that mode off for this window."""
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.GetStdHandle.restype = ctypes.c_void_p
        window = ctypes.c_void_p(k32.GetStdHandle(-10))  # what this window types into the program
        mode = ctypes.c_uint()
        if k32.GetConsoleMode(window, ctypes.byref(mode)):
            k32.SetConsoleMode(window, (mode.value & ~0x0040) | 0x0080)  # quick-edit off, and say the flag is meant
    except Exception:
        pass


class Server(ThreadingHTTPServer):
    # Opened the usual way, a port on Windows can be shared by a second program. There a second copy of the app
    # has to fail to get the port instead, so that it opens the copy that is already running (see main).
    allow_reuse_address = not models.WINDOWS


def main():
    if models.WINDOWS:
        calm_console()
    load_all()
    play.attach(sys.modules[__name__])
    worlds.attach(sys.modules[__name__])
    ugc.attach(sys.modules[__name__])
    models.hooks["bake"] = start_bake
    models.hooks["baking"] = lambda: RUNTIME["bake"]["state"] in ("waiting", "running")
    for target in (worker, keep_awake, comfy_watch, progress_listener, ollama_watch):
        threading.Thread(target=target, daemon=True).start()
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        print(f"Storyboard is already running. Opening http://127.0.0.1:{PORT}")
        if os.environ.get("STORYBOARD_NO_BROWSER") != "1":
            webbrowser.open(f"http://127.0.0.1:{PORT}")
        return
    server.daemon_threads = True
    url = f"http://127.0.0.1:{PORT}"
    log(f"Penguin's Storyboard is running at {url}")
    print("Leave this window open. Close it (or press Ctrl+C) to stop.", flush=True)
    def stop(*_):
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):  # Windows has no SIGHUP; SIGBREAK is its Ctrl+Break
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)
    threading.Thread(target=ensure_comfy_quietly, daemon=True).start()
    music.percussion.ensure()   # the recorded drums: made again here if a newer version cuts them differently
    if os.environ.get("STORYBOARD_NO_BROWSER") != "1":
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        models.shutdown()  # stop any download in progress (it resumes next time)
        voices.rest()      # and the voice maker, if it is up
        worlds.stop()      # and the program that finishes a world
        for key in ("awake_proc", "comfy_proc", "ollama_proc"):
            models.stop_process(RUNTIME.get(key), None)


def ensure_comfy_quietly():
    try:
        ensure_comfy()
    except Exception as e:
        log("ComfyUI is not up yet:", e)


if __name__ == "__main__":
    main()
