#!/usr/bin/env python3
"""The voice maker's own program: it turns a spoken line into one of your voices with Seed-VC.

It runs in the voice maker's Python (voice-engine/venv), never in the app's. That is where Seed-VC lives: zero-shot
voice conversion by Plachtaa, GPL-3.0, fetched by the Models page at a fixed commit into voice-engine/seed-vc and used
as it is. This file only loads it and hands it one line at a time; the app (voices.py) talks to it through its input
and output, one line of JSON each way. Modeled on the user's own app Toon House, which drives Seed-VC the same way.

    python voice_engine.py fetch <voice-engine folder>   download the model files the speech model needs
    python voice_engine.py check <voice-engine folder>   load the Python parts, no model: a quick look that it works
    python voice_engine.py serve <voice-engine folder>   make lines until its input closes

A line to make:  {"source": wav, "target": wav, "out": wav, "steps": 25, "cfg": 0.7}
Its answer:      {"ok": true, "seconds": 3.2, "took": 4.1}   or   {"error": "what went wrong"}

The speech model (no pitch conditioning, 22,050 samples a second) is the one Seed-VC uses for talking. It copies the
timbre of the target voice and keeps the timing and the tune of the source line.

The top of this file holds only plain lists, so the app can read them without loading anything: what the Models page
installs (the Python parts and the model files) is written down here once.
"""
import json
import os
import sys
import time

# Seed-VC, at the commit the user's Toon House was built and tested with.
SEEDVC_REPO = "Plachtaa/seed-vc"
SEEDVC_COMMIT = "51383efd921027683c89e5348211d93ff12ac2a8"
# Of its files only these are needed to make speech (64 files, 0.5 MB); its examples and demos are left out.
SEEDVC_PARTS = ("inference.py", "hf_utils.py", "LICENSE", "modules/", "configs/")
SEEDVC_BYTES = 506073

PYTHON = "3.11"     # Seed-VC's pinned parts are made for Python 3.10 to 3.12
# The Python parts: Toon House's list, without what only singing and its other tools need (Demucs, Kokoro), plus two
# fixed versions: the newest accelerate and tensorboard no longer go with PyTorch 2.5.1 and protobuf 3.19.
NEEDS = ("torch==2.5.1", "torchaudio==2.5.1", "numpy==1.26.4", "scipy==1.13.1", "librosa==0.10.2",
         "huggingface-hub>=0.28.1,<1.0", "munch==4.0.0", "einops==0.8.0", "transformers==4.46.3", "soundfile==0.12.1",
         "pyyaml", "accelerate==1.15.0", "hydra-core==1.3.2", "python-dotenv", "descript-audio-codec==1.0.0",
         "tensorboard==2.20.0")
# Everything they bring with them, each at the version that was checked against them on 5 December 2026 (102 packages,
# 241 MB of downloads on an Apple silicon Mac). Installing within these keeps the download what the Models page says.
PINS = """absl-py==2.5.1 accelerate==1.15.0 antlr4-python3-runtime==4.9.3 argbind==0.3.9 asttokens==3.0.2 audioread==3.1.0
certifi==2026.11.20 cffi==2.1.1 charset-normalizer==3.5.3 cloudpickle==3.1.3 contourpy==1.3.3 cycler==0.12.1
decorator==5.3.2 descript-audio-codec==1.0.0 descript-audiotools==0.7.2 docstring-parser==0.18.0 einops==0.8.0
executing==2.3.0 ffmpy==1.0.0 filelock==4.3.3 fire==0.7.1 flatten-dict==0.6.0 fonttools==4.69.1 fsspec==2026.9.0
grpcio==1.86.0 hf-xet==1.8.0 huggingface-hub==0.36.2 hydra-core==1.3.2 idna==3.21 importlib-resources==7.1.0
ipython==9.19.1 ipython-pygments-lexers==1.2.0 jedi==0.20.1 jinja2==3.1.6 joblib==1.6.0 julius==0.2.8 kiwisolver==1.5.1
lazy-loader==0.6 librosa==0.10.2 llvmlite==0.50.0 markdown==3.11.4 markdown-it-py==4.3.0 markdown2==2.5.6
markupsafe==3.0.4 matplotlib==3.11.2 matplotlib-inline==0.2.2 mdurl==0.1.2 mpmath==1.3.0 msgpack==1.2.4 munch==4.0.0
narwhals==2.30.0 networkx==3.6.1 numba==0.68.1 numpy==1.26.4 omegaconf==2.3.1 packaging==26.4 parso==0.8.7
pexpect==4.9.0 pillow==13.0.0 platformdirs==4.14.9 pooch==1.9.0 prompt-toolkit==3.0.53 protobuf==3.19.6 psutil==7.2.2
ptyprocess==0.7.0 pure-eval==0.2.4 pycparser==3.12 pygments==2.21.0 pyloudnorm==0.2.0 pyparsing==3.3.3 pystoi==0.4.1
python-dateutil==4.0.0 python-dotenv==1.2.4 pyyaml==6.0.4 randomname==0.2.1 regex==2026.12.2 requests==2.34.2
rich==15.0.0 safetensors==0.8.0 scikit-learn==1.9.1 scipy==1.13.1 setuptools==84.2.1 soundfile==0.12.1 soxr==1.2.0
stack-data==0.6.3 sympy==1.13.1 tensorboard==2.20.0 tensorboard-data-server==0.7.2 termcolor==3.3.0 threadpoolctl==3.8.0
tokenizers==0.20.3 torch==2.5.1 torch-stoi==0.2.3 torchaudio==2.5.1 tqdm==4.70.1 traitlets==5.16.1 transformers==4.46.3
typing-extensions==4.16.0 tzdata==2026.6 urllib3==2.8.0 wcwidth==0.9.6 werkzeug==3.1.9""".split()
PACKAGE_BYTES = 241257307

