"""The voices: a movie's lines spoken on this computer, by voice models that run here.

One small interface, so another voice engine can be added later without touching the rest of the app:

    state()                   what is here: {"ready", "why", "voices", "model", "mine", "maker"}; never waits long
    speak(text, voice, wav)   says `text` in `voice` into the file `wav`; returns its length in seconds
    convert(src, voice, wav)  says the line recorded in `src` again in one of your own voices (speech to speech)
    prepare(src, wav)         any sound file (a recording made in the browser, a file you dropped in) made into a line
    track(lines, total, wav)  lays spoken lines on one sound track as long as the movie

Every engine has to hand over the same thing: one channel, 24,000 samples a second, 16 bit. speak() then cuts the
silence off both ends and brings every line to the same loudness, so no line jumps out of the movie.

The reader today is Ollama's speech support with the model "phonon" by Gradium: about 110 MB, English, Apache 2.0,
some forty voices. Ollama can speak from version 0.40.9 on, and so far only on Apple silicon Macs.

Your own voices ("mine:<id>" where a voice name goes) are made from 10 to 30 seconds of a voice you record or drop in,
kept in data/voices/mine. A typed line is read first by the narrator voice that lies nearest it, then the voice maker
turns that reading into your voice; a line you recorded yourself can be turned into it the same way. The voice maker
is Seed-VC (zero-shot voice conversion, GPL-3.0, github.com/Plachtaa/seed-vc): a program of its own, installed by the
Models page into voice-engine/ next to the engine, with a Python of its own. This app never loads it: voice_engine.py
runs there and is handed one line at a time. It copies what a voice sounds like (its timbre), not how it is said, so
a line keeps the timing and the tune of whoever said it first. Only make a voice from your own voice, or from someone
who has said yes to it.
"""
import array
import json
import math
import os
import platform
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
MODEL = os.environ.get("STORYBOARD_VOICE_MODEL", "phonon")
RATE = 24000
LEVEL_DB = -18.0          # every line: the loudness (RMS) of the parts where something is said, in dB below full scale
LEAD = 0.45               # in a movie, a line starts this long after its shot begins
# LTX moves the mouth ahead of the sound it is given: 0.17 s in the middle over 28 clips (0.12 to 0.21), measured as
# the movement of the inner lips against the loudness of the line. A real mouth is a little early too, so a line
# its clip was filmed to plays this much earlier than where the video model heard it.
LIPS_EARLY = 0.12
GAP = 0.25                # and at least this long after the line before it has ended
NOT_HERE = "The narrator's voice is not on this computer yet. Open Models and download Narrator voices."
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("STORYBOARD_DATA", HERE / "data")).resolve()
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"

# Your own voices: one folder each, with the sample (sample.wav) and what it is (voice.json).
MINE = DATA / "voices" / "mine"
MINE_TAG = "mine:"
SAMPLE_MIN, SAMPLE_MAX = 5.0, 30.0   # seconds of voice: 10 to 30 is asked for; under 5 is refused, past 30 is left out
# The narrator voices that read a typed line before it is turned into one of yours, with the middle pitch measured
# for each (Hz). The one nearest your voice reads, so the voice maker has the least to change.
READERS = (("Preston", 97), ("Hugh", 117), ("Teddy", 136), ("Juniper", 158), ("Pippa", 205))

# The voice maker (Seed-VC), in a folder and a Python of its own. models.py installs it; voice_engine.py runs in it.
ENGINE_DIR = Path(os.environ.get("STORYBOARD_VOICE_ENGINE", HERE.parent / "voice-engine")).resolve()
SEEDVC_DIR = ENGINE_DIR / "seed-vc"
STEPS, CFG = 25, 0.7      # diffusion steps and how closely it keeps to your voice: Toon House's settings for speech
IDLE = 60                 # seconds: after this long without a line the voice maker stops, and its memory is free
NO_MAKER = "Your own voices need the voice maker. Open Models and download the Voice maker kit (about 2.2 GB)."
NOT_ON_THIS = ("The voice maker runs on Macs with Apple silicon so far. Your own recordings still work on this "
               "computer: record a line on a shot and it is heard as you said it.")

