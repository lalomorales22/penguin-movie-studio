"""A song (or a commercial's voiceover) of your own, made into the shots of a music video.

The listening is done by song_worker.py in the song tools' own Python (the folder song-engine next to the engine's),
so its parts never mix with the picture and video engine's: Demucs takes the voice apart from the music, Whisper
writes down every word with its time. Both are MIT-licensed and run on this computer; nothing is sent online.

plan() then cuts the song's timeline into shots: every sung (or spoken) phrase is a shot that starts just before the
phrase, a phrase longer than a clip goes on in the next shot (a new picture of the same moment, from another angle:
filmed on from the last frame, a singing face hardly sang), and the music between phrases gets shots of its own; a long
stretch of music carries on from the last frame. About two sung shots in three show the singer singing to the camera,
the third shows the story over the words. The cuts fall on whole frames, so the shots add up to the song exactly.
"""
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE_DIR = HERE.parent / "song-engine"
PYTHON = "3.11"
# The versions the listener was checked with (10 December 2026, Apple silicon Mac). uv brings what they need with them.
NEEDS = ("demucs==4.0.1", "torch==2.15.0", "torchaudio==2.11.1", "transformers==4.46.3", "soundfile==0.12.1",
         "numpy==1.26.4", "huggingface-hub==0.36.2", "julius==0.2.8")
# What the first listen downloads: the Python parts (about 300 MB), Demucs's htdemucs (84 MB, from Meta's server)
# and Whisper large-v3-turbo (1.6 GB, from Hugging Face). Once here, listening needs no connection.
DOWNLOAD_GB = 2.0
LONGEST = 5.0       # the longest shot (one clip); a longer phrase goes on in the next shot
SHORTEST = 1.0      # a shorter piece is added to the shot before it
LEAD_IN = 0.15      # a shot starts this long before its phrase, so the mouth can open
MUSIC_SHOT = 4.0    # the music between phrases is cut into shots of about this length
MOST_SHOTS = 60     # the script writer is given at most this many shots to fill in
STORY_EVERY = 3     # every third sung shot shows the story over the words instead of the singer


def python():
    return ENGINE_DIR / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def find_uv():
    for c in (shutil.which("uv"), "/opt/homebrew/bin/uv", "/usr/local/bin/uv", str(Path.home() / ".local" / "bin" / "uv")):
        if c and Path(c).is_file():
            return c
    return None


def ready():
    p = python()
    if not p.exists():
        return False
    r = subprocess.run([str(p), "-c", "import demucs, transformers, soundfile, julius"], capture_output=True)
    return r.returncode == 0