# The model files the speech model loads, each from its Hugging Face repository at a fixed revision, into the folders
# Seed-VC looks in (relative to its own folder). (repo, revision, folder, [(file, bytes)], licence)
MODELS = (
    ("Plachta/Seed-VC", "257283f9f41585055e8f858fba4fd044e5caed6e", "checkpoints",
     (("DiT_seed_v2_uvit_whisper_small_wavenet_bigvgan_pruned.pth", 440312082),
      ("config_dit_mel_seed_uvit_whisper_small_wavenet.yml", 2289)), "GPL-3.0"),
    ("funasr/campplus", "e4b6ede7ce16997aff4ae69fbca1f0175e2afede", "checkpoints",
     (("campplus_cn_common.bin", 28036335),), "Apache-2.0"),
    ("nvidia/bigvgan_v2_22khz_80band_256x", "633ff708ed5b74903e86ff1298cf4a98e921c513", "checkpoints/hf_cache",
     (("config.json", 1405), ("bigvgan_generator.pt", 449228171)), "MIT"),
    ("openai/whisper-small", "973afd24965f72e36ca33b3055d56a652f456b4d", "checkpoints/hf_cache",
     (("config.json", 1967), ("generation_config.json", 3868), ("preprocessor_config.json", 184990),
      ("model.safetensors", 966995080)), "Apache-2.0"),
)
MODEL_BYTES = sum(size for *_, files, _lic in MODELS for _f, size in files)
MODEL_WHAT = {"Plachta/Seed-VC": "Seed-VC's speech model: makes the new voice",
              "openai/whisper-small": "Whisper small (OpenAI): hears what is said",
              "nvidia/bigvgan_v2_22khz_80band_256x": "BigVGAN (NVIDIA): turns the result into sound",
              "funasr/campplus": "CAM++ (FunASR): tells one voice from another"}
SEEDVC_FILES = 64
PYTHON_BYTES = 26776684      # Python 3.11.18 for Apple silicon (python-build-standalone), which uv fetches
TOTAL_BYTES = PYTHON_BYTES + SEEDVC_BYTES + PACKAGE_BYTES + MODEL_BYTES     # about 2.15 GB to download
DISK_BYTES = 3_100_000_000   # on disk once it is all installed (3.01 GB measured on 5 December 2026, then a few caches)


# Answers go to the real output; everything Seed-VC and its parts print goes to the log (standard error), so the app
# only ever reads answers.
OUT = sys.stdout


def say(**kw):
    print(json.dumps(kw), file=OUT, flush=True)


