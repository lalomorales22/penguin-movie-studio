"""worlds.py: Worlds. A place from a movie, played live: you steer the movie's own characters with the keyboard,
in the browser, and nothing is filmed while you play.

Take over (play.py) films what happens next, one move at a time: minutes of work for a few seconds of video. Worlds
is the other half of that idea, in real time and with no AI model running. So what is on the screen is not the
movie's pictures but a small 3D copy of them, built in code:

  - A world is data: a file in the worlds/ folder (plain.json is the black-sky plain of The Great Pour) that says
    what the ground is, what is in the sky, what floats around and where everyone starts. worlds/world.js builds
    the place from it with the three.js that is already in vendor/; nothing is downloaded.
  - Or a world is made from a movie's own picture: a "set", everything that can be seen from the spot where the
    film's camera stood, all the way round it, as two pictures (the colours, and how near everything is). Each has a
    folder in data/worlds/sets/ (world.json and the files it names), and worlds/set.js opens it. Making one is a job
    in the app's queue ("making a world" below): the picture model paints what lies round the shot's picture, which
    takes minutes, and world_maker.py does the rest in under two.
  - The characters are built in code too (worlds/cast.js): the Wellingtons, Randall and a beefcake, from balls and
    eggs, with paint cut from the owner's own paintings (worlds/paint/). A movie's character is matched to one of
    them by its name, else by the words of its look (built_for). Every other character with a picture in Characters
    comes in as a paper cutout of that picture (stand_for): lifted off its background, on a card that faces the
    camera, held up on a stick when the picture is a head and shoulders.
  - "Play it live" on a finished movie opens the page for the second the movie was paused at. moment() works out
    which shot that is and who is in it: from the clips when the app joined the movie (play.timeline), else, for a
    film put together outside the app (a film kit, whose shots list no clips), by cutting the movie evenly when
    all its shots last the same, else by matching the movie's frames to the shots' pictures in order (found_shots).
  - The page keeps the last minute of play as numbers, 60 steps a second: where the camera was and how everyone
    stood. "Save this play" stores that in data/worlds/plays/ as one file. Filming from it is a later stage.

The page asks for its own small state (/worlds/state); it never reads the app's big /api/state.
"""
import array
import copy
import errno
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import play

A = None  # the app (app.py), handed over by attach() when it starts

HERE = Path(__file__).resolve().parent
FILES = HERE / "worlds"      # the page's own files: the scripts, the built worlds, the paint
HZ = 60                      # steps a second in a saved play
PLAY_SECONDS = 180           # the longest play that is taken (the page keeps the last minute)
PLAY_BYTES = 16_000_000      # and the biggest, as it arrives
PLAY_NAME = re.compile(r"^play-\d{8}-\d{6}(?:-\d+)?\.json$")
FILE_NAME = re.compile(r"^(?:paint/)?[a-z0-9][a-z0-9\-]*\.(?:js|json|jpg|png)$")
SET_NAME = re.compile(r"^set-[a-z0-9]+(?:-[a-z0-9]+)*$")
SET_FILE = re.compile(r"^(set-[a-z0-9]+(?:-[a-z0-9]+)*)/([a-z0-9][a-z0-9\-]*\.(?:json|bin|jpg|png))$")
SHOWN = 12                   # saved plays listed on the page
_LOCK = threading.Lock()     # one play is written at a time, one folder for a new world is begun at a time

# Making a world from a shot's picture. The seconds were measured on an M4 with 24 GB on 14 December 2026: the painted
# picture took 8 to 12 minutes, everything after it under two.
PAINT_SECONDS = 640
FINISH_SECONDS = 110
SEED = 1717                  # the one both tested worlds were painted with; a second try at a shot takes the next one
AROUND = (2048, 1024)        # the size of the picture that is painted (world_maker.SMALL)
JOIN_LORA = "qwen_image_2_1_360_panorama_outpaint_lora_v0_1.safetensors"   # helps the two ends of it to meet
DEPTH_MODEL = "moge_2_vitl_normal_fp16.safetensors"                        # tells how far away everything is
EYE = 1.1                    # metres: how high the film's camera is taken to stand; a beefcake is one metre tall
ROOM = 20e9                  # bytes: on a Mac the picture model spills up to 13 GB onto the disk while it paints
# The stand-in (STORYBOARD_WORLD_STANDIN=1): nothing is painted and no model is used. A world is then a blurred copy of
# the shot's picture over flat ground, so that the page and the queue can be tried anywhere (windows/check.py does).
STANDIN = os.environ.get("STORYBOARD_WORLD_STANDIN") == "1"
STANDIN_WAIT = float(os.environ.get("STORYBOARD_WORLD_STANDIN_SECONDS") or 6)
_MAKER = {"proc": None}      # world_maker.py while it runs, for stop()

# Which built character (worlds/cast.js) plays a movie's character: by its name first, then by the words of its look.
BUILT = (
    ("huddle", ("wellington", "squonch"), ("huddle of", "blob creature", "dollop of")),
    ("randall", ("randall",), ("egg-shaped penguin",)),
    ("beefcake", ("beefcake",), ("poured acrylic", "poured paint")),
)


def attach(app):
    global A
    A = app


# ---------------------------------------------------------------- the built worlds

def worlds():
    """The worlds that can be played, in the order of their files: [{"id", "name", "about", "match"}]. A world is a
    .json file in the worlds/ folder whose "kind" is "world"."""
    out = []
    for f in sorted(FILES.glob("*.json")):
        try:
            w = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(w, dict) and w.get("kind") == "world":
            out.append({"id": f.stem, "name": str(w.get("name") or f.stem), "about": str(w.get("about") or ""),
                        "data": f"/worlds/{f.name}", "match": [str(x).lower() for x in w.get("match") or () if str(x).strip()]})
    return out


def sets_folder():
    return A.DATA / "worlds" / "sets"


def made():
    """The worlds made from a movie's own pictures, newest first. A folder counts once its world.json is there (it is
    written last) and the two pictures it names are too."""
    out = []
    if not sets_folder().is_dir():
        return out
    for d in sets_folder().iterdir():
        if not SET_NAME.match(d.name):
            continue
        try:
            w = json.loads((d / "world.json").read_text(encoding="utf-8"))
            files = [d / Path(str(w["ground"][k])).name for k in ("around", "nearness")]
            size = sum(f.stat().st_size for f in d.iterdir() if f.is_file())
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if w.get("kind") != "world" or not all(f.is_file() for f in files):
            continue
        src = w.get("from") if isinstance(w.get("from"), dict) else {}
        picture = Path(str((w.get("film") or {}).get("picture") or "")).name
        out.append({"id": d.name, "name": str(w.get("name") or d.name), "about": str(w.get("about") or ""),
                    "data": f"/worlds/sets/{d.name}/world.json", "made": w.get("made") or 0, "bytes": size,
                    "picture": f"/worlds/sets/{d.name}/{picture}" if picture and (d / picture).is_file() else None,
                    "project": str(src.get("project") or ""), "shot": str(src.get("shot") or ""),
                    "movie": str(src.get("movie") or ""), "number": src.get("number"), "laid_in": w.get("laid_in", True)})
    return sorted(out, key=lambda w: -w["made"])


def made_for(pid, sid):
    """The newest world made from this shot's picture, or None."""
    return next((w for w in made() if w["project"] == pid and w["shot"] == sid), None)


def change_set(name, b):
    """Another name for a made world, or another size for everyone in it (how high its camera is taken to stand: the
    higher, the smaller everyone is in the place)."""
    f = sets_folder() / name / "world.json"
    try:
        w = json.loads(f.read_text(encoding="utf-8"))
        ground = w["ground"]
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("That world is no longer there.")
    if "name" in b:
        w["name"] = one_line(b.get("name"), 60) or w.get("name") or name
    if "eye" in b:
        try:
            ground["eye"] = round(min(6.0, max(0.5, float(b["eye"]))), 3)
        except (TypeError, ValueError):
            raise ValueError("That is not a size.")
    A.atomic_write(f, w)
    return {"ok": True, "made": made(), "making": making()}


def remove_set(name):
    """Put a made world, or one that was never finished, into the app's trash folder."""
    d = sets_folder() / name
    with A.LOCK:
        mine = [j for j in A.S["jobs"] if j["kind"] == "world" and j.get("set") == name]
        if any(j["status"] == "running" for j in mine):
            raise ValueError("This world is being made right now. Stop it first.")
        if mine:
            A.S["jobs"] = [j for j in A.S["jobs"] if j not in mine]
            A.save_state()
    if d.is_dir():
        to_trash(d)
    return {"ok": True, "made": made(), "making": making()}


def to_trash(d):
    """Move a world's folder into the app's trash folder, whole or not at all. (shutil.move alone would copy it and then
    delete half of it when, on Windows, one of its files is still on its way to a page.)"""
    target, until = A.TRASH / f"{d.name}_{int(time.time())}", time.time() + 2
    while True:
        try:
            return os.rename(d, target)
        except OSError as e:
            if e.errno == errno.EXDEV:         # the trash folder is on another disk
                return shutil.move(str(d), str(target))
            if time.time() > until:
                A.log("worlds: could not remove", d.name, e)
                raise ValueError("This world is in use just now. Close the page that shows it and try again.")
            time.sleep(0.1)