def install(log):
    """Set up the song tools' own Python with uv (a minute or two; uv keeps what it fetched for next time)."""
    uv = find_uv()
    if not uv:
        raise RuntimeError("The song tools are set up with uv, which the app's setup installs. Run setup again, "
                           "or install uv from astral.sh, then try again.")
    ENGINE_DIR.mkdir(exist_ok=True)
    venv = ENGINE_DIR / "venv"
    if not python().exists():
        r = subprocess.run([uv, "venv", "-q", "--python", PYTHON, str(venv)], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("The song tools' Python could not be set up: " + r.stderr[-300:])
    r = subprocess.run([uv, "pip", "install", "-q", "--python", str(python()), *NEEDS], capture_output=True, text=True)
    log(r.stdout[-2000:] + r.stderr[-2000:])
    if r.returncode != 0 or not ready():
        raise RuntimeError("The song tools could not be installed: " + r.stderr[-300:])


def listen(src, out_dir, ffmpeg, stage=None, language=None, log=print):
    """Separate and write down the song at `src` into `out_dir` (vocals.wav, backing.wav, words.json).
    Returns (the words, the song's length in seconds)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, FFMPEG=str(ffmpeg), PYTHONNOUSERSITE="1", TOKENIZERS_PARALLELISM="false")
    proc = subprocess.Popen([str(python()), "-I", str(HERE / "song_worker.py"), str(src), str(out_dir), language or ""],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    answer, err = {}, []
    import threading
    t = threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True)
    t.start()
    for line in proc.stdout:
        try:
            said = json.loads(line)
        except ValueError:
            continue
        if said.get("stage") and stage:
            stage(said["stage"])
        answer.update(said)
    proc.wait()
    t.join(timeout=5)
    log("".join(err)[-3000:])
    if proc.returncode != 0 or not answer.get("ok"):
        raise RuntimeError(answer.get("error") or "The song could not be listened to.")
    words = in_order(json.loads((out_dir / "words.json").read_text()))
    return words, float(answer.get("seconds") or 0)


def in_order(words):
    """Whisper now and then puts a stray word far from where it was sung (a "Bye." 10 seconds after the next line
    starts): leave those out, so the words run in time order."""
    out = []
    for i, w in enumerate(words):
        nxt = words[i + 1]["start"] if i + 1 < len(words) else None
        if nxt is not None and w["start"] > nxt + 0.3:
            continue
        if out and w["start"] < out[-1]["start"]:
            continue
        out.append(w)
    return out


# ---------------------------------------------------------------- cutting the song into shots

def phrases(words, gap=0.45, longest=LONGEST - 0.3):
    """Words into phrases: a new phrase after a pause, after a word that ends a sentence when the phrase is long
    enough, or when the phrase would be longer than a clip."""
    out = []
    for w in in_order(words):
        cur = out[-1] if out else None
        if (cur is None or w["start"] - cur["end"] >= gap or w["end"] - cur["start"] > longest * 2
                or (cur["text"].endswith((".", "!", "?")) and cur["end"] - cur["start"] >= 1.5)):
            out.append({"start": w["start"], "end": w["end"], "text": w["w"]})
        else:
            cur["end"], cur["text"] = w["end"], cur["text"] + " " + w["w"]
    return out


def plan(words, total, fps=24):
    """The song's timeline as shots, in order: [{"at": seconds, "len": seconds, "words": "...", "sung": bool,
    "goes_on": bool, "again": bool, "on_camera": bool}]. "goes_on": the shot carries on the one before from its last
    frame (music only). "again": a sung phrase longer than one clip goes on in this shot, a new picture. "on_camera":
    the singer is seen singing the words (lip sync)."""
    if total <= 0:
        return []
    marks = []  # (start, end, words) of each phrase, its start moved a little earlier
    for ph in phrases(words):
        a = max(0.0, ph["start"] - LEAD_IN)
        if marks and a < marks[-1][1]:
            a = marks[-1][1]
        marks.append((a, min(total, max(ph["end"], a + 0.2)), ph["text"]))
    pieces = []  # (start, end, words or "") covering 0..total with no holes
    at = 0.0
    for a, b, text in marks:
        if a - at > 0.01:
            pieces.append((at, a, ""))
        pieces.append((a, b, text))
        at = b
    if total - at > 0.01:
        pieces.append((at, total, ""))
    # a sung phrase keeps the short pause after it (the mouth closes on camera), up to the next one
    merged = []
    for a, b, text in pieces:
        if merged and not text and merged[-1][2] and b - a < 1.6:
            merged[-1] = (merged[-1][0], b, merged[-1][2])
        else:
            merged.append((a, b, text))
    # phrases sung one right after another share a shot while it stays one clip long
    sung = []
    for a, b, text in merged:
        if sung and text and sung[-1][2] and b - sung[-1][0] <= LONGEST:
            sung[-1] = (sung[-1][0], b, sung[-1][2] + " " + text)
        else:
            sung.append((a, b, text))
    # a piece too short for a shot of its own joins the one before (or after, at the start)
    fixed = []
    for a, b, text in sung:
        if fixed and b - a < SHORTEST:
            pa, pb, pt = fixed[-1]
            fixed[-1] = (pa, b, (pt + " " + text).strip() if text else pt)
        else:
            fixed.append((a, b, text))
    if len(fixed) > 1 and fixed[0][1] - fixed[0][0] < SHORTEST:
        (a, _b, t0), (_a, b, t1) = fixed[0], fixed[1]
        fixed[:2] = [(a, b, (t0 + " " + t1).strip())]
    shots = []
    for a, b, text in fixed:
        n = max(1, math.ceil((b - a) / (LONGEST if text else MUSIC_SHOT) - 1e-6))
        if text and (b - a) / n > LONGEST:
            n += 1
        step = (b - a) / n
        for k in range(n):
            shots.append({"at": a + k * step, "end": a + (k + 1) * step, "words": text, "sung": bool(text),
                          "goes_on": False, "again": bool(text) and k > 0})
    # the cuts on whole frames: each shot's length is a whole number of frames, and together they are the song
    frames = [round(s["at"] * fps) for s in shots] + [round(total * fps)]
    out = []
    for s, f0, f1 in zip(shots, frames, frames[1:]):
        if f1 > f0:
            out.append({"at": f0 / fps, "len": (f1 - f0) / fps, "words": s["words"], "sung": s["sung"],
                        "goes_on": s["goes_on"], "again": s["again"]})
    sung = [s for s in out if s["sung"]]
    for k, s in enumerate(sung):
        s["on_camera"] = k % STORY_EVERY != STORY_EVERY - 1
    for s in out:
        s.setdefault("on_camera", False)
    # too many new pictures for the script writer: the music shots after another music shot carry on instead
    for k in range(1, len(out)):
        if len([s for s in out if not s["goes_on"]]) <= MOST_SHOTS:
            break
        if not out[k]["sung"] and not out[k - 1]["sung"] and not out[k]["goes_on"]:
            out[k]["goes_on"] = True
    return out


def clip_seconds(length):
    """The whole seconds a shot's clip is filmed for: at least its length (it is cut to the length in the movie)."""
    return max(1, min(int(LONGEST), math.ceil(length - 1e-6)))


def lyric_sheet(shots):
    """The words as a sheet with times, for the page: '0:12  I was walking down the road'."""
    rows = []
    for s in shots:
        if s["words"] and not s["goes_on"] and not s.get("again"):
            m, sec = divmod(int(s["at"]), 60)
            rows.append(f"{m}:{sec:02d}  {s['words']}")
    return "\n".join(rows)


if __name__ == "__main__":  # python songs.py words.json seconds: print the plan
    w = json.loads(Path(sys.argv[1]).read_text())
    for s in plan(w, float(sys.argv[2])):
        print(f"{s['at']:7.3f} +{s['len']:.3f} {'>' if s['goes_on'] else '+' if s['again'] else ' '} {'SING' if s['on_camera'] else 'SUNG' if s['sung'] else 'music'}  {s['words']}")