def note(*a):
    print("[voice maker]", *a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- fetch: the model files

def fetch(engine):
    """Download each model file at its fixed revision into the cache folder Seed-VC reads, and point the cache's
    "main" at that revision, so Seed-VC finds the files without going online."""
    from huggingface_hub import hf_hub_download
    svc = os.path.join(engine, "seed-vc")
    for repo, rev, folder, files, _lic in MODELS:
        cache = os.path.join(svc, folder)
        for name, size in files:
            path = hf_hub_download(repo_id=repo, filename=name, revision=rev, cache_dir=cache)
            if os.path.getsize(path) != size:
                raise SystemExit(f"{repo}/{name} came in at {os.path.getsize(path)} bytes, not {size}.")
            say(file=f"{repo}/{name}", bytes=size)
        ref = os.path.join(cache, "models--" + repo.replace("/", "--"), "refs", "main")
        os.makedirs(os.path.dirname(ref), exist_ok=True)
        with open(ref, "w") as f:
            f.write(rev)
    # transformers looks for this mark in the cache it reads (Seed-VC points it at checkpoints/hf_cache); without it,
    # offline, it writes a warning that its loads will likely fail (they do not: the cache is in today's form)
    with open(os.path.join(svc, "checkpoints", "hf_cache", "version.txt"), "w") as f:
        f.write("1")
    say(ok=True)


# ---------------------------------------------------------------- check: the Python parts load

def check(engine):
    svc = os.path.join(engine, "seed-vc")
    sys.path.insert(0, svc)
    os.chdir(svc)
    import torch
    import torchaudio  # noqa: F401
    import librosa  # noqa: F401
    import transformers  # noqa: F401
    import modules.commons  # noqa: F401   (Seed-VC's own parts, as inference.py loads them)
    import modules.length_regulator  # noqa: F401
    import modules.campplus.DTDNN  # noqa: F401
    import modules.bigvgan.bigvgan  # noqa: F401
    say(ok=True, torch=torch.__version__, device="mps" if torch.backends.mps.is_available() else "cpu")


# ---------------------------------------------------------------- serve: make lines

def memory_gb():
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
    except (ValueError, OSError, AttributeError):
        return 16.0


# Seed-VC fits the target voice and a slice of the line into one window. 30 seconds of it needs about 8 GB, so smaller
# computers use a shorter window and less of the target voice (Toon House's measured settings).
RAM = memory_gb()
WINDOW, REF_MAX = (15, 6) if RAM <= 9 else (22, 10) if RAM <= 17 else (30, 15)


def load_seedvc(svc):
    """Seed-VC's inference.py as a module, with its window set to WINDOW seconds (its file is left as it is)."""
    import types
    sys.path.insert(0, svc)
    os.chdir(svc)
    path = os.path.join(svc, "inference.py")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    needle = "max_context_window = sr // hop_length * 30"
    if needle not in src:
        raise RuntimeError("This is not the Seed-VC version the voice maker was made for (its window line is missing).")
    src = src.replace(needle, f"max_context_window = sr // hop_length * {WINDOW}")
    mod = types.ModuleType("inference")
    mod.__file__ = path
    exec(compile(src, path, "exec"), mod.__dict__)
    return mod


def keep_loaded(inference):
    """Seed-VC loads its models for every line it makes. Load them once and keep them for the lines that follow.
    On Apple silicon the vocoder is also run in short overlapping windows: on long stretches it hits a length limit
    of the graphics chip (Toon House's fix)."""
    import torch
    first = inference.load_models
    kept = {}

    def load_once(args):
        if "models" not in kept:
            t = time.time()
            r = list(first(args))
            vocoder, hop = r[3], 256
            if inference.device.type == "mps":
                size, ctx = 96, 8                  # each window's sound stays well under 65,536 samples

                def vocode(mel):
                    frames, outs = mel.shape[-1], []
                    for s in range(0, frames, size):
                        a, b = max(0, s - ctx), min(frames, s + size + ctx)
                        w = vocoder(mel[..., a:b].float()).cpu()
                        outs.append(w[..., (s - a) * hop:(s - a + min(size, frames - s)) * hop])
                    return torch.cat(outs, -1)
                r[3] = vocode
            kept["models"] = tuple(r)
            note(f"models loaded in {time.time() - t:.1f} s on {inference.device}")
        return kept["models"]
    inference.load_models = load_once


def serve(engine):
    import argparse
    import shutil
    import tempfile
    import soundfile as sf
    svc = os.path.join(engine, "seed-vc")
    inference = None
    note(f"ready; memory {RAM:.0f} GB, window {WINDOW} s, at most {REF_MAX} s of the target voice")
    for line in sys.stdin:
        if not line.strip():
            continue
        work = None
        try:
            job = json.loads(line)
            t = time.time()
            if inference is None:
                inference = load_seedvc(svc)
                keep_loaded(inference)
            work = tempfile.mkdtemp(prefix="line-", dir=engine)
            # the target voice: at most REF_MAX seconds of it (Seed-VC itself would take 25)
            ref, sr = sf.read(job["target"], dtype="float32")
            if ref.ndim > 1:
                ref = ref.mean(axis=1)
            target = os.path.join(work, "voice.wav")
            sf.write(target, ref[:int(sr * REF_MAX)], sr)
            source = os.path.join(work, "line.wav")
            shutil.copyfile(job["source"], source)
            out = os.path.join(work, "out")
            inference.main(argparse.Namespace(
                source=source, target=target, output=out, diffusion_steps=int(job.get("steps") or 25),
                length_adjust=1.0, inference_cfg_rate=float(job.get("cfg") or 0.7), f0_condition=False,
                auto_f0_adjust=False, semi_tone_shift=0, checkpoint=None, config=None, fp16=True))
            made = next(os.path.join(out, f) for f in os.listdir(out) if f.endswith(".wav"))
            shutil.move(made, job["out"])
            say(ok=True, seconds=round(sf.info(job["out"]).duration, 2), took=round(time.time() - t, 1))
        except Exception as e:
            import traceback
            traceback.print_exc()
            say(error=f"{type(e).__name__}: {e}"[-600:])
        finally:
            if work:
                shutil.rmtree(work, ignore_errors=True)
            try:
                import torch
                if torch.backends.mps.is_available():
                    torch.mps.empty_cache()
            except Exception:
                pass


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("fetch", "check", "serve"):
        raise SystemExit(__doc__)
    where = os.path.abspath(sys.argv[2])
    sys.stdout = sys.stderr
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    try:
        {"fetch": fetch, "check": check, "serve": serve}[sys.argv[1]](where)
    except SystemExit:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        say(error=f"{type(e).__name__}: {e}"[-600:])
        raise SystemExit(1)
