"""worlds.py: Worlds. A place from a movie, played live: you steer the movie's own characters with the keyboard,
in the browser, and nothing is filmed while you play.

Take over (play.py) films what happens next, one move at a time: minutes of work for a few seconds of video. Worlds
is the other half of that idea, in real time and with no AI model running. So what is on the screen is not the
movie's pictures but a small 3D copy of them, built in code:

  - A world is data: a file in the worlds/ folder (plain.json is the black-sky plain of The Great Pour) that says
    what the ground is, what is in the sky, what floats around and where everyone starts. worlds/world.js builds
    the place from it with the three.js that is already in vendor/; nothing is downloaded. A set made by an AI
    model (a 3D file) can be named in a world's data later; loading one is not built yet.
  - The characters are built in code too (worlds/cast.js): the Wellingtons, Randall and a beefcake, from balls and
    eggs, with paint cut from the owner's own paintings (worlds/paint/). A movie's character is matched to one of
    them by its name, else by the words of its look (built_for).
  - "Play it live" on a finished movie opens the page for the second the movie was paused at. moment() works out
    which shot that is and who is in it: from the clips when the app joined the movie (play.timeline), else, for a
    film put together outside the app (a film kit, whose shots list no clips), by cutting the movie evenly when
    all its shots last the same.
  - The page keeps the last minute of play as numbers, 60 steps a second: where the camera was and how everyone
    stood. "Save this play" stores that in data/worlds/plays/ as one file. Filming from it is a later stage.

The page asks for its own small state (/worlds/state); it never reads the app's big /api/state.
"""
import copy
import json
import os
import re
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
SHOWN = 12                   # saved plays listed on the page
_LOCK = threading.Lock()     # one play is written at a time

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
                        "match": [str(x).lower() for x in w.get("match") or () if str(x).strip()]})
    return out


def world_for(words):
    """(the world a shot is set in, True) when the shot's words name one of a world's places, else (the first
    world, False): for now every moment opens somewhere, and the page says so when it is not the right place."""
    all_worlds = worlds()
    low = " ".join((words or "").lower().split())
    for w in all_worlds:
        if any(m in low for m in w["match"]):
            return w["id"], True
    return (all_worlds[0]["id"] if all_worlds else ""), False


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
    mdir = A.media_dir(p["id"])
    out = []
    for c in cast:
        kind, size = built_for(c.get("name"), c.get("look"))
        ref = c.get("ref")
        out.append({"id": c["id"], "name": (c.get("name") or "").strip(), "built": kind, "size": size,
                    "picture": f"/media/{p['id']}/{ref}" if ref and (mdir / ref).is_file() else None})
    return out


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
    if shot:
        words = " ".join(f"{shot.get('motion') or ''} {shot.get('text') or ''}".split())
        cast = A.shot_cast(p, {"who": shot.get("who"), "text": words})
        mdir = A.media_dir(pid)
        picture = shot.get("image")
        shot_view = {"id": shot["id"], "number": next(i for i, s in enumerate(shots) if s["id"] == shot["id"]) + 1,
                     "of": len(shots), "start": round(start, 3), "seconds": round(length, 3),
                     "caption": (shot.get("caption") or "").strip(), "motion": (shot.get("motion") or "").strip(),
                     "picture": f"/media/{pid}/{picture}" if picture and (mdir / picture).is_file() else None}
        world, fits = world_for(shot.get("text"))
    else:  # the movie's time could not be matched to its shots: everyone in the movie is brought in
        cast, shot_view = p.get("cast") or [], None
        world, fits = world_for("")
    return {"movie": {"id": pid, "name": p.get("name") or "", "url": f"/movie/{pid}/{movie.name}",
                      "seconds": round(total, 3), "shape": p.get("shape", "wide")},
            "at": round(at, 3), "found": found, "shot": shot_view, "cast": cast_view(p, cast),
            "world": world, "fits": fits}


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
    if b.get("world") not in {w["id"] for w in worlds()}:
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
    out = {"system": A.models.SYSTEM, "worlds": [{k: w[k] for k in ("id", "name", "about")} for w in worlds()],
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
    """GET /worlds (the page), /worlds/state, /worlds/<a file of the page>, /worlds/plays/<a saved play>.
    True when answered."""
    if path in ("/worlds", "/worlds/"):
        handler.send_file(HERE / "worlds.html")
    elif path == "/worlds/state":
        handler.send_json(view(query))
    elif path == "/worlds/vendor/three.module.min.js":
        handler.send_file(HERE / "vendor" / "three.module.min.js")
    elif path.startswith("/worlds/plays/") and PLAY_NAME.match(path[len("/worlds/plays/"):]):
        handler.send_file(folder() / path[len("/worlds/plays/"):])
    elif path.startswith("/worlds/") and FILE_NAME.match(path[len("/worlds/"):]):
        handler.send_file(FILES / path[len("/worlds/"):])
    else:
        return False
    return True


def handle_post(handler, path, b):
    """POST /api/worlds/play (keep a play) and /api/worlds/play/<name>/remove."""
    parts = [x for x in path.split("/") if x][2:]
    if not isinstance(b, dict):
        raise ValueError("Unknown request")
    if parts == ["play"]:
        return save_play(handler, b)
    if len(parts) == 3 and parts[0] == "play" and parts[2] == "remove":
        return remove_play(parts[1])
    raise ValueError("Unknown request")