_seen = {"at": 0.0, "busy": False,
         "value": {"ready": False, "why": "Looking for the narrator's voice…", "voices": [], "model": MODEL}}


def _look(timeout=1.5):
    """Ask Ollama about the voice model."""
    out = {"ready": False, "why": NOT_HERE, "voices": [], "model": MODEL}
    try:
        req = urllib.request.Request(OLLAMA_URL + "/api/show", data=json.dumps({"model": MODEL}).encode(),
                                     headers={"Content-Type": "application/json"})
        with OPENER.open(req, timeout=timeout) as r:
            data = json.loads(r.read() or b"{}")
    except urllib.error.HTTPError:
        return out                                    # Ollama is there, the model is not
    except Exception:
        out["why"] = "Ollama is not running, and it does the speaking. Open the Movies page once and it starts by itself."
        return out
    if "speech" not in (data.get("capabilities") or []):
        out["why"] = ("This Ollama cannot speak yet. Speech needs Ollama 0.40.9 or newer, "
                      "and so far it only works on Apple silicon Macs.")
        return out
    names = [str(v) for v in data.get("voices") or [] if str(v).strip()]
    plain = sorted((v for v in names if v != "default"), key=str.lower)
    out.update(ready=True, why="", voices=plain + (["default"] if "default" in names or not plain else []))
    return out


def state(block=False, max_age=6.0):
    """What the page needs to know: the narrator voices ("voices"), your own voices ("mine") and whether the voice
    maker is here ("maker"). block=False never waits: it gives what was seen last and looks again behind the scenes."""
    return dict(_narrator(block, max_age), mine=mine(), maker=maker_state())


def _narrator(block=False, max_age=6.0):
    if time.time() - _seen["at"] <= max_age:
        return _seen["value"]
    if block or not _seen["at"]:
        _seen["value"], _seen["at"] = _look(1.5 if block else 0.6), time.time()
        return _seen["value"]
    if not _seen["busy"]:
        _seen["busy"] = True

        def again():
            try:
                _seen["value"], _seen["at"] = _look(), time.time()
            finally:
                _seen["busy"] = False
        threading.Thread(target=again, daemon=True).start()
    return _seen["value"]


def forget():
    """Look afresh next time (a voice model was just downloaded or removed)."""
    _seen["at"] = 0.0


def ready():
    return bool(_narrator(block=True)["ready"])


def pick(voice):
    """The voice to use when `voice` is asked for: itself if it is here (a narrator voice, or one of your own),
    else a calm default."""
    if is_mine(voice) and voice_info(voice):
        return voice
    names = _narrator(block=True)["voices"]
    if voice in names:
        return voice
    return next((v for v in ("Hugh", "default") if v in names), names[0] if names else "default")


def is_mine(voice):
    return str(voice or "").startswith(MINE_TAG)


def name_of(voice):
    """What a voice is called on the page: a narrator voice by its name, one of yours by the name you gave it."""
    if is_mine(voice):
        info = voice_info(voice)
        return info["name"] if info else "a voice of yours that was removed"
    return "the model's own voice" if voice == "default" else str(voice or "")