def world_for(words):
    """(the world a shot is set in, True) when the shot's words name one of a world's places, else (the first
    world, False): for now every moment opens somewhere, and the page says so when it is not the right place."""
    all_worlds = worlds()
    low = " ".join((words or "").lower().split())
    for w in all_worlds:
        if any(m in low for m in w["match"]):
            return w["id"], True
    return (all_worlds[0]["id"] if all_worlds else ""), False


# ---------------------------------------------------------------- making a world from a shot's picture
#
# A world being made is a folder in data/worlds/sets/ from the start: still.png (a copy of the shot's picture) and
# recipe.json (what was asked for). The job adds painted.png, the one part that takes minutes, so a job that is
# stopped or fails after it carries on from there; world.json comes last, and with it the world counts as made.

def one_line(text, most):
    return " ".join(str(text or "").split())[:most].strip()


# words of a shot's description that are about someone, or about how the picture is made, not about the place
_SOMEONE = re.compile(r"\b(creatures?|characters?|penguins?|animals?|people|persons?|m[ae]n|wom[ae]n|boys?|girls?|child(?:ren)?|"
                      r"crowds?|herd|nobody|no one|he|she|his|her|close-ups?|closeups?|camera|lens|frame|picture|film still|"
                      r"photorealistic|35mm)\b", re.I)
# What can lie all the way round a shot: the land, the water, the sky, the street, the room. Whatever else a description
# names (a planet, a boat, three pianos) stands in the shot's picture already, and the picture model, told of it, may
# paint it a second time somewhere beside it.
_ROUND = re.compile(
    r"\b(?:plains?|grass|grassland|fields?|meadows?|lawn|park|gardens?|hills?|hillside|slopes?|mountains?|valley|canyon|desert|dunes?|"
    r"beach|shores?|coast|coastline|cliffs?|island|sea|ocean|lake|river|bay|harbou?r|swamp|forests?|woods?|woodland|jungle|trees|snow|"
    r"ice|sand|pebbles|rocks|ground|sky|skies|horizon|clouds|stars|fog|mist|streets?|road|highway|alley|city|town|village|square|"
    r"plaza|market|skyline|rooftops|houses|buildings|towers|courtyard|yard|docks?|pier|station|warehouse|factory|farm|ruins|room|"
    r"bedroom|boardroom|kitchen|office|study|hall|hallway|corridor|lobby|library|cabin|cave|tunnel|basement|attic|garage|workshop|"
    r"studio|shop|store|bar|cafe|diner|restaurant|church|temple|classroom|laboratory|lab|theat(?:er|re)|stage|arena|walls?|backdrop)\b", re.I)
_OPENS = re.compile(r"^(?:(?:late |early )?(?:at|by) (?:night|dawn|dusk|sunset|sunrise|noon|midnight)\s+)?"
                    r"(?:(?:on|in|at|inside|above|under|over|by|near|across|along|through|outside|between)\s+)?", re.I)
_SHOT_OF = re.compile(r"^(?:an? |the )?(?:[\w-]+ ){0,3}shot (?:at \w+ )?(?:of|shows|showing|inside) ", re.I)
_THING_ENDS = re.compile(r"\s(?:of|with|where|which|that|in|into|on|at|to|from|up|down|under|over|above|below|behind|beside|near|"
                         r"across|along|against|among|through|around|between|as|while|and|far)\s")
_NOT_ROUND = re.compile(r"^(?:no|its|his|her|their|\w+ing (?:a|an|the|its))\s|\b(?:is|are|was|were|has|have|except)\b|\bwall of (?!windows)|"
                        r"^(?:only |just )?the (?:sky|ground|floor|grass)$", re.I)
_SMALL_WORDS = {"a", "an", "the", "of", "in", "on", "at", "by", "to", "for", "from", "with", "and", "or", "under", "over",
                "made", "beside", "where", "its"}


def shared_start(text, others):
    """The length of what most of a movie's shots open with: its look, the same words in every shot."""
    if len(others) < 3:
        return 0
    ends = sorted((next((i for i, (a, b) in enumerate(zip(text, o)) if a != b), min(len(text), len(o))) for o in others),
                  reverse=True)
    n = ends[int(len(ends) * 0.6)]                        # as long as at least six of ten shots share it
    cut = max(text.rfind(c, 0, n) for c in (": ", ". ", "; "))
    return cut + 2 if cut > 0 else 0


def lies_round(text, names=()):
    """The pieces of a shot's description that say what kind of place it is in, and nothing that stands in it."""
    kept = []
    text = re.sub(r"(\w), (?=(?:[a-z]+, )*[a-z]+ and [a-z]+)", "\\1\0 ", text)         # "pink, lilac and mint" stays together
    for piece in re.split(r"[;:.,]\s+", text):
        piece = _SHOT_OF.sub("", re.sub(r"^(?:and|but|then) ", "", piece.replace("\0", ",").strip(" ;:.,")))
        piece = re.sub(r"^behind (?:it|them|him|her|us) | behind (?:it|them|him|her|us)$", "", piece, flags=re.I)
        piece = re.split(r"\s(?:with|where|which|that|while|as|is|are|and (?=(?:an?|the|one|two|three|no)\s))\s?", piece)[0]
        thing = _THING_ENDS.split(_OPENS.sub("", piece) + " ")[0].strip()      # "a pitch-black sky" of "... sky where the planet hangs"
        found = list(_ROUND.finditer(thing))
        after = thing[found[-1].end():].strip() if found else ""
        if not found or _NOT_ROUND.search(piece) or (after and not re.match(r"[a-z]+(?:ed|ing)\b", after)):   # (a wall calendar is no wall)
            continue
        piece = re.sub(r"\s(?:filled|covered|lined|lit|seen)$", "", piece)
        if not _SOMEONE.search(piece) and not any(re.search(r"\b" + re.escape(n) + r"\b", piece, re.I) for n in names) and piece not in kept:
            kept.append(piece)
    return one_line(", ".join(kept), 400)


def place_words(p, shot):
    """(words for what lies round a shot, a name for the place): a first suggestion, for the person to change. From the
    shot's description, without the look that all the movie's shots share."""
    text = " ".join((shot.get("text") or "").split())
    others = [" ".join((s.get("text") or "").split()) for s in p.get("shots") or [] if s.get("id") != shot.get("id")]
    text = text[shared_start(text, [o for o in others if o]):]
    words = lies_round(text, [w for c in p.get("cast") or [] for w in [(c.get("name") or "").strip()] if w])
    said = _OPENS.sub("", words.split(",")[0]).split()
    name, small = said[:6], [w.lower() in _SMALL_WORDS for w in said]
    if len(said) > 6 and not small[6] and any(small[2:6]):      # cut in the middle of something: end before it began
        name = name[:max(i for i in range(2, 6) if small[i])]
    while name and name[-1].lower() in _SMALL_WORDS:
        name.pop()
    name = " ".join(name)
    return words, (name[:1].upper() + name[1:]) if name else ""


FILL = "Fill the green areas to complete a seamless 360° equirectangular panorama."     # what the join helper listens for
KEEP = ("Keep the placed photo as it is, only aligning it with the surrounding scene. "
        "The left and right edges of the panorama join seamlessly.")


def around_text(words):
    """What the picture model is told. The frame is the one both tested worlds were painted with; what lies round the
    shot is the person's own words."""
    words = one_line(words, 1200).rstrip(" .;:,")
    return (f"{FILL} Fill the green area with the rest of the same place, in the same look, colors and light as the placed "
            f"photo{': ' + words if words else ''}. What lies below the horizon in the placed photo goes on to the left, to "
            "the right and behind the viewer and fills the whole lower half of the panorama, and its sky fills the whole "
            "upper half. One straight level horizon across the middle of the panorama. Nobody in the picture, no "
            f"creatures, no text. {KEEP}")


def around_graph(words, seed, picture, prefix):
    """The app's own picture job (qwen_graph) looking at the green canvas, with the join helper between the picture
    model and its cache, and the canvas shown to the model at about its full size."""
    g = A.qwen_graph(around_text(words), *AROUND, seed, prefix, [picture])
    g["5"] = {"class_type": "LoraLoaderModelOnly",
              "inputs": {"model": ["2", 0], "lora_name": JOIN_LORA, "strength_model": 0.8}}
    g["6"]["inputs"]["model"] = ["5", 0]
    g["7"]["inputs"]["resolution"] = 1024
    return g


def engine():
    """ComfyUI's folder: world_maker.py runs on its Python and uses its code for the distances. (Another folder can be
    named for a copy of the app that has no engine of its own, to try the page.)"""
    return Path(os.environ.get("STORYBOARD_WORLD_ENGINE") or A.models.COMFY_DIR)


