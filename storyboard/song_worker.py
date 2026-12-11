"""The song listener: runs in the song tools' own Python (song-engine/venv, set up by songs.py), never inside the app.

    python song_worker.py <song file> <out folder> [language]

1. Demucs (htdemucs, MIT) takes the voice apart from the music: <out>/vocals.wav and <out>/backing.wav.
2. Whisper (large-v3-turbo, MIT) writes down what is sung or said in the voice alone, with the time of every word:
   <out>/words.json, [{"w": "hello", "start": 1.23, "end": 1.6}, ...].

Progress goes to standard output as JSON lines ({"stage": ...}, then {"ok": true} or {"error": ...}); everything the
tools themselves print goes to standard error, for the log.
"""
import json
import os
import sys

OUT = sys.stdout
sys.stdout = sys.stderr  # the tools' own printing goes to the log, never into the answers
RATE = 44100
WHISPER = "openai/whisper-large-v3-turbo"


def say(**kw):
    print(json.dumps(kw), file=OUT, flush=True)


def device():
    import torch
    return "mps" if torch.backends.mps.is_available() else "cpu"


def load(path):
    """The song as a float tensor [2, samples] at 44.1 kHz. ffmpeg reads any format (mp3, m4a, wav, ...)."""
    import subprocess
    import numpy as np
    import torch
    ff = os.environ.get("FFMPEG") or "ffmpeg"
    raw = subprocess.run([ff, "-v", "error", "-i", path, "-f", "f32le", "-ac", "2", "-ar", str(RATE), "-"],
                         capture_output=True, check=True).stdout
    a = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T.copy()
    return torch.from_numpy(a)


def separate(song, out):
    import soundfile as sf
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model
    say(stage="separating")
    model = get_model("htdemucs")
    model.eval()
    ref = song.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    x = ((song - mean) / std)[None]
    dev = device()
    try:
        with torch.no_grad():
            parts = apply_model(model, x, device=dev, split=True, overlap=0.25, progress=False)[0]
    except Exception as e:  # some Macs' graphics chips cannot run every step: the processor always can
        if dev == "cpu":
            raise
        print("demucs on", dev, "failed, using the processor:", e, flush=True)
        with torch.no_grad():
            parts = apply_model(model, x, device="cpu", split=True, overlap=0.25, progress=False)[0]
    parts = parts * std + mean
    vocals = parts[model.sources.index("vocals")]
    backing = song - vocals
    sf.write(os.path.join(out, "vocals.wav"), vocals.T.numpy(), RATE, subtype="PCM_16")
    sf.write(os.path.join(out, "backing.wav"), backing.T.numpy(), RATE, subtype="PCM_16")
    return vocals.mean(0).numpy()


def transcribe(vocals, out, language=None):
    import numpy as np
    import torch
    from transformers import pipeline
    import julius
    say(stage="transcribing")
    mono = julius.resample_frac(torch.from_numpy(np.ascontiguousarray(vocals)), RATE, 16000).numpy().astype(np.float32)
    dev = device()
    asr = pipeline("automatic-speech-recognition", model=WHISPER, device=dev,
                   torch_dtype=torch.float16 if dev == "mps" else torch.float32)
    kw = {"task": "transcribe"}
    if language:
        kw["language"] = language
    res = asr({"raw": mono, "sampling_rate": 16000}, return_timestamps="word", chunk_length_s=30, batch_size=4,
              generate_kwargs=kw)
    words = []
    for c in res.get("chunks") or []:
        w = (c.get("text") or "").strip()
        a, b = (c.get("timestamp") or (None, None))[:2]
        if not w or a is None:
            continue
        b = b if b is not None else a + 0.3
        words.append({"w": w, "start": round(float(a), 3), "end": round(float(max(b, a + 0.05)), 3)})
    # Whisper hears words in silence ("Thank you." at the end of a song): keep only words where the voice is heard
    # and Whisper stretches a word over the pause before (or after) it: move its start (end) to where the voice is
    # heard, on a 10 ms loudness curve
    hop = 160
    env = np.array([float(np.sqrt(np.mean(mono[i:i + hop] ** 2))) for i in range(0, len(mono) - hop + 1, hop)])
    top = float(np.percentile(env[env > 1e-5], 90)) if (env > 1e-5).any() else 0.0
    kept = []
    for x in words:
        a, b = int(x["start"] * 100), max(int(x["end"] * 100), int(x["start"] * 100) + 1)
        seg = env[a:b]
        if not (top and seg.size and float(seg.max()) >= 0.12 * top):
            continue
        on = np.nonzero(seg >= 0.12 * top)[0]
        x["start"], x["end"] = round((a + on[0]) / 100, 3), round(max((a + on[-1] + 1) / 100, (a + on[0]) / 100 + 0.05), 3)
        kept.append(x)
    with open(os.path.join(out, "words.json"), "w") as f:
        json.dump(kept, f)
    return kept


def main():
    path, out = sys.argv[1], sys.argv[2]
    language = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] else None
    os.makedirs(out, exist_ok=True)
    try:
        song = load(path)
        vocals = separate(song, out)
        words = transcribe(vocals, out, language)
        say(ok=True, words=len(words), seconds=round(song.shape[1] / RATE, 3))
    except Exception as e:
        import traceback
        traceback.print_exc()
        say(error=f"{type(e).__name__}: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