def _tidy(a):
    """Cut the silence off both ends of a spoken line, bring it to LEVEL_DB, and soften its first and last moment."""
    piece = RATE // 50                                              # 20 ms
    full = 32768.0
    quiet = (full * 10 ** (-45 / 20)) ** 2 * piece                   # a piece counts as sound above -45 dB
    sums = [sum(x * x for x in a[i:i + piece]) for i in range(0, len(a) - piece + 1, piece)]
    said = [i for i, s in enumerate(sums) if s > quiet]
    if not said:
        return a
    start = max(0, said[0] * piece - RATE * 30 // 1000)              # keep 30 ms before the first sound
    end = min(len(a), (said[-1] + 1) * piece + RATE * 120 // 1000)   # and 120 ms after the last
    rms = math.sqrt(sum(sums[i] for i in said) / (len(said) * piece))
    seg = a[start:end]
    gain = full * 10 ** (LEVEL_DB / 20) / max(rms, 1.0)
    peak = max(max(seg), -min(seg), 1)
    gain = min(gain, 0.9 * 32767 / peak)
    ramp = RATE // 100                                               # 10 ms in and out
    n = len(seg)
    out = array.array("h", bytes(2 * n))
    for i, x in enumerate(seg):
        g = gain * (i / ramp if i < ramp else (n - 1 - i) / ramp if i >= n - ramp else 1.0)
        out[i] = max(-32767, min(32767, int(x * g)))
    return out


def speak(text, voice, wav):
    """Say `text` in `voice` into the file `wav` (24 kHz, one channel, 16 bit). Returns its length in seconds.
    One of your own voices: a narrator voice near it reads the words, and the voice maker turns that into yours."""
    text = " ".join(str(text or "").split())[:4000]
    if not text:
        raise ValueError("There is nothing to say.")
    if is_mine(voice):
        info = voice_info(voice)
        if not info:
            raise ValueError("That voice of yours is not there any more. Choose another one.")
        st = maker_state()
        if not st["ready"]:
            raise ValueError(st["why"])
        if not ready():
            raise ValueError("Your own voices read typed lines with the help of a narrator voice, and none is here: "
                             + _narrator(block=True)["why"])
        wav = Path(wav)
        first = wav.with_name(wav.stem + "_reader.wav")
        try:
            speak(text, pick(info.get("reader") or "Hugh"), first)
            return convert(first, voice, wav)
        finally:
            first.unlink(missing_ok=True)
    body = {"model": MODEL, "input": text, "voice": voice or "default", "response_format": "pcm"}
    req = urllib.request.Request(OLLAMA_URL + "/v1/audio/speech", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with OPENER.open(req, timeout=300) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        said = e.read().decode("utf-8", "replace")[:300]
        try:
            said = json.loads(said).get("error", {}).get("message") or said
        except (ValueError, AttributeError):
            pass
        raise ValueError("The voice could not say that: " + str(said))
    except Exception as e:
        raise ValueError(f"Ollama did not answer, and it does the speaking ({e}).")
    a = array.array("h")
    a.frombytes(raw[:len(raw) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    if len(a) < RATE // 10:
        raise ValueError("The voice said nothing. Try other words.")
    a = _tidy(a)
    save(a, wav)
    return len(a) / RATE


# A character's own voice (Characters, in a movie): a voice and how much higher or lower it is made. Above 1 the
# voice sounds like a smaller speaker, below 1 like a bigger one; the length of the line stays the same.
PITCHES = (0.8, 0.9, 1.0, 1.15, 1.3, 1.45, 1.6)
PITCH_NAMES = {0.8: "much lower (big)", 0.9: "lower", 1.0: "as it is", 1.15: "a little higher", 1.3: "higher",
               1.45: "much higher (small)", 1.6: "tiny"}


def clean_pitch(x):
    """A pitch as asked for, or 1.0; kept between 0.7 and 1.8, where it still sounds like speech."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return 1.0
    return round(min(1.8, max(0.7, x)), 2) if math.isfinite(x) else 1.0


def pitch_name(pitch):
    pitch = clean_pitch(pitch)
    return PITCH_NAMES.get(pitch) or f"x{pitch:g}"


def pitched(wav, pitch):
    """Make the spoken line in `wav` higher (pitch above 1) or lower (below 1), in place, keeping its length. The
    pitch and the ring of the voice move together, as when a smaller or bigger speaker says it (the film kits' cute
    voices); a raised voice gets its sharp top softened, or it turns shrill. Done with ffmpeg."""
    pitch = clean_pitch(pitch)
    if abs(pitch - 1) < 1e-3:
        return
    wav = Path(wav)
    chain = [f"asetrate={RATE * pitch:.0f}", f"aresample={RATE}", f"atempo={1 / pitch:.4f}"]
    if pitch > 1.1:
        chain += ["highshelf=f=3200:g=-6", "equalizer=f=2600:t=q:w=1.4:g=-2.5", "lowshelf=f=170:g=2.5"]
    tmp = wav.with_name(wav.stem + "_pitched.wav")
    try:
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(wav), "-af", ",".join(chain), "-ac", "1", "-ar",
                        str(RATE), "-c:a", "pcm_s16le", str(tmp)], check=True, capture_output=True, timeout=120)
        a = load(tmp)
    except FileNotFoundError:
        raise ValueError("Making a voice higher or lower needs ffmpeg, and it is not on this computer.")
    except (subprocess.SubprocessError, OSError) as e:
        raise ValueError(f"The voice could not be made higher or lower ({e}).")
    finally:
        tmp.unlink(missing_ok=True)
    if a is None or len(a) < RATE // 10:
        raise ValueError("The voice could not be made higher or lower.")
    save(_tidy(a), wav)


def save(a, wav):
    wav = Path(wav)
    wav.parent.mkdir(parents=True, exist_ok=True)
    if sys.byteorder == "big":
        a = array.array("h", a)
        a.byteswap()
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(a.tobytes())


def load(wav):
    """The samples of a line that speak() made (None if the file is not that kind of file)."""
    try:
        with wave.open(str(wav), "rb") as w:
            if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != RATE:
                return None
            a = array.array("h")
            a.frombytes(w.readframes(w.getnframes()))
    except (OSError, wave.Error, EOFError):
        return None
    if sys.byteorder == "big":
        a.byteswap()
    return a


def seconds(wav):
    a = load(wav)
    return len(a) / RATE if a is not None else 0.0


def track(lines, total, wav):
    """One sound track of `total` seconds with the spoken lines on it. `lines` is a list of (when the shot begins,
    the line's file or None), or of (when the shot begins, the file, pinned). A line starts LEAD after its shot
    begins, or GAP after the line before it if that one is still being said: a long line runs on into the next shot
    rather than being cut. A pinned line (its clip was filmed to it: lip sync) always starts LEAD - LIPS_EARLY after
    its shot begins; if the line before is still being said then, the two are heard together. Returns [(start, end)] of the
    lines that are on the track."""
    n = int(total * RATE)
    buf = array.array("h", bytes(2 * n))
    free_from, spans = 0.0, []
    for begins, f, *pinned in lines:
        a = load(f) if f else None
        if a is None or not len(a):
            continue
        pinned = bool(pinned and pinned[0])
        start = begins + LEAD - LIPS_EARLY if pinned else max(begins + LEAD, free_from)
        k = int(start * RATE)
        if k >= n:
            break
        a = a[:n - k]
        still = min(len(a), max(0, int((free_from - GAP) * RATE) - k)) if pinned else 0
        for j in range(still):                 # over the end of the line before: both voices, kept within range
            buf[k + j] = max(-32768, min(32767, buf[k + j] + a[j]))
        buf[k + still:k + len(a)] = a[still:]
        end = start + len(a) / RATE
        spans.append((start, end))
        free_from = max(free_from, end + GAP)
    save(buf, wav)
    return spans


def dip(spans, down_db):
    """An ffmpeg volume expression that turns a track down by `down_db` (a negative number) while a line is spoken:
    down a quarter of a second before the voice, back up in about half a second after it. Lines less than 1.2 s
    apart share one dip, so the music does not bob up between them."""
    joined = []
    for start, end in spans:
        if joined and start - joined[-1][1] < 1.2:
            joined[-1][1] = max(joined[-1][1], end)
        else:
            joined.append([start, end])
    if not joined:
        return "1"
    depth = 1 - 10 ** (down_db / 20)
    parts = "+".join(f"clip((t-{max(0.0, a - 0.30):.3f})/0.25,0,1)*clip(({b + 0.60:.3f}-t)/0.55,0,1)" for a, b in joined)
    return f"1-{depth:.4f}*min(1,{parts})"


# ---------------------------------------------------------------- recordings: any sound file made into a line

def prepare(src, wav, longest=None):
    """Any sound file (a recording made in the browser, a file you dropped in, what the voice maker made) as a line:
    one channel, 24,000 samples a second, 16 bit, the rumble under 60 Hz taken out, the silence cut off both ends and
    brought to the loudness of every other line (_tidy). `longest` keeps at most that many seconds of it.
    Returns its length in seconds."""
    r = subprocess.run([FFMPEG, "-v", "error", "-i", str(src), "-vn", "-af", "highpass=f=60", "-ac", "1",
                        "-ar", str(RATE), "-f", "s16le", "-acodec", "pcm_s16le", "-"], capture_output=True)
    if r.returncode != 0:
        said = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ValueError("That sound file could not be read" + (f" ({said[-1][:160]})" if said else "") + ".")
    a = array.array("h")
    a.frombytes(r.stdout[:len(r.stdout) // 2 * 2])
    if sys.byteorder == "big":
        a.byteswap()
    if len(a) < RATE // 5 or max(max(a), -min(a)) < 32768 * 10 ** (-45 / 20):
        raise ValueError("Nothing could be heard in that recording. Is the right microphone chosen?")
    a = _tidy(a)
    if longest and len(a) > longest * RATE:
        n, ramp = int(longest * RATE), RATE // 20                # cut, with a 50 ms fade so it does not click
        a = a[:n]
        for i in range(ramp):
            a[n - 1 - i] = int(a[n - 1 - i] * i / ramp)
    save(a, wav)
    return len(a) / RATE


def middle_pitch(a):
    """The middle pitch of a voice in Hz: the median over its loudest stretches, or 0 when no pitch is found. A rough
    measure (one stretch can be an octave off), good for choosing the reader that lies nearest a voice and for checks."""
    if a is None or len(a) < RATE // 2:
        return 0.0
    sr = RATE // 3                                                   # 8,000 a second is plenty for a speaking voice
    b = [(a[i] + a[i + 1] + a[i + 2]) / 3.0 for i in range(0, len(a) - 2, 3)]
    n = int(sr * 0.04)                                               # 40 ms stretches
    frames = [b[i:i + n] for i in range(0, len(b) - n, n)]
    frames.sort(key=lambda f: -sum(x * x for x in f))
    lo, hi = sr // 500, sr // 55                                     # 55 to 500 Hz
    found = []
    for f in frames[:max(6, min(60, len(frames) // 3))]:
        m = sum(f) / n
        f = [x - m for x in f]
        best, scores = 0.0, {}
        for lag in range(lo, hi + 1):
            x, y = f[:n - lag], f[lag:]
            e = math.sqrt(sum(v * v for v in x) * sum(v * v for v in y))
            if e > 0:
                scores[lag] = sum(p * q for p, q in zip(x, y)) / e
                best = max(best, scores[lag])
        if best < 0.5:                                               # no clear pitch: a breath, a hiss, a noise
            continue
        for lag in range(lo + 1, hi):                                # the first peak near the best: not an octave below
            s = scores.get(lag, 0)
            if s >= 0.85 * best and s >= scores.get(lag - 1, 0) and s >= scores.get(lag + 1, 0):
                found.append(sr / lag)
                break
    found.sort()
    return round(found[len(found) // 2], 1) if found else 0.0


# ---------------------------------------------------------------- your own voices

_mine = {"list": None}


def _vid(voice):
    """"mine:v1a2b3c4d" -> "v1a2b3c4d" (or None, when it is not one of yours or not a well-formed name)."""
    v = str(voice or "")
    v = v[len(MINE_TAG):] if v.startswith(MINE_TAG) else v
    return v if len(v) == 9 and v[0] == "v" and all(c in "0123456789abcdef" for c in v[1:]) else None


def mine():
    """Your own voices, oldest first: [{"id": "mine:...", "name", "seconds", "pitch", "reader", "made"}]."""
    if _mine["list"] is None:
        out = []
        try:
            folders = sorted(MINE.iterdir())
        except OSError:
            folders = []
        for d in folders:
            try:
                info = json.loads((d / "voice.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if _vid(info.get("id")) == d.name and (d / "sample.wav").exists():
                out.append(info)
        _mine["list"] = sorted(out, key=lambda v: v.get("made", 0))
    return [dict(v) for v in _mine["list"]]


def voice_info(voice):
    vid = _vid(voice)
    return next((v for v in mine() if _vid(v["id"]) == vid), None) if vid else None


def sample_file(voice):
    vid = _vid(voice)
    return MINE / vid / "sample.wav" if vid else None


def _clean_name(name):
    return " ".join(str(name or "").split())[:40].strip()


def make_voice(name, src, origin=""):
    """Make one of your own voices from the sound file `src` (10 to 30 seconds of it is best) and call it `name`.
    Nothing is run but ffmpeg and a pitch measure, so this works whether or not the voice maker is here."""
    name = _clean_name(name)
    if not name:
        raise ValueError("Give the voice a name first.")
    if any(v["name"].lower() == name.lower() for v in mine()):
        raise ValueError(f"You have a voice called {name} already. Choose another name.")
    vid = "v" + uuid.uuid4().hex[:8]
    d = MINE / vid
    d.mkdir(parents=True, exist_ok=True)
    try:
        secs = prepare(src, d / "sample.wav", longest=SAMPLE_MAX)
        if secs < SAMPLE_MIN:
            raise ValueError(f"That is only {secs:.1f} seconds of voice. Record 10 to 30 seconds: read something aloud, "
                             "or talk the way the character talks.")
        pitch = middle_pitch(load(d / "sample.wav"))
        info = {"id": MINE_TAG + vid, "name": name, "seconds": round(secs, 1), "pitch": pitch,
                "reader": reader_for(pitch), "made": time.time(), "from": str(origin or "")[:80],
                "consent": "the person making it said this is their own voice, or the speaker said yes"}
        (d / "voice.json").write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    _mine["list"] = None
    return voice_info(info["id"])


def change_voice(voice, name=None, reader=None):
    """Rename one of your voices, or choose which narrator voice reads typed lines for it."""
    info = voice_info(voice)
    if not info:
        raise ValueError("That voice of yours is not there any more.")
    if name is not None:
        name = _clean_name(name)
        if not name:
            raise ValueError("A voice needs a name.")
        if any(v["name"].lower() == name.lower() and v["id"] != info["id"] for v in mine()):
            raise ValueError(f"You have a voice called {name} already.")
        info["name"] = name
    if reader is not None:
        if reader not in _narrator(block=True)["voices"]:
            raise ValueError("That narrator voice is not on this computer.")
        info["reader"] = reader
    (MINE / _vid(voice) / "voice.json").write_text(json.dumps(info, indent=1, ensure_ascii=False), encoding="utf-8")
    _mine["list"] = None
    return voice_info(voice)


def remove_voice(voice):
    """Put one of your voices away (moved to data/voices/mine/.removed, nothing is deleted)."""
    vid = _vid(voice)
    if not vid or not (MINE / vid).is_dir():
        raise ValueError("That voice of yours is not there any more.")
    away = MINE / ".removed"
    away.mkdir(parents=True, exist_ok=True)
    shutil.move(str(MINE / vid), str(away / f"{vid}_{int(time.time())}"))
    _mine["list"] = None


def reader_for(pitch):
    """The narrator voice whose middle pitch lies nearest `pitch` (Hugh when that is not known)."""
    names = _narrator(block=True)["voices"]
    have = [(n, f) for n, f in READERS if n in names]
    if not pitch or not have:
        return "Hugh"
    return min(have, key=lambda nf: abs(math.log(pitch / nf[1])))[0]


# ---------------------------------------------------------------- the voice maker (Seed-VC, a program of its own)

def engine_python():
    return ENGINE_DIR / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def maker_supported():
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def maker_state():
    """{"ready", "supported", "why"}: is the voice maker installed here (the Models page installs it)?"""
    if not maker_supported():
        return {"ready": False, "supported": False, "why": NOT_ON_THIS}
    ready_ = ((ENGINE_DIR / ".ready").is_file() and engine_python().exists()
              and (SEEDVC_DIR / "inference.py").is_file())
    return {"ready": ready_, "supported": True, "why": "" if ready_ else NO_MAKER}


_maker = {"proc": None, "answers": None, "used": 0.0, "busy": False, "watch": None}
_maker_lock = threading.RLock()


def _reference(voice):
    """The part of your sample the voice maker listens to: the sample without its pauses (kept beside it)."""
    sample = sample_file(voice)
    ref = sample.with_name("reference.wav")
    if ref.exists() and ref.stat().st_mtime >= sample.stat().st_mtime:
        return ref
    r = subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(sample), "-af",
                        "silenceremove=start_periods=1:start_threshold=-45dB:stop_periods=-1:stop_duration=0.6:"
                        "stop_threshold=-45dB", "-ac", "1", "-ar", str(RATE), str(ref)], capture_output=True)
    if r.returncode != 0 or seconds(ref) < 3:      # (nothing left to remove, or too little: the whole sample)
        shutil.copyfile(sample, ref)
    return ref


def _start():
    """Start the voice maker's program (the caller holds _maker_lock)."""
    # (the model files are in voice-engine itself: a Hugging Face or transformers cache set for other programs would
    # send it looking elsewhere, offline)
    env = {k: v for k, v in os.environ.items() if not k.startswith(
        ("PYTHON", "VIRTUAL_ENV", "CONDA", "HF_", "HUGGINGFACE_", "TRANSFORMERS_", "PYTORCH_TRANSFORMERS_",
         "PYTORCH_PRETRAINED_"))}
    env.update(HF_HOME=str(ENGINE_DIR / ".cache" / "huggingface"), MPLCONFIGDIR=str(ENGINE_DIR / ".cache" / "matplotlib"),
               HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
               PYTORCH_ENABLE_MPS_FALLBACK="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    DATA.mkdir(parents=True, exist_ok=True)
    errors = open(DATA / "voice-maker.log", "ab")
    proc = subprocess.Popen([str(engine_python()), "-I", "-u", str(HERE / "voice_engine.py"), "serve", str(ENGINE_DIR)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, cwd=str(ENGINE_DIR), env=env)
    errors.close()
    answers = queue.Queue()

    def listen():
        for line in proc.stdout:
            answers.put(line)
        answers.put(None)                          # the program has ended
    threading.Thread(target=listen, daemon=True).start()
    _maker.update(proc=proc, answers=answers, used=time.time())
    if _maker["watch"] is None:
        def watch():                               # stop it once it has had nothing to do for a while
            while True:
                time.sleep(5)
                with _maker_lock:
                    if _maker["proc"] is not None and not _maker["busy"] and time.time() - _maker["used"] > IDLE:
                        rest()
        _maker["watch"] = threading.Thread(target=watch, daemon=True)
        _maker["watch"].start()


def _ask(request, timeout=900):
    """Hand the voice maker one line to make and wait for its answer."""
    with _maker_lock:
        if _maker["proc"] is None or _maker["proc"].poll() is not None:
            _start()
        _maker["busy"] = True
        try:
            proc, answers = _maker["proc"], _maker["answers"]
            try:
                proc.stdin.write((json.dumps(request) + "\n").encode())
                proc.stdin.flush()
            except OSError:
                rest()
                raise ValueError("The voice maker stopped. See data/voice-maker.log.")
            deadline = time.time() + timeout
            while True:
                try:
                    line = answers.get(timeout=max(1.0, deadline - time.time()))
                except queue.Empty:
                    rest()
                    raise ValueError(f"The voice maker did not answer within {timeout // 60} minutes, so it was stopped.")
                if line is None:
                    rest()
                    raise ValueError("The voice maker stopped while it worked. See data/voice-maker.log.")
                try:
                    answer = json.loads(line)
                except ValueError:
                    continue                       # something it printed on the way: not an answer
                if answer.get("error"):
                    raise ValueError("The voice maker could not make that: " + str(answer["error"])[:300])
                return answer
        finally:
            _maker["busy"] = False
            _maker["used"] = time.time()


def rest():
    """Stop the voice maker's program, if it is running, so its memory is free for the next picture or video."""
    with _maker_lock:
        proc = _maker["proc"]
        _maker.update(proc=None, answers=None)
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.stdin.close()                     # it ends by itself when its input closes
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def convert(src, voice, wav, steps=STEPS):
    """Say the line in the sound file `src` again in one of your own voices, into `wav` (24 kHz, one channel,
    16 bit, tidied like every line). It keeps the timing of `src`, so a clip filmed to that line still fits.
    Returns its length in seconds."""
    info = voice_info(voice)
    if not info:
        raise ValueError("That voice of yours is not there any more. Choose another one.")
    st = maker_state()
    if not st["ready"]:
        raise ValueError(st["why"])
    wav = Path(wav)
    made = wav.with_name(wav.stem + "_made.wav")
    try:
        _ask({"source": str(Path(src).resolve()), "target": str(_reference(voice).resolve()),
              "out": str(made.resolve()), "steps": int(steps), "cfg": CFG})
        if not made.exists():
            raise ValueError("The voice maker made nothing.")
        return prepare(made, wav)
    finally:
        made.unlink(missing_ok=True)