def engine_python():
    venv = engine() / ".venv"
    return venv / "Scripts" / "python.exe" if A.models.WINDOWS else venv / "bin" / "python"


def why_not():
    """Why no world can be made on this computer yet, as one sentence for the person, or ""."""
    if STANDIN:
        return ""
    if not engine_python().exists():
        return f"The picture engine is not installed yet. Double-click {A.models.SETUP_FILE} in the app's folder."
    why = A.why_no("picture")
    if why:
        return why
    if not A.refs_available():
        return ("Making a world needs the prompt reader that comes with the Pictures kit: the one that can look at a "
                "picture. Open Models and download the Pictures kit.")
    missing = [A.models.KIT[k] for k in ("around", "depth") if not A.models.kit_ready(k)]
    if missing:
        size = sum(f["bytes"] for k in missing for f in k["files"])
        names = " and ".join(k["title"].split(": ")[-1].split(" (")[0] for k in missing)
        return (f"Making a world also needs {names}: {size / 1e6:.0f} MB to download. Open Models and press Download "
                "on the " + ("card" if len(missing) == 1 else "two cards") + " named Worlds.")
    return ""


def recipe_of(d):
    try:
        r = json.loads((d / "recipe.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return r if isinstance(r, dict) else None


def job_folder(job):
    name = str(job.get("set") or "")
    return sets_folder() / name if SET_NAME.match(name) else None


def start_making(b):
    """Queue a world from a shot's own picture: {"project", "shot", "horizon" (where it is in the picture: 0 the top,
    1 the bottom), "words" (what lies round it), "name"}."""
    pid, sid = str(b.get("project") or ""), str(b.get("shot") or "")
    with A.LOCK:
        p = copy.deepcopy(A.P.get(pid))
    if not p:
        raise ValueError("That project no longer exists.")
    i, s = A.find_shot(p, sid)
    if s is None:
        raise ValueError("That shot no longer exists.")
    picture = A.media_dir(pid) / s["image"] if s.get("image") else None
    if not picture or not picture.is_file():
        raise ValueError("This shot has no picture of its own, so there is nothing to make a world from.")
    why = why_not()
    if why:
        raise ValueError(why)
    try:
        horizon = round(float(b.get("horizon")), 4)
    except (TypeError, ValueError):
        raise ValueError("Say where the horizon is first: drag the line in the picture.")
    if not 0.05 <= horizon <= 0.95:
        raise ValueError("The horizon has to lie inside the picture.")
    with A.LOCK:
        if any(j["kind"] == "world" and j["project"] == pid and j["shot"] == sid and j["status"] in ("waiting", "running")
               for j in A.S["jobs"]):
            raise ValueError("This place is already being made into a world.")
    if not STANDIN and A.models.SYSTEM == "Darwin" and shutil.disk_usage(A.DATA).free < ROOM:
        raise ValueError(f"This computer's disk has only {shutil.disk_usage(A.DATA).free / 1e9:.0f} GB free. While the picture "
                         "model paints what lies round the shot it needs about 20 GB there. Make some room first.")
    stem = "set-" + re.sub(r"[^a-z0-9]", "", pid.lower()) + "-" + re.sub(r"[^a-z0-9]", "", sid.lower())
    with _LOCK:
        n = 1
        while (sets_folder() / (stem if n == 1 else f"{stem}-{n}")).exists():
            n += 1
        d = sets_folder() / (stem if n == 1 else f"{stem}-{n}")
        d.mkdir(parents=True)
    still = "still" + (picture.suffix.lower() if picture.suffix.lower() in (".png", ".jpg") else ".png")
    if picture.suffix.lower() == Path(still).suffix:
        shutil.copyfile(picture, d / still)
    else:
        play.grab(picture, 0, d / still)
    name = one_line(b.get("name"), 60) or f"Shot {i + 1}"
    if n > 1 and name in {w["name"] for w in made() + making() if w["project"] == pid and w["shot"] == sid}:
        name = f"{name[:56]} {n}"                          # the same place again: so the two can be told apart
    A.atomic_write(d / "recipe.json", {
        "project": pid, "shot": sid, "number": i + 1, "movie": p.get("name") or "", "picture": s["image"], "still": still,
        "name": name, "words": one_line(b.get("words"), 1200), "horizon": horizon,
        "shape": p.get("shape", "wide"), "seed": SEED + n - 1, "asked": round(time.time(), 3),
        "cast": [{"project": str(x.get("project") or pid), "id": str(x.get("id"))} for x in (b.get("cast") or [])
                 if isinstance(x, dict) and x.get("id")][:60] if isinstance(b.get("cast"), list) else None})
    with A.LOCK:
        if pid not in A.P:
            raise ValueError("That project no longer exists.")
        A.add_job(pid, sid, "world", set=d.name)
        A.save_state()
    return {"ok": True, "set": d.name, "made": made(), "making": making()}


def make_again(name):
    """Carry on with a world that was stopped or did not work: what was painted already is used again."""
    r = recipe_of(sets_folder() / name)
    if not r:
        raise ValueError("That world is no longer there.")
    with A.LOCK:
        mine = [j for j in A.S["jobs"] if j["kind"] == "world" and j.get("set") == name]
        if any(j["status"] in ("waiting", "running") for j in mine):
            raise ValueError("This world is already being made.")
        if r.get("project") not in A.P:
            raise ValueError("The movie this world belongs to was deleted, so it cannot be finished.")
        A.S["jobs"] = [j for j in A.S["jobs"] if j not in mine]
        A.add_job(r["project"], r.get("shot"), "world", set=name)
        A.save_state()
    return {"ok": True, "made": made(), "making": making()}


def making():
    """The worlds that are not finished: waiting in the app's queue, being made, or stopped."""
    out, now = [], time.time()
    if not sets_folder().is_dir():
        return out
    folders = [d for d in sets_folder().iterdir() if SET_NAME.match(d.name) and not (d / "world.json").is_file()]
    with A.LOCK:
        busy, ahead = [j for j in A.S["jobs"] if j["status"] in ("running", "waiting")], 0.0
        before = {}
        for j in sorted(busy, key=lambda j: j["status"] != "running"):        # the order they are made in
            v = A.job_view(j, now)
            before[j["id"]] = ahead
            ahead += v.get("remaining", v["estimate"])
        for d in folders:
            r = recipe_of(d)
            if not r:
                continue
            j = next((j for j in reversed(A.S["jobs"]) if j["kind"] == "world" and j.get("set") == d.name), None)
            v = A.job_view(j, now) if j else {"status": "cancelled"}
            phase = v.get("phase") or ""
            if phase.startswith("Step"):
                phase = "Painting everything round the shot: " + phase[0].lower() + phase[1:]
            picture = d / Path(str(r.get("still") or "-")).name
            out.append({"id": d.name, "name": str(r.get("name") or d.name), "movie": str(r.get("movie") or ""),
                        "project": str(r.get("project") or ""), "shot": str(r.get("shot") or ""), "number": r.get("number"),
                        "picture": f"/worlds/sets/{d.name}/{picture.name}" if picture.is_file() else None,
                        "asked": r.get("asked") or 0, "painted": (d / "painted.png").is_file(),
                        "job": j["id"] if j else None, "status": v["status"], "error": v.get("error") or "", "phase": phase,
                        "progress": v.get("progress"), "remaining": v.get("remaining"), "estimate": v.get("estimate"),
                        "ahead": round(before.get(j["id"], 0)) if j else None})
    return sorted(out, key=lambda w: w["asked"])


def making_facts():
    """What the page says before a world is asked for: can it be made here, how long it takes, and how the queue stands."""
    with A.LOCK:
        now, st = time.time(), A.S["settings"]
        views = [A.job_view(j, now) for j in A.S["jobs"] if j["status"] in ("waiting", "running")]
        return {"why_not": why_not(), "seconds": round(new_seconds()), "mode": st["mode"], "night_start": st["night_start"],
                "runs_now": A.allowed_to_run(), "jobs": len(views), "standin": STANDIN,
                "running": any(v["status"] == "running" for v in views),
                "ahead": round(sum(v.get("remaining", v["estimate"]) for v in views))}


# what app.py asks about a job of this kind (as it does with play.py's)

def label(job):
    p = A.P.get(job["project"]) or {}
    d = job_folder(job)
    for f in ("world.json", "recipe.json") if d else ():        # (a made world can have been given another name since)
        try:
            return f"World, “{json.loads((d / f).read_text(encoding='utf-8'))['name']}”: {p.get('name', '')}"
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return f"World (removed): {p.get('name', '')}"


def link(job):
    """Where a click on the job in the queue goes: the world when it is made, else the page that shows it coming."""
    d = job_folder(job)
    return f"/worlds?world={d.name}" if d and (d / "world.json").is_file() else "/worlds"


def blocked(job):
    """None = ready (see app.blocked)."""
    d = job_folder(job)
    r = recipe_of(d) if d else None
    return None if r and (d / Path(str(r.get("still") or "-")).name).is_file() else "This world was removed."


def new_seconds():
    return STANDIN_WAIT if STANDIN else (PAINT_SECONDS + FINISH_SECONDS) * A.S["calib"]["world"]


def estimate_job(job):
    d = job_folder(job)
    paints = job.get("paints", True) if job["status"] != "waiting" else not (d and (d / "painted.png").is_file())
    return new_seconds() if paints or STANDIN else FINISH_SECONDS


def calib_key(job):
    """Only a job that had the picture painted teaches how long the next one takes."""
    return None if STANDIN or not job.get("paints", True) else "world"


def run(job):
    """Make the world. Called by app.run_job inside the app's one heavy lock."""
    d = job_folder(job)
    r = recipe_of(d) if d else None
    if not r:
        raise A.JobFailed("This world was removed.")
    still = d / Path(str(r["still"])).name
    job.pop("painted_at", None)   # left from an earlier start, when the app was closed in the middle
    job["paints"] = not (d / "painted.png").is_file()
    if STANDIN:
        facts = standin(job, d, r, still)
    else:
        why = why_not()
        if why:
            raise A.JobFailed(why)
        files = {k: str(d / v) for k, v in (("canvas", "canvas.png"), ("painted", "painted.png"), ("around", "around.png"),
                                            ("nearness", "nearness.bin"))}
        files.update(still=str(still), horizon=r["horizon"], comfy=str(engine()),
                     model=str(engine() / "models" / "geometry_estimation" / DEPTH_MODEL))
        if job["paints"] or not (d / "canvas.png").is_file():
            job["stage"] = "Putting the shot’s picture in the middle of an empty one"
            maker(job, "canvas", files, d)
        if job["paints"]:
            paint(job, d, r)
            job["painted_at"] = time.time()
        make_room(job)
        facts = maker(job, "finish", files, d)
    A.atomic_write(d / "world.json", {
        "kind": "world", "name": r["name"], "about": "", "made": round(time.time(), 3),
        "ground": {"kind": "set", "around": "around.png", "nearness": "nearness.bin", **facts["ground"], "eye": EYE},
        "film": {**facts["film"], "picture": still.name}, "laid_in": facts["laid_in"], "fit": facts.get("fit"),
        "from": {k: r.get(k) for k in ("project", "shot", "number", "movie")}})
    for f in ("canvas.png", "job.json"):      # painted.png stays: the rest can be done again from it
        (d / f).unlink(missing_ok=True)
    # a place made anew: whoever was lifted out of the old picture is lifted out of the new one when it is next opened
    for f in list(d.glob("lift-*.png")) + list(d.glob("*-before-lift.*")):
        f.unlink(missing_ok=True)
    if (d / ROSTER).is_file():
        r = roster_of(d)
        r.pop("lifted", None)
        for x in r["cast"]:
            x.pop("lifted", None)
        save_roster(d, r)
    A.log(f"{job['id']}: world {d.name} made: {json.dumps({k: facts.get(k) for k in ('laid_in', 'fit', 'picture', 'took')})}")


def paint(job, d, r):
    """The picture engine paints everything round the shot: the part that takes minutes."""
    job["stage"] = "Starting the picture engine"
    A.ensure_comfy()
    job["stage"] = "Loading the picture model"
    folder_in = A.COMFY_DIR / "input"
    folder_in.mkdir(parents=True, exist_ok=True)
    name = f"storyboard_{job['id']}_around.png"
    leftovers = [folder_in / name]
    try:
        shutil.copyfile(d / "canvas.png", folder_in / name)
        produced = A.submit_and_wait(job, around_graph(r.get("words"), int(r.get("seed") or SEED), name, f"storyboard/{job['id']}"))
        leftovers.append(produced)
        shutil.copyfile(produced, d / "painted.png.tmp")
        os.replace(d / "painted.png.tmp", d / "painted.png")
    finally:
        for f in leftovers:
            f.unlink(missing_ok=True)


def make_room(job):
    """The distances take 5 to 7 GB for a minute. So other work in the picture engine (a film kit's, say) is waited for,
    and then the engine gives back the memory its models hold."""
    while True:
        if job.get("cancel"):
            raise A.JobCancelled()
        q = A.comfy_queue()
        if not q or not q.get("others"):
            break
        job["stage"] = "Waiting: the picture engine is busy with other work"
        time.sleep(3)
    if q:
        job["stage"] = "Making room in memory"
        A.free_engine_memory()
        time.sleep(4)          # the engine gets to it a moment later


def maker(job, what, files, d):
    """Run one of world_maker.py's two calls, pass on what it says it is doing, and return what it found."""
    (d / "job.json").write_text(json.dumps(files), encoding="utf-8")
    proc = subprocess.Popen([str(engine_python()), "-I", "-B", "-X", "utf8", str(HERE / "world_maker.py"), what, str(d / "job.json")],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
                            errors="replace")
    _MAKER["proc"] = proc
    answer, err = {}, []

    def listen():
        for line in proc.stdout:
            try:
                said = json.loads(line)
            except ValueError:
                continue
            if isinstance(said, dict):
                if said.get("stage"):
                    job["stage"] = str(said["stage"])
                answer.update(said)
    readers = [threading.Thread(target=listen, daemon=True), threading.Thread(target=lambda: err.extend(proc.stderr), daemon=True)]
    for t in readers:
        t.start()
    try:
        while proc.poll() is None:
            if job.get("cancel"):
                A.models.stop_process(proc)
                raise A.JobCancelled()
            time.sleep(0.25)
    finally:
        _MAKER["proc"] = None
    for t in readers:
        t.join(timeout=5)
    if proc.returncode != 0 or not answer.get("ok"):
        A.log(f"world_maker {what}:", "".join(err)[-3000:])
        raise A.JobFailed(answer.get("error") or "Working out the world stopped with an error. The details are in the app's log.")
    return answer


def stop():
    """The app is closing: do not leave world_maker.py behind."""
    A.models.stop_process(_MAKER["proc"], None)


def standin(job, d, r, still):
    """A world without any model: see STANDIN. Takes STANDIN_WAIT seconds, in steps the page can show, and can be stopped."""
    stages = ("Painting everything round the shot (stand-in)", "Laying the sharp picture back in (stand-in)",
              "Working out how far away everything is (stand-in)")
    for stage in stages:
        job["stage"] = stage
        until = time.time() + STANDIN_WAIT / len(stages)
        while time.time() < until:
            if job.get("cancel"):
                raise A.JobCancelled()
            time.sleep(0.1)
    w, h = A.SHAPES.get(r.get("shape"), A.SHAPES["wide"])["image"]
    done = subprocess.run([A.FFMPEG, "-y", "-v", "error", "-i", str(still), "-filter_complex",
                           "[0:v]split[a][c];[a]scale=1024:512,boxblur=30:2[b];[c]scale=256:-2[s];[b][s]overlay=(W-w)/2:(H-h)/2",
                           "-frames:v", "1", str(d / "around.png")], capture_output=True, text=True)
    if done.returncode != 0 or not (d / "around.png").is_file():
        raise A.JobFailed("The stand-in picture could not be made. " + done.stderr[-200:])
    W, H, most = 256, 128, 1.5
    near = array.array("H")          # flat ground: near is the sine of how far down it lies, and nothing is above it
    for j in range(H):
        near.extend([round(max(0.0, -math.sin((0.5 - (j + 0.5) / H) * math.pi)) / most * 65535)] * W)
    if sys.byteorder == "big":
        near.byteswap()
    (d / "nearness.bin").write_bytes(near.tobytes())
    return {"film": {"lens": 90.0, "tilt": 0.0, "turn": 0.0, "shape": round(w / h, 4)}, "laid_in": True,
            "ground": {"size": [W, H], "most": most}}


# ---------------------------------------------------------------- who plays whom

def built_for(name, look):
    """(which built character, how big beside the usual one) for a movie's character; (None, 1.0) when none of the
    built ones is like it."""
    n, l = (name or "").lower(), (look or "").lower()
    kind = (next((k for k, names, _ in BUILT if any(x in n for x in names)), None)
            or next((k for k, _, words in BUILT if any(x in l for x in words)), None))
    size, head = 1.0, l[:80]  # a look opens with what the character is: "a tiny baby creature", "an old, big chubby..."
    if kind == "beefcake":
        if re.search(r"\b(tiny|baby|half the size)\b", head):
            size = 0.6
        elif re.search(r"\b(big|large|giant|huge)\b", head[:40]):
            size = 1.3
    return kind, size


def cast_view(p, cast):
    """Who comes into the world. A character none of the built ones is like becomes a paper cutout of its own
    picture (stand_for), so every movie's characters can be played."""
    mdir = A.media_dir(p["id"])
    out = []
    for c in cast:
        kind, size = built_for(c.get("name"), c.get("look"))
        ref = c.get("ref")
        picture = f"/media/{p['id']}/{ref}" if ref and (mdir / ref).is_file() else None
        stand = None
        if not kind and picture:
            stand = stand_for(p, c)
            if stand:
                kind, size = "cutout", stand["height"]
        out.append({"id": c["id"], "name": (c.get("name") or "").strip(), "built": kind, "size": size,
                    "picture": picture, "stand": stand})
    return out


# ---------------------------------------------------------------- paper cutouts of a movie's own characters

STAND_HIGH = 640             # pixels: the height of a cutout's picture (the texture on the card)
HEIGHTS = (                  # metres, by the words that open a character's look; a beefcake is one metre tall
    (r"\b(baby|toddler|tiny|little (?:creature|animal|bird|dog|cat))\b", 0.8),
    (r"\b(child|kid|boy|girl|(?:[2-9]|1[0-3]|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen)[- ]year[- ]old)\b", 1.35),
    (r"\b(teen|teenager|(?:1[4-7]|fourteen|fifteen|sixteen|seventeen)[- ]year[- ]old)\b", 1.6),
    (r"\b(towering|giant|huge|enormous|monster|creature)\b", 2.1),
)


def stand_height(look):
    head = (look or "").lower()[:120]
    return next((h for pat, h in HEIGHTS if re.search(pat, head)), 1.75)


def stand_for(p, c):
    """A character's picture made into a paper cutout for Worlds: the figure lifted off its background (on a Mac, with
    the same Apple Vision tool that takes the background off a product photo) with a white paper edge, or where that
    cannot be done the whole picture as a card with a white border. Made once and kept beside the picture.
    -> {"url", "aspect" (width / height), "full" (a whole body: it stands on the ground; else a head and shoulders,
    held up on a stick), "cut", "height" (metres, the top of the head)}, or None."""
    mdir = A.media_dir(p["id"])
    ref = c.get("ref")
    if not ref or not (mdir / ref).is_file():
        return None
    out = mdir / f"{c['id']}_stand_{Path(ref).stem}.png"
    try:
        if not out.is_file() or out.stat().st_mtime < (mdir / ref).stat().st_mtime:
            make_stand(mdir / ref, out)
        from PIL import Image
        with Image.open(out) as im:
            w, h = im.size
            cut = im.info.get("cut") == "1"
    except Exception as e:  # noqa: BLE001 (a picture that cannot be read: no cutout, the character stays out)
        A.log("worlds: no cutout for", c.get("name"), repr(e))
        return None
    return {"url": f"/media/{p['id']}/{out.name}?v={int(out.stat().st_mtime)}", "aspect": round(w / h, 4),
            "full": cut and h / w > 1.75, "cut": cut, "height": stand_height(c.get("look"))}


def make_stand(src, out):
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
    from PIL.PngImagePlugin import PngInfo
    import ugc
    tmp = out.with_name(out.stem + "_lifted.png")
    cut = False
    try:
        cut = ugc.cut_out(src, tmp)
        with Image.open(tmp if cut else src) as im:
            im = im.convert("RGBA")
    finally:
        tmp.unlink(missing_ok=True)
    k = STAND_HIGH / im.height
    im = im.resize((max(8, round(im.width * k)), STAND_HIGH), Image.LANCZOS)
    edge = max(4, STAND_HIGH // 70)
    if cut:
        canvas = paper_edge(im, edge)
    else:     # the whole picture as a card: a white border with round corners
        canvas = Image.new("RGBA", (im.width + 4 * edge, im.height + 4 * edge), (0, 0, 0, 0))
        mask = Image.new("L", canvas.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, canvas.width - 1, canvas.height - 1), radius=3 * edge, fill=255)
        canvas.paste(Image.new("RGBA", canvas.size, (250, 248, 242, 255)), (0, 0), mask)
        canvas.alpha_composite(im, (2 * edge, 2 * edge))
    info = PngInfo()
    info.add_text("cut", "1" if cut else "0")
    part = out.with_name(out.stem + "_new.png")
    canvas.save(part, pnginfo=info)
    os.replace(part, out)


def paper_edge(im, edge):
    """A see-through figure with a white paper edge round it: its outline grown, under it."""
    from PIL import Image, ImageFilter
    alpha = im.getchannel("A").point(lambda v: 255 if v > 90 else 0)
    canvas = Image.new("RGBA", (im.width + 2 * edge, im.height + 2 * edge), (0, 0, 0, 0))
    grown = Image.new("L", canvas.size, 0)
    grown.paste(alpha, (edge, edge))
    grown = grown.filter(ImageFilter.MaxFilter(2 * edge + 1)).filter(ImageFilter.GaussianBlur(1))
    canvas.paste(Image.new("RGBA", canvas.size, (250, 248, 242, 255)), (0, 0), grown)
    canvas.alpha_composite(im, (edge, edge))
    return canvas


# ---------------------------------------------------------------- who is in a made world

# Every made world keeps its own cast in cast.json beside world.json: {"cast": [{"project", "id", "lifted"?}], "lifted": t}.
# It starts as the characters chosen when the world was made (the shot's, unless changed), and any character of any
# movie can be added later. A character the picture model painted into the place (it stood in the shot) is lifted out
# of the place's picture once: cut out with its own look from the film, the hole filled from round it, and that figure
# is then the one that is played ("lifted": the file in the world's folder), starting where it stood.
ROSTER = "cast.json"


def roster_of(d):
    """The cast list of a made world (its folder d): what was saved, else the characters of the shot it was made from."""
    try:
        r = json.loads((d / ROSTER).read_text(encoding="utf-8"))
        if isinstance(r.get("cast"), list):
            return r
    except (OSError, ValueError, AttributeError):
        pass
    r = {"cast": []}
    try:
        src = json.loads((d / "world.json").read_text(encoding="utf-8")).get("from") or {}
        rec = recipe_of(d) or {}
    except (OSError, ValueError):
        return r
    if isinstance(rec.get("cast"), list):
        r["cast"] = [{"project": str(x.get("project")), "id": str(x.get("id"))} for x in rec["cast"] if isinstance(x, dict)]
        return r
    with A.LOCK:
        p = copy.deepcopy(A.P.get(src.get("project")))
    if p:
        _, s = A.find_shot(p, src.get("shot"))
        if s:
            words = " ".join(f"{s.get('motion') or ''} {s.get('text') or ''}".split())
            r["cast"] = [{"project": p["id"], "id": c["id"]} for c in A.shot_cast(p, {"who": s.get("who"), "text": words})]
    return r


def save_roster(d, r):
    A.atomic_write(d / ROSTER, r)


def roster_view(d):
    """The cast of a made world as the page wants it (cast_view's items), the lifted ones first, once lifted."""
    r = roster_of(d)
    if "lifted" not in r and A.models.SYSTEM == "Darwin":
        try:
            lift_people(d, r)
        except Exception as e:  # noqa: BLE001 (the world plays on without it)
            A.log("worlds: lifting the characters out of", d.name, "did not work:", repr(e))
        r["lifted"] = round(time.time(), 3)
        save_roster(d, r)
    out, seen = [], set()
    with A.LOCK:
        projects = {x["project"]: copy.deepcopy(A.P.get(x["project"])) for x in r["cast"]}
    for x in r["cast"]:
        p = projects.get(x["project"])
        c = A.find_cast(p, x["id"]) if p else None
        if not c or (x["project"], x["id"]) in seen:
            continue
        seen.add((x["project"], x["id"]))
        v = cast_view(p, [c])[0]
        v["project"], v["movie"] = p["id"], p.get("name") or ""
        lift = x.get("lifted")
        if isinstance(lift, dict) and (d / str(lift.get("file"))).is_file():
            f = d / lift["file"]
            v["built"], v["stand"] = "cutout", {"url": f"/worlds/sets/{d.name}/{f.name}?v={int(f.stat().st_mtime)}",
                                                "aspect": lift["aspect"], "full": True, "cut": True, "height": 1.0,
                                                "at": lift["at"]}
            v["lifted"] = True
        out.append(v)
    return sorted(out, key=lambda v: not v.get("lifted"))


def everyone():
    """Every character of every movie that can come into a world (a built one, or one with a picture), by movie."""
    with A.LOCK:
        projects = [copy.deepcopy(p) for p in A.P.values() if p.get("cast") and (p.get("ugc") or {}).get("role") != "short"]
    out = []
    for p in sorted(projects, key=lambda p: (p.get("name") or "").lower()):
        mdir = A.media_dir(p["id"])
        chars = []
        for c in p.get("cast") or []:
            kind, _ = built_for(c.get("name"), c.get("look"))
            ref = c.get("ref")
            pic = f"/media/{p['id']}/{ref}" if ref and (mdir / ref).is_file() else None
            if kind or pic:
                chars.append({"id": c["id"], "name": (c.get("name") or "").strip() or "(no name)", "picture": pic, "built": kind})
        if chars:
            out.append({"project": p["id"], "movie": p.get("name") or "", "cast": chars})
    return out


def change_roster(name, b):
    """{"cast": [{"project", "id"}]}: who is in this made world from now on (the lifted ones keep their figures)."""
    d = sets_folder() / name
    if not (d / "world.json").is_file():
        raise ValueError("That world is no longer there.")
    want = b.get("cast")
    if not isinstance(want, list) or len(want) > 60:
        raise ValueError("That is not a list of characters.")
    r = roster_of(d)
    old = {(x["project"], x["id"]): x for x in r["cast"]}
    new = []
    with A.LOCK:
        for x in want:
            if not isinstance(x, dict):
                continue
            key = (str(x.get("project")), str(x.get("id")))
            p = A.P.get(key[0])
            if p and A.find_cast(p, key[1]) and key not in {(y["project"], y["id"]) for y in new}:
                new.append(old.get(key) or {"project": key[0], "id": key[1]})
    r["cast"] = new
    save_roster(d, r)
    return {"ok": True, "cast": roster_view(d)}


def _fill(a, known):
    """Fill the unknown part of a picture (or of the distances) from round it, smoothly: each half-size copy of it is
    filled first and the gaps take its colours (pull-push)."""
    import numpy as np
    w = known.astype(np.float32)
    a = a.astype(np.float32) * (w[..., None] if a.ndim == 3 else w)
    levels = []
    while min(w.shape) > 2:
        levels.append((a, w))
        h2, w2 = (w.shape[0] + 1) // 2 * 2, (w.shape[1] + 1) // 2 * 2
        pa = np.zeros((h2, w2) + a.shape[2:], np.float32); pa[:a.shape[0], :a.shape[1]] = a
        pw = np.zeros((h2, w2), np.float32); pw[:w.shape[0], :w.shape[1]] = w
        a = pa[0::2, 0::2] + pa[1::2, 0::2] + pa[0::2, 1::2] + pa[1::2, 1::2]
        w = pw[0::2, 0::2] + pw[1::2, 0::2] + pw[0::2, 1::2] + pw[1::2, 1::2]
        k = np.minimum(w, 1) / np.maximum(w, 1e-6)
        a = a * (k[..., None] if a.ndim == 3 else k)
        w = np.minimum(w, 1)
    full = a / np.maximum(w, 1e-6)[..., None] if a.ndim == 3 else a / np.maximum(w, 1e-6)
    from scipy import ndimage
    for la, lw in reversed(levels):
        zoom = (2, 2) + ((1,) if full.ndim == 3 else ())
        up = ndimage.zoom(full, zoom, order=1, mode="nearest", grid_mode=True)
        if up.shape[0] < lw.shape[0] or up.shape[1] < lw.shape[1]:
            up = np.pad(up, ((0, max(0, lw.shape[0] - up.shape[0])), (0, max(0, lw.shape[1] - up.shape[1])))
                        + (((0, 0),) if up.ndim == 3 else ()), mode="edge")
        up = up[:lw.shape[0], :lw.shape[1]]
        mine = la / np.maximum(lw, 1e-6)[..., None] if la.ndim == 3 else la / np.maximum(lw, 1e-6)
        m = lw[..., None] if la.ndim == 3 else lw
        full = mine * m + up * (1 - m)
    return full


def lift_people(d, r):
    """Cut the characters that stand in a made world's picture out of it (Apple Vision finds what stands out in the
    film's own view), give each to a character of the shot it was made from, fill the holes in the picture and in the
    distances, and keep the originals (*-before-lift). Changes r (the cast list) in place."""
    import numpy as np
    from PIL import Image
    from scipy import ndimage
    import ugc
    exe = ugc.cutout_tool()
    w = json.loads((d / "world.json").read_text(encoding="utf-8"))
    src = w.get("from") or {}
    with A.LOCK:
        p = copy.deepcopy(A.P.get(src.get("project")))
    shot_ids = set()
    if p:
        _, s = A.find_shot(p, src.get("shot"))
        if s:
            words = " ".join(f"{s.get('motion') or ''} {s.get('text') or ''}".split())
            shot_ids = {c["id"] for c in A.shot_cast(p, {"who": s.get("who"), "text": words})}
    chars = [c for c in (p or {}).get("cast") or [] if c["id"] in shot_ids and not built_for(c.get("name"), c.get("look"))[0]]
    if not exe or not chars:
        return
    g, film = w["ground"], w.get("film") or {}
    W, H = g["size"]
    around_f, near_f = d / Path(g["around"]).name, d / Path(g["nearness"]).name
    pic = np.asarray(Image.open(around_f).convert("RGB"))
    if pic.shape[:2] != (H, W):
        return
    near = np.frombuffer(near_f.read_bytes(), "<u2").reshape(H, W).astype(np.float32)
    # the film's own view: where the characters stood
    cx = int(W * (0.5 + float(film.get("turn") or 0) / 360)) % W
    half = int(W * min(150.0, float(film.get("lens") or 90)) / 360 * 0.7)
    x0, x1, y0, y1 = max(0, cx - half), min(W, cx + half), int(H * 0.15), int(H * 0.97)
    work = d / "lift-work"
    work.mkdir(exist_ok=True)
    try:
        Image.fromarray(pic[y0:y1, x0:x1]).save(work / "front.png")
        out = subprocess.run([str(exe), "--masks", str(work / "front.png"), str(work / "m")], capture_output=True, text=True, timeout=120)
        figures = []
        for i in range(1, int((out.stdout.strip() or "0").split()[-1]) + 1):
            m = np.asarray(Image.open(work / f"m_{i}.png").convert("L")).astype(np.float32) / 255
            ys, xs = np.nonzero(m > 0.5)
            if not len(xs):
                continue
            share = len(xs) / m.size
            bx0, bx1, by0, by1 = xs.min(), xs.max(), ys.min(), ys.max()
            touches = bx0 <= 1 or bx1 >= m.shape[1] - 2
            feet = y0 + by1
            if not (0.002 <= share <= 0.35) or touches or feet < H * 0.5:     # a figure stands on the ground in view
                continue
            full = np.zeros((H, W), np.float32)
            full[y0:y1, x0:x1] = m
            figures.append({"mask": full, "box": (x0 + bx0, y0 + by0, x0 + bx1, y0 + by1), "share": share})
        if not figures:
            return
        # which figure is which character: by their colours (hue weighted by how strong the colour is)
        def hues(rgb, weight):
            hsv = np.asarray(Image.fromarray(rgb.astype(np.uint8)).convert("HSV")).reshape(-1, 3).astype(np.float32)
            wt = weight.reshape(-1) * hsv[:, 1] / 255
            hst = np.bincount((hsv[:, 0] / 256 * 12).astype(int), weights=wt, minlength=12)[:12]
            return hst / (hst.sum() + 1e-6)
        for f_ in figures:
            bx0, by0, bx1, by1 = f_["box"]
            f_["hue"] = hues(pic[by0:by1 + 1, bx0:bx1 + 1], f_["mask"][by0:by1 + 1, bx0:bx1 + 1])
        mdir = A.media_dir(p["id"])
        pairs = []
        for c in chars:
            if not c.get("ref") or not (mdir / c["ref"]).is_file():
                continue
            ref = Image.open(mdir / c["ref"]).convert("RGBA")
            ref.thumbnail((256, 256))
            a = np.asarray(ref).astype(np.float32)
            hc = hues(a[..., :3], a[..., 3] / 255)
            for k, f_ in enumerate(figures):
                pairs.append((1 - np.minimum(hc, f_["hue"]).sum() - 0.05 * f_["share"], c["id"], k))
        pairs.sort()
        taken_c, taken_f, given = set(), set(), {}
        for cost, cid, k in pairs:
            if cid in taken_c or k in taken_f:
                continue
            taken_c.add(cid); taken_f.add(k); given[cid] = figures[k]
        if not given:
            return
        hole = np.zeros((H, W), bool)
        for cid, f_ in given.items():
            bx0, by0, bx1, by1 = f_["box"]
            pad = max(2, (bx1 - bx0) // 30)
            sx0, sy0, sx1, sy1 = max(0, bx0 - pad), max(0, by0 - pad), min(W, bx1 + pad + 1), min(H, by1 + pad + 1)
            rgba = np.dstack([pic[sy0:sy1, sx0:sx1], (np.clip(f_["mask"][sy0:sy1, sx0:sx1], 0, 1) * 255).astype(np.uint8)])
            im = Image.fromarray(rgba, "RGBA")
            k = STAND_HIGH / im.height
            im = im.resize((max(8, round(im.width * k)), STAND_HIGH), Image.LANCZOS)
            card = paper_edge(im, max(3, STAND_HIGH // 110))
            name = f"lift-{re.sub(r'[^a-z0-9]', '', cid.lower())}.png"
            card.save(d / name)
            # where it stood: its feet on the ground, how near that ground is, and how high its head is
            fx = (bx0 + bx1) / 2
            row = min(H - 1, by1 + 2)
            q = float(near[row, int(fx)]) * float(g["most"]) / 65535
            entry = {"file": name, "aspect": round(card.width / card.height, 4),
                     "at": {"u": round((fx + 0.5) / W, 5), "v_feet": round((by1 + 0.5) / H, 5), "v_top": round((by0 + 0.5) / H, 5),
                            "q": round(max(q, 1e-4), 6)}}
            for x in r["cast"]:
                if x["project"] == p["id"] and x["id"] == cid:
                    x["lifted"] = entry
                    break
            else:
                r["cast"].append({"project": p["id"], "id": cid, "lifted": entry})
            # the hole: the figure, grown a little, and a little more below it (its shadow on the ground)
            m = f_["mask"] > 0.25
            grow = max(3, (bx1 - bx0) // 25)
            m = ndimage.binary_dilation(m, iterations=grow)
            sh = np.zeros_like(m)
            sh[max(0, by1 - grow * 2):min(H, by1 + grow * 4), max(0, bx0 - grow * 2):min(W, bx1 + grow * 2)] = True
            hole |= m | sh
        for f in (around_f, near_f):     # the originals, once
            keep = f.with_name(f.stem + "-before-lift" + f.suffix)
            if not keep.exists():
                shutil.copyfile(f, keep)
        filled = ndimage.gaussian_filter(_fill(pic.astype(np.float32), ~hole), sigma=(2.5, 2.5, 0))
        noise = np.random.default_rng(7).normal(0, 2.0, filled.shape)      # a little grain, as the paint round it has
        pic2 = np.where(hole[..., None], np.clip(filled + noise, 0, 255), pic).astype(np.uint8)
        part = around_f.with_name(around_f.stem + "-new.png")
        Image.fromarray(pic2).save(part)
        os.replace(part, around_f)
        near2 = np.where(hole, _fill(near, ~hole), near)
        part = near_f.with_name(near_f.stem + "-new.bin")
        part.write_bytes(np.clip(np.round(near2), 0, 65535).astype("<u2").tobytes())
        os.replace(part, near_f)
        A.log(f"worlds: lifted {len(given)} of {len(figures)} figures out of {d.name}: "
              + ", ".join(next(c['name'] for c in chars if c['id'] == cid) for cid in given))
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------------------------------------------------------------- finding the shots in a film put together elsewhere

FIND_W, FIND_H, FIND_FPS = 24, 14, 2   # how small the movie's frames and the shots' pictures are compared, and how often
FIND_JUMP = 0.15                       # what going on to a later shot costs: fewer, longer stretches win
FIND_GOOD = 0.45                       # the mean unlikeness over the movie above which the found shots are not trusted


def shape_of(a):
    """A picture as numbers to compare: its brightness pattern, with the overall light and contrast taken out (the
    film's look, a grade or a faded colour, changes those but not where the light and dark parts are)."""
    import numpy as np
    g = a.astype(np.float32).mean(2)
    g = (g - g.mean()) / (g.std() + 8)
    v = g.ravel()
    return v / (np.linalg.norm(v) + 1e-6)


def found_shots(p, movie):
    """[(shot, None, start, seconds)] for a finished movie whose clips the app did not join (a film kit's film): every
    frame, two a second, is matched to the shot pictures in their order, each stretch to one shot, shots that are
    not in the film skipped. About ten seconds for a five-minute film, then kept in data/worlds/found/. None when
    the shots have no pictures or the film does not look like them."""
    try:
        import numpy as np
        from PIL import Image
    except ImportError:
        return None
    mdir = A.media_dir(p["id"])
    shots = [s for s in p.get("shots") or [] if s.get("image") and (mdir / s["image"]).is_file()]
    if len(shots) < 2:
        return None
    st = movie.stat()
    key = f"{movie.name}|{st.st_size}|{int(st.st_mtime)}|" + ",".join(f"{s['id']}:{s['image']}" for s in shots)
    keep = A.DATA / "worlds" / "found" / f"{p['id']}.json"
    by_id = {s["id"]: s for s in shots}
    try:
        old = json.loads(keep.read_text())
        if old.get("key") == key:
            return [(by_id[i], None, a, d) for i, a, d in old["stretches"]] if old.get("trusted") else None
    except (OSError, ValueError, KeyError):
        pass
    r = subprocess.run([A.FFMPEG, "-v", "error", "-i", str(movie), "-vf",
                        f"fps={FIND_FPS},scale={FIND_W}:{FIND_H}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, timeout=600)
    frames = np.frombuffer(r.stdout, np.uint8)
    n = len(frames) // (FIND_W * FIND_H * 3)
    if n < 2:
        return None
    frames = frames[:n * FIND_W * FIND_H * 3].reshape(n, FIND_H, FIND_W, 3)
    M = np.stack([shape_of(f) for f in frames])
    S = np.stack([shape_of(np.asarray(Image.open(mdir / s["image"]).convert("RGB").resize((FIND_W, FIND_H), Image.BOX)))
                  for s in shots])
    cost = 1 - M @ S.T                  # frames x shots
    k = len(shots)
    total = cost[0] + 0.02 * np.arange(k)
    back = np.zeros((n, k), dtype=np.int32)
    idx = np.arange(k)
    for i in range(1, n):
        # the best earlier shot to come from, for each shot: a running minimum over the ones before it
        prev = total
        best_at = np.zeros(k, dtype=np.int32)
        run = 0
        for j in range(1, k):
            if prev[j - 1] <= prev[run]:
                run = j - 1
            best_at[j] = run
        moved = np.concatenate([[np.inf], prev[best_at[1:]]]) + FIND_JUMP
        stay = prev <= moved
        total = cost[i] + np.where(stay, prev, moved)
        back[i] = np.where(stay, idx, best_at)
    j = int(np.argmin(total))
    path = [j]
    for i in range(n - 1, 0, -1):
        j = int(back[i][j])
        path.append(j)
    path.reverse()
    mean = float(np.mean([cost[i][j] for i, j in enumerate(path)]))
    length = n / FIND_FPS
    seconds = play.seconds_of(movie) or length
    scale = seconds / length
    stretches, start = [], 0
    for i in range(1, n + 1):
        if i == n or path[i] != path[start]:
            stretches.append([shots[path[start]]["id"], round(start / FIND_FPS * scale, 3), round((i - start) / FIND_FPS * scale, 3)])
            start = i
    trusted = mean <= FIND_GOOD
    try:
        keep.parent.mkdir(parents=True, exist_ok=True)
        keep.write_text(json.dumps({"key": key, "trusted": trusted, "unlike": round(mean, 4), "stretches": stretches}))
    except OSError:
        pass
    A.log(f"worlds: found {len(stretches)} shots in {p.get('name')!r} (unlike {mean:.3f}, {'trusted' if trusted else 'not trusted'})")
    return [(by_id[i], None, a, d) for i, a, d in stretches] if trusted else None


# ---------------------------------------------------------------- the moment a movie was paused at

def even_cut(p, total):
    """Seconds each shot lasts in a movie that was put together outside the app (a film kit: its shots list no
    clips), or 0 when that cannot be known. Such a film is cut evenly when all its shots last the same; the movie
    is then a little longer than the shots say (a 5-second clip is 121 frames), so the movie's own length counts."""
    shots = p.get("shots") or []
    try:
        lengths = {round(float(s.get("seconds") or 0), 3) for s in shots}
    except (TypeError, ValueError):
        return 0.0
    if not shots or len(lengths) != 1 or min(lengths) <= 0 or total <= 0:
        return 0.0
    said = len(shots) * lengths.pop()
    return total / len(shots) if abs(total - said) <= max(1.0, 0.03 * total) else 0.0


def moment(pid, at):
    """What a finished movie shows at a second of it: the shot, who is in it, and the world to open."""
    with A.LOCK:
        p = copy.deepcopy(A.P.get(pid))
    if not p:
        raise ValueError("That project no longer exists.")
    movie = play.movie_file(p)
    if not movie:
        raise ValueError("This project has no finished movie yet.")
    total = play.seconds_of(movie)
    try:
        at = max(0.0, min(float(at), total))
    except (TypeError, ValueError):
        at = 0.0
    shots = p.get("shots") or []
    shot, found, start, length = None, "", 0.0, 0.0
    tl = play.timeline(p, movie)
    if tl:  # the app joined this movie from the shots' clips
        shot, _, start, length = next((x for x in tl if at < x[2] + x[3] - 0.001), tl[-1])
        found = "clips"
    else:
        per = even_cut(p, total)
        if per:
            i = min(len(shots) - 1, int(at / per + 1e-6))
            shot, found, start, length = shots[i], "even", i * per, per
        else:  # a film kit's film with shots of many lengths: find them by their pictures
            tl = found_shots(p, movie)
            if tl:
                shot, _, start, length = next((x for x in tl if at < x[2] + x[3] - 0.001), tl[-1])
                found = "pictures"
    if shot:
        words = " ".join(f"{shot.get('motion') or ''} {shot.get('text') or ''}".split())
        cast = A.shot_cast(p, {"who": shot.get("who"), "text": words})
        mdir = A.media_dir(pid)
        picture = shot.get("image")
        shot_view = {"id": shot["id"], "number": next(i for i, s in enumerate(shots) if s["id"] == shot["id"]) + 1,
                     "of": len(shots), "start": round(start, 3), "seconds": round(length, 3),
                     "caption": (shot.get("caption") or "").strip(), "motion": (shot.get("motion") or "").strip(),
                     "picture": f"/media/{pid}/{picture}" if picture and (mdir / picture).is_file() else None}
        shot_view["words"], shot_view["place"] = place_words(p, shot)      # suggestions for making this place into a world
        own = made_for(pid, shot["id"])
        world, fits = (own["id"], True) if own else world_for(shot.get("text"))
        if own:   # a world made from this shot: its own cast list comes in
            return {"movie": {"id": pid, "name": p.get("name") or "", "url": f"/movie/{pid}/{movie.name}",
                              "seconds": round(total, 3), "shape": p.get("shape", "wide")},
                    "at": round(at, 3), "found": found, "shot": shot_view, "cast": roster_view(sets_folder() / own["id"]),
                    "world": world, "fits": fits, "made": True}
    else:  # the movie's time could not be matched to its shots: everyone in the movie is brought in
        cast, shot_view, own = p.get("cast") or [], None, None
        world, fits = world_for("")
    return {"movie": {"id": pid, "name": p.get("name") or "", "url": f"/movie/{pid}/{movie.name}",
                      "seconds": round(total, 3), "shape": p.get("shape", "wide")},
            "at": round(at, 3), "found": found, "shot": shot_view, "cast": cast_view(p, cast),
            "world": world, "fits": fits, "made": bool(own)}


# ---------------------------------------------------------------- saved plays

def folder():
    return A.DATA / "worlds" / "plays"


def plays():
    """The saved plays, newest first, with what the page shows of each."""
    try:
        index = json.loads((folder() / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = {}
    out = []
    for f in sorted(folder().glob("play-*.json"), reverse=True):
        about = index.get(f.name) if isinstance(index.get(f.name), dict) else {}
        out.append({"name": f.name, "url": f"/worlds/plays/{f.name}", "bytes": f.stat().st_size,
                    "saved": about.get("saved") or f.stat().st_mtime, "seconds": about.get("seconds"),
                    "world": about.get("world") or "", "who": about.get("who") or "", "movie": about.get("movie") or ""})
    return out


def number_row(x, n):
    """True for what one channel of a play may be: a number (it never changed), or a list of n numbers."""
    def ok(v):
        return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) < 1e7
    return ok(x) or (isinstance(x, list) and len(x) == n and all(ok(v) for v in x))


def save_play(handler, b):
    """Keep a play: the page sends the camera and every body, step by step, as columns of numbers."""
    if int(handler.headers.get("Content-Length") or 0) > PLAY_BYTES:
        raise ValueError("That play is too long to keep.")
    steps = b.get("steps")
    if not isinstance(steps, int) or isinstance(steps, bool) or not 1 <= steps <= HZ * PLAY_SECONDS or b.get("hz") != HZ:
        raise ValueError("That is not a play from the Worlds page.")
    camera, bodies = b.get("camera"), b.get("bodies")
    if not isinstance(camera, dict) or not isinstance(bodies, list) or not bodies or len(bodies) > 200:
        raise ValueError("That is not a play from the Worlds page.")
    rows = [camera] + [x.get("cols") if isinstance(x, dict) else None for x in bodies]
    if not all(isinstance(r, dict) and r and all(isinstance(k, str) and number_row(v, steps) for k, v in r.items())
               for r in rows):
        raise ValueError("That play did not arrive whole.")
    if b.get("world") not in {w["id"] for w in worlds() + made()}:
        raise ValueError("That play is from a world this app does not have.")
    now = time.time()
    b = dict(b, kind="penguin-worlds-play", version=1, saved=round(now, 3))
    text = json.dumps(b, separators=(",", ":"), ensure_ascii=False)
    movie = b.get("movie") if isinstance(b.get("movie"), dict) else {}
    with _LOCK:
        folder().mkdir(parents=True, exist_ok=True)
        stem = time.strftime("play-%Y%m%d-%H%M%S", time.localtime(now))
        name = next(n for n in [stem + ".json"] + [f"{stem}-{i}.json" for i in range(2, 1000)] if not (folder() / n).exists())
        tmp = folder() / (name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, folder() / name)
        try:
            index = json.loads((folder() / "index.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            index = {}
        index = {k: v for k, v in index.items() if (folder() / k).is_file()}
        index[name] = {"saved": round(now), "seconds": round(steps / HZ, 2), "world": b["world"],
                       "who": str(b.get("who") or "")[:80], "movie": str(movie.get("name") or "")[:120]}
        A.atomic_write(folder() / "index.json", index)
    A.log(f"worlds: kept a play of {steps / HZ:.1f} s as {name} ({len(text) // 1024} KB)")
    return {"ok": True, "name": name, "url": f"/worlds/plays/{name}", "bytes": len(text.encode()),
            "kept_in": str(folder()), "plays": plays()[:SHOWN]}


def remove_play(name):
    if not PLAY_NAME.match(name):
        raise ValueError("Unknown play.")
    with _LOCK:
        f = folder() / name
        if f.is_file():
            f.unlink()
        try:   # and its line in the list of what each play was
            index = json.loads((folder() / "index.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            index = None
        if isinstance(index, dict) and name in index:
            index.pop(name)
            A.atomic_write(folder() / "index.json", index)
    return {"ok": True, "plays": plays()[:SHOWN]}


# ---------------------------------------------------------------- what the page asks for

def view(query):
    """Everything the Worlds page needs, in one small answer. With ?movie=<project>&at=<seconds> it also says
    what that movie shows at that second (asked once, when the page opens from "Play it live")."""
    with A.LOCK:
        projects = [(pid, p.get("name") or "", p.get("movie")) for pid, p in A.P.items()]
    movies = [{"id": pid, "name": name} for pid, name, movie in projects
              if movie and (A.PROJECTS / pid / "exports" / Path(movie).name).is_file()]
    kept = plays()
    out = {"system": A.models.SYSTEM, "worlds": [{k: w[k] for k in ("id", "name", "about", "data")} for w in worlds()],
           "made": made(), "making": making(), "make": making_facts(),
           "plays": kept[:SHOWN], "plays_kept": len(kept), "plays_bytes": sum(x["bytes"] for x in kept),
           "kept_in": str(folder()), "movies": sorted(movies, key=lambda m: m["name"].lower()),
           "moment": None, "moment_error": ""}
    pid = (query.get("movie") or [""])[0]
    if pid:
        try:
            out["moment"] = moment(pid, (query.get("at") or ["0"])[0])
        except ValueError as e:
            out["moment_error"] = str(e)
    return out


# ---------------------------------------------------------------- web requests (app.Handler hands them over)

def handle_get(handler, path, query):
    """GET /worlds (the page), /worlds/state, /worlds/<a file of the page>, /worlds/plays/<a saved play>,
    /worlds/sets/<a made world>/<a file of it>. True when answered."""
    if path in ("/worlds", "/worlds/"):
        handler.send_file(HERE / "worlds.html")
    elif path == "/worlds/state":
        handler.send_json(view(query))
    elif path == "/worlds/cast":      # ?world=<a made world>: who is in it; and everyone who could be added
        name = (query.get("world") or [""])[0]
        d = sets_folder() / name
        handler.send_json({"cast": roster_view(d) if SET_NAME.match(name) and (d / "world.json").is_file() else None,
                           "everyone": everyone()})
    elif path == "/worlds/vendor/three.module.min.js":
        handler.send_file(HERE / "vendor" / "three.module.min.js")
    elif path.startswith("/worlds/plays/") and PLAY_NAME.match(path[len("/worlds/plays/"):]):
        handler.send_file(folder() / path[len("/worlds/plays/"):])
    elif path.startswith("/worlds/sets/") and SET_FILE.match(path[len("/worlds/sets/"):]):
        handler.send_file(sets_folder().joinpath(*path[len("/worlds/sets/"):].split("/")))
    elif path.startswith("/worlds/") and FILE_NAME.match(path[len("/worlds/"):]):
        handler.send_file(FILES / path[len("/worlds/"):])
    else:
        return False
    return True


def handle_post(handler, path, b):
    """POST /api/worlds/play (keep a play) and /api/worlds/play/<name>/remove; /api/worlds/make (make a shot's place into
    a world), /api/worlds/set/<a made world> (its name, the size of everyone in it), .../again and .../remove."""
    parts = [x for x in path.split("/") if x][2:]
    if not isinstance(b, dict):
        raise ValueError("Unknown request")
    if parts == ["play"]:
        return save_play(handler, b)
    if len(parts) == 3 and parts[0] == "play" and parts[2] == "remove":
        return remove_play(parts[1])
    if parts == ["make"]:
        return start_making(b)
    if len(parts) == 3 and parts[0] == "set" and SET_NAME.match(parts[1]) and parts[2] == "cast":
        return change_roster(parts[1], b)
    if 2 <= len(parts) <= 3 and parts[0] == "set" and SET_NAME.match(parts[1]):
        act = {2: change_set, 3: {"again": make_again, "remove": remove_set}.get(parts[-1])}[len(parts)]
        if act:
            return act(parts[1], b) if len(parts) == 2 else act(parts[1])
    raise ValueError("Unknown request")
