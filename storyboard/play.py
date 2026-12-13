"""play.py: Take over. Watch a finished movie, stop it anywhere, say what happens next, and the app films that
from the frame on the screen. Then steer again from the end of the new clip. Every move is kept as a branch, so one
movie can grow many endings, and any branch can be gone back to and steered another way.

What a video model can do here sets the shape of it. It makes a whole clip at once, minutes for a few seconds of
video, so this is a game of turns, not a game played live:

  - A move is a "turn": a clip of 2, 3 or 5 seconds made by the app's video model (whichever is chosen on the
    Models page) from the frame where the movie, or an earlier turn, was stopped. It is "Continue this scene" from
    any moment instead of from the end of a shot: the clip's first frame repeats the frame it was given, so it is
    dropped, and the light is kept as it was in that frame (scenes.carry_on).
  - The frame comes from the shot's own clip when the movie is the shots' clips joined in order and the two frames
    look alike (no captions or titles in it), else from the movie itself.
  - The turns are kept in projects/<id>/play/play.json with their clips beside it, apart from the shots, so the
    movie and its shots never change. Each turn knows where it starts: the movie or another turn ("parent"), and
    the second in it ("at").
  - A turn is made by the app's one queue (job kind "play"), one heavy job at a time like everything else. It goes
    in after the job that is running and after the turns already waiting, ahead of the rest of the queue.
  - Suggested moves: three quick ones made up here at once from the characters in the shot, and on request three
    from the local writing model (only while no picture or clip is being made: the two would not fit in memory
    together).
  - A path (the movie up to where it was taken over, then the turns one after another) can be saved as one movie
    file in the project's exports.

The stand-in: with STORYBOARD_PLAY_STANDIN=1 nothing is filmed and no model is used. A turn takes a piece of a clip
already on disk, starts it on the frame it was given and goes through everything else the same way, so the page and
the flow can be tried while the graphics chip is busy with other work. It never talks to ComfyUI or to the writing
model, and its time does not count toward the app's estimates.
"""
import hashlib
import json
import math
import os
import random
import re
import shutil
import subprocess
import time
from pathlib import Path

import scenes

A = None  # the app (app.py), handed over by attach() when it starts

STANDIN = os.environ.get("STORYBOARD_PLAY_STANDIN") == "1"
STANDIN_WAIT = float(os.environ.get("STORYBOARD_PLAY_STANDIN_SECONDS") or 12)  # how long a stand-in turn pretends to take
LENGTHS = (2, 3, 5)      # seconds a turn can last (the video models make at most 5 seconds in one go)
DEFAULT_LENGTH = 3
MOVE_MAX = 400           # characters in a written move
ENGINE_NAMES = {"wan": "Wan 2.2", "ltx": "LTX-2.5", "wan14": "Wan 2.2 A14B"}

_TREES = {}              # project id -> its play.json, as read
_SECONDS = {}            # file -> (modified, seconds): how long a clip lasts, asked once


def attach(app):
    global A
    A = app


# ---------------------------------------------------------------- where things are kept

def folder(pid):
    return A.PROJECTS / pid / "play"


def tree(pid):
    """The turns of a project: {"turns": {turn id: turn}}."""
    t = _TREES.get(pid)
    if t is None:
        try:
            t = json.loads((folder(pid) / "play.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            t = {}
        t.setdefault("turns", {})
        _TREES[pid] = t
    return t


def save_tree(pid):
    folder(pid).mkdir(parents=True, exist_ok=True)
    A.atomic_write(folder(pid) / "play.json", tree(pid))


def project(pid):
    p = A.P.get(pid)
    if not p:
        raise ValueError("That project no longer exists.")
    return p


def movie_file(p, name=None):
    """The finished movie, or None. name: an earlier version of it (a file in the project's exports), when it is
    still there: a branch is played and saved with the movie it was taken over from, also after the movie is joined
    again."""
    for n in (name, p.get("movie")):
        f = A.PROJECTS / p["id"] / "exports" / Path(n).name if n else None
        if f and f.is_file() and f.suffix.lower() == ".mp4":
            return f
    return None


def seconds_of(path):
    """How long a clip lasts (0 when it cannot be read), asked of ffprobe once per version of the file."""
    try:
        mtime = Path(path).stat().st_mtime
    except OSError:
        return 0.0
    hit = _SECONDS.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    s = A.media_seconds(path)
    _SECONDS[str(path)] = (mtime, s)
    return s


def turn_clip(pid, turn):
    f = folder(pid) / turn["video"] if turn.get("video") else None
    return f if f and f.is_file() else None


def path_to(t, tid):
    """The turns from the movie down to this one, first to last."""
    out = []
    while tid and tid in t["turns"] and len(out) < 500:
        out.append(t["turns"][tid])
        tid = t["turns"][tid].get("parent")
    return out[::-1]


def below(t, tid):
    """This turn and every turn that grows out of it."""
    out, todo = [], [tid]
    while todo:
        x = todo.pop()
        out.append(x)
        todo += [k for k, v in t["turns"].items() if v.get("parent") == x]
    return out


# ---------------------------------------------------------------- the moment that was taken over

def timeline(p, movie=None):
    """The movie as the app joined it, [(shot, clip, start, seconds)], or None when the movie is not the shots'
    clips joined in order (a film put together outside the app, or shots changed since it was joined)."""
    movie = movie or movie_file(p)
    if not movie:
        return None
    mdir = A.media_dir(p["id"])
    used = [s for s in p["shots"] if s.get("video") and (mdir / s["video"]).exists()]
    if not used:
        return None
    out, at = [], 0.0
    for s in used:
        f = mdir / s["video"]
        d = float(s.get("song_len") or 0) or seconds_of(f)  # a shot of a song is cut to its part of the song
        out.append((s, f, at, d))
        at += d
    total = seconds_of(movie)
    return out if abs(total - at) <= max(0.5, 0.01 * total) else None


def moment(p, at, movie=None):
    """(shot, its clip, seconds into the clip) for a second of the movie, or (None, None, None)."""
    tl = timeline(p, movie)
    if not tl:
        return None, None, None
    for s, f, start, d in tl:
        if at < start + d - 0.001:
            return s, f, max(0.0, at - start)
    s, f, start, d = tl[-1]
    return s, f, d


def _seek(at):
    """ffmpeg's -ss for the frame a paused player shows at `at` seconds: frame k is on screen from k/24 to (k+1)/24,
    and ffmpeg gives the first frame at or after the time it is asked for."""
    k = math.floor(max(0.0, at) * A.FPS + 1e-6)
    return f"{max(0.0, (k - 0.25) / A.FPS):.4f}"


def grab(video, at, out, size=None):
    """Write the frame shown at `at` seconds into the video (None: its last frame) to `out`; with size (w, h) it is
    scaled to fill that size and cropped in the middle."""
    seek = ["-sseof", "-1"] if at is None else ["-ss", _seek(at)]
    vf = (["-vf", f"scale={size[0]}:{size[1]}:force_original_aspect_ratio=increase,crop={size[0]}:{size[1]},setsar=1"]
          if size else [])
    keep = ["-update", "1"] if at is None else ["-frames:v", "1"]
    r = subprocess.run([A.FFMPEG, "-y", "-v", "error", *seek, "-i", str(video), *keep, *vf, str(out)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not Path(out).exists():
        raise ValueError("The frame could not be read from the video. " + r.stderr[-200:])


def _thumb(video, at):
    """The frame at `at`, 32 by 18 grey dots, to tell two frames apart."""
    r = subprocess.run([A.FFMPEG, "-v", "error", "-ss", _seek(at), "-i", str(video), "-frames:v", "1",
                        "-vf", "scale=32:18,format=gray", "-f", "rawvideo", "-"], capture_output=True)
    return r.stdout if len(r.stdout) == 32 * 18 else b""


def alike(a, b):
    """Two frames that differ by little more than a line of captions."""
    return bool(a) and len(a) == len(b) and sum(abs(x - y) for x, y in zip(a, b)) / len(a) < 14


# ---------------------------------------------------------------- the words for the video model

def context_shot(p, turn):
    _, s = A.find_shot(p, turn.get("shot")) if turn.get("shot") else (-1, None)
    return s


def turn_prompt(p, turn, engine):
    """The move first, then who is who, then (for a move straight out of the movie) the shot's own description, and the
    project's look: the same order and rules as a shot's words (app.video_prompt). A move from another move leaves the
    shot's description out: after a turn or two it no longer says what is in the picture, and words that disagree with
    the picture make the video model invent things."""
    s = context_shot(p, turn) or {}
    like = {"id": None, "camera": "", "motion": turn.get("words") or turn.get("move") or "",
            "text": s.get("text", "") if not turn.get("parent") else "", "who": s.get("who") or []}
    return A.video_prompt(p, like, engine="ltx" if engine == "ltx" else None)


def size_for(p, engine):
    shape = p.get("shape", "wide")
    if engine == "ltx":
        return A.LTX_VIDEO.get(shape, A.LTX_VIDEO["wide"])
    return A.SHAPES.get(shape, A.SHAPES["wide"])["video"]


def engine_label(p, engine=None, fast=None):
    engine = engine or A.video_engine()
    fast = A.is_fast(p) if fast is None else fast
    if engine == "wan":
        return "Wan 2.2 Fast" if fast else "Wan 2.2 (best quality)"
    return ENGINE_NAMES.get(engine, engine)


# ---------------------------------------------------------------- the queue

def label(job):
    p = A.P.get(job["project"]) or {}
    turn = tree(job["project"])["turns"].get(job.get("turn")) if p else None
    if not turn:
        return f"Your move (removed): {p.get('name', '(deleted project)')}"
    move = turn.get("move") or ""
    move = move if len(move) <= 48 else move[:46].rsplit(" ", 1)[0] + "…"
    return f"Your move, “{move}” ({turn.get('seconds', DEFAULT_LENGTH)} s): {p['name']}"


def blocked(job):
    """None = ready (see app.blocked)."""
    p = A.P.get(job["project"])
    turn = tree(job["project"])["turns"].get(job.get("turn")) if p else None
    if not turn:
        return "This move was removed."
    if not (folder(p["id"]) / turn.get("frame", "-")).is_file():
        return "The frame this move starts from is missing."
    return None


def estimate_job(job):
    """Seconds this turn takes on this computer: the app's own estimate for a video of its length, corrected by how
    past videos went (app.estimate). A stand-in turn says what the real one would take."""
    p = A.P.get(job["project"]) or {}
    waiting = job["status"] == "waiting"
    engine = A.video_engine() if waiting else job.get("engine") or "wan"
    fast = A.is_fast(p) if waiting else bool(job.get("fast"))
    return A.estimate("video", p.get("shape", "wide"), int(job.get("seconds") or DEFAULT_LENGTH), fast, engine=engine)


def calib_key(job):
    """Which of the app's time corrections a finished turn teaches (a stand-in teaches none)."""
    if job.get("standin") or STANDIN:
        return None
    engine = job.get("engine") or "wan"
    if engine in ("ltx", "wan14"):
        return "video_" + engine
    return "video_fast" if job.get("fast") else "video"


def queue_turn(pid, tid, seconds):
    """Put a turn in the queue: behind the job that is running and the turns already waiting, ahead of the rest."""
    job = {"id": A.new_id("j"), "project": pid, "shot": None, "kind": "play", "status": "waiting",
           "created": time.time(), "attempts": 0, "turn": tid, "seconds": seconds, "standin": STANDIN}
    jobs = A.S["jobs"]
    at = next((i for i, j in enumerate(jobs) if j["status"] == "waiting" and j["kind"] != "play"), len(jobs))
    jobs.insert(at, job)
    return job


def job_of(turn):
    return next((j for j in A.S["jobs"] if turn.get("job") and j["id"] == turn["job"]), None)


# ---------------------------------------------------------------- making a turn (run by the app's worker)

def run_turn(job):
    """Film one turn: the move, from the frame it starts on. Called by app.run_job inside the app's one heavy lock."""
    pid = job["project"]
    with A.LOCK:
        p = A.P.get(pid)
        turn = tree(pid)["turns"].get(job.get("turn")) if p else None
        if not turn:
            raise A.JobFailed("This move was removed.")
        engine = A.video_engine()
        fast = A.is_fast(p)
        seconds = int(turn.get("seconds") or DEFAULT_LENGTH)
        job.update(engine=engine, fast=fast, seconds=seconds, standin=STANDIN)
        text = turn_prompt(p, turn, engine)
        seed = int(turn.get("seed") or 1)
        frame = folder(pid) / turn["frame"]
        w, h = size_for(p, engine)
        tid = turn["id"]
    if not STANDIN:
        why = A.why_no("video")
        if why:  # in plain words, before the engine answers with a list of file names
            raise A.JobFailed(why)
        A.ensure_comfy()
    fps = A.WAN14_FPS if engine == "wan14" else A.FPS
    leftovers = []
    try:
        if STANDIN:
            produced = standin_clip(job, p, turn, frame, seconds, w, h, leftovers)
        else:
            input_dir = A.COMFY_DIR / "input"
            input_dir.mkdir(parents=True, exist_ok=True)
            start_name = f"storyboard_{job['id']}_0.png"
            leftovers.append(input_dir / start_name)
            grab(frame, 0, input_dir / start_name, (w, h))  # the frame, at the size the video model films at
            prefix = f"storyboard/{job['id']}"
            if engine == "ltx":
                graph = A.ltx_graph(text, w, h, A.video_frames(seconds), seed, prefix, start_name)
            elif engine == "wan14":
                graph = A.wan14_graph(text, w, h, seconds * A.WAN14_FPS + 1, seed, prefix, start_name)
            else:
                graph = A.wan_graph(text, w, h, A.video_frames(seconds), seed, prefix, start_name, fast=fast)
            produced = A.submit_and_wait(job, graph)
            leftovers.append(produced)
        work = folder(pid) / f"{tid}_work.mp4"
        leftovers.append(work)
        try:
            note = scenes.carry_on(produced, work, fps, True)
        except ValueError as e:
            raise A.JobFailed(str(e))
        tag = "stand-in" if STANDIN else A.ENGINE_TAGS.get(engine, "Wan2.2-5B")
        name = f"{tid}_clip_{tag}.mp4"
        with A.LOCK:
            turn = tree(pid)["turns"].get(tid)
            if not turn:
                raise A.JobFailed("This move was removed while it was being filmed.")
            shutil.move(str(work), str(folder(pid) / name))
            turn.update(video=name, finished=time.time(), engine=engine, fast=fast, standin=STANDIN, words_used=text)
            turn.pop("error", None)
            save_tree(pid)
        A.log(f"{job['id']}: move {tid} filmed: {note}")
    finally:
        for f in leftovers:
            Path(f).unlink(missing_ok=True)


def standin_clip(job, p, turn, frame, seconds, w, h, leftovers):
    """No model: a piece of a clip already on disk stands in for the new one. It starts on the frame it was given, as
    a real clip does, takes STANDIN_WAIT seconds in four steps the page can show, and can be stopped."""
    pid = p["id"]
    mdir = A.media_dir(pid)
    pool = [mdir / s["video"] for s in p["shots"] if s.get("video") and (mdir / s["video"]).is_file()]
    pool = pool or [f for f in (movie_file(p),) if f]
    if not pool:
        raise A.JobFailed("The stand-in has no clip to reuse in this project.")
    pick = int(hashlib.sha1(turn["id"].encode()).hexdigest(), 16)
    src = pool[pick % len(pool)]
    length = seconds_of(src)
    start = (pick // 7) % max(1, int(length - seconds)) if length > seconds + 1 else 0
    fake, steps, first = "standin-" + job["id"], 4, time.time()
    job["prompt_id"] = fake
    try:
        for k in range(1, steps + 1):
            until = time.time() + STANDIN_WAIT / steps
            while time.time() < until:
                if job.get("cancel"):
                    raise A.JobCancelled()
                time.sleep(0.25)
            A.PROGRESS[fake] = (k, steps, first, time.time(), 1)
    finally:
        A.PROGRESS.pop(fake, None)
    out = folder(pid) / f"{job['id']}_standin.mp4"
    leftovers.append(out)
    fill = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps={A.FPS}"
    r = subprocess.run([A.FFMPEG, "-y", "-v", "error", "-loop", "1", "-t", "0.2", "-i", str(frame),
                        "-stream_loop", "-1", "-ss", f"{start:.3f}", "-t", str(seconds), "-i", str(src), "-filter_complex",
                        f"[0:v]{fill},trim=end_frame=1,setpts=PTS-STARTPTS[a];[1:v]{fill},setpts=PTS-STARTPTS[b];"
                        "[a][b]concat=n=2:v=1:a=0[v]", "-map", "[v]", "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-r", str(A.FPS), "-crf", "18", str(out)], capture_output=True, text=True)
    if r.returncode != 0 or not out.exists():
        raise A.JobFailed("The stand-in clip could not be made. " + r.stderr[-200:])
    return out


# ---------------------------------------------------------------- what the page asks for

def start_turn(pid, b, again=None):
    """A new turn from the movie or from another turn, at a second in it, with a move. `again`: a new take of that
    turn (same start, same move, another seed)."""
    p = project(pid)
    t = tree(pid)
    if again:
        old = t["turns"].get(again)
        if not old:
            raise ValueError("That move is no longer there.")
        b = {"from": old.get("parent") or "movie", "at": old.get("at"), "move": old.get("move"),
             "words": old.get("words"), "seconds": old.get("seconds"), "movie": old.get("movie")}
    move = " ".join(str(b.get("move") or "").split())[:MOVE_MAX]
    if not move:
        raise ValueError("Say what happens next first, or pick one of the ideas.")
    words = " ".join(str(b.get("words") or "").split())[:MOVE_MAX] or move
    try:
        seconds = int(b.get("seconds") or DEFAULT_LENGTH)
    except (TypeError, ValueError):
        seconds = DEFAULT_LENGTH
    seconds = seconds if seconds in LENGTHS else DEFAULT_LENGTH
    src = str(b.get("from") or "movie")
    try:
        at = float(b.get("at")) if b.get("at") is not None else None
    except (TypeError, ValueError):
        at = None
    tid = A.new_id("t")
    folder(pid).mkdir(parents=True, exist_ok=True)
    frame = folder(pid) / f"{tid}_start.png"
    movie = None
    if src == "movie":
        movie = movie_file(p, b.get("movie"))
        if not movie:
            raise ValueError("This project has no finished movie to take over yet.")
        length = seconds_of(movie)
        at = min(max(0.0, at if at is not None else length), length)
        shot, clip, off = moment(p, at, movie)
        cl = seconds_of(clip) if clip else 0.0
        if clip and alike(_thumb(movie, min(at, max(0.0, length - 0.05))), _thumb(clip, min(off, max(0.0, cl - 0.05)))):
            # the shot's own clip: the same frame without captions or titles (a shot of a song ends where its part
            # of the song ends, before the end of its clip)
            grab(clip, None if off >= cl - 0.5 / A.FPS else off, frame)
            source = "clip"
        else:
            grab(movie, None if at >= length - 0.5 / A.FPS else at, frame)
            source = "movie"
        parent, shot_id = None, shot["id"] if shot else None
    else:
        with A.LOCK:
            par = t["turns"].get(src)
        clip = turn_clip(pid, par) if par else None
        if not clip:
            raise ValueError("That move has not been filmed yet, so it cannot be taken over.")
        length = seconds_of(clip)
        at = min(max(0.0, at if at is not None else length), length)
        grab(clip, None if at >= length - 0.5 / A.FPS else at, frame)
        parent, shot_id, source = par["id"], par.get("shot"), "turn"
    with A.LOCK:
        turn = {"id": tid, "parent": parent, "at": round(at, 3), "move": move, "words": words, "seconds": seconds,
                "shot": shot_id, "frame": frame.name, "source": source, "seed": random.getrandbits(31),
                "created": time.time()}
        if movie:
            turn["movie"] = movie.name   # the movie it was taken over from (a later join makes a new file)
        job = queue_turn(pid, tid, seconds)
        turn["job"] = job["id"]
        t["turns"][tid] = turn
        save_tree(pid)
        A.save_state()
    A.log(f"take over: {p['name']}: {move!r} from {src} at {at:.2f}s ({source} frame)")
    return {"turn": tid}


def retry_turn(pid, tid):
    """Queue a turn that failed or was stopped once more (the same move, the same frame)."""
    project(pid)
    with A.LOCK:
        turn = tree(pid)["turns"].get(tid)
        if not turn:
            raise ValueError("That move is no longer there.")
        if turn_clip(pid, turn):
            raise ValueError("That move is already filmed. Use “Film it again” for another take.")
        job = job_of(turn)
        if job and job["status"] in ("waiting", "running"):
            return {"ok": True}
        turn["job"] = queue_turn(pid, tid, int(turn.get("seconds") or DEFAULT_LENGTH))["id"]
        save_tree(pid)
        A.save_state()
    return {"ok": True}


def stop_turn(pid, tid):
    with A.LOCK:
        turn = tree(pid)["turns"].get(tid)
        job = job_of(turn) if turn else None
        if job and job["status"] == "running":
            job["cancel"] = True
        elif job and job["status"] == "waiting":
            job["status"] = "cancelled"
            job["finished"] = time.time()
        A.save_state()
    return {"ok": True}


def remove_turn(pid, tid):
    """Take a turn and every turn that grows out of it off the tree. Their files go to play/removed/, nothing is
    deleted."""
    project(pid)
    with A.LOCK:
        t = tree(pid)
        if tid not in t["turns"]:
            return {"ok": True}
        gone = below(t, tid)
        for x in gone:
            turn = t["turns"].pop(x)
            job = job_of(turn)
            if job and job["status"] == "running":
                job["cancel"] = True
            elif job and job["status"] == "waiting":
                job["status"] = "cancelled"
                job["finished"] = time.time()
            for key in ("video", "frame"):
                f = folder(pid) / turn[key] if turn.get(key) else None
                if f and f.is_file():
                    (folder(pid) / "removed").mkdir(exist_ok=True)
                    shutil.move(str(f), str(folder(pid) / "removed" / f.name))
        save_tree(pid)
        A.save_state()
    return {"ok": True, "removed": len(gone)}


def save_path(pid, tid):
    """The movie up to where it was taken over, then every turn of this path, as one movie file in the project's
    exports. The movie's own sound plays up to that point and fades out; the turns have no sound of their own."""
    p = project(pid)
    with A.LOCK:
        t = tree(pid)
        steps = path_to(t, tid)
        if not steps:
            raise ValueError("That move is no longer there.")
        clips = [turn_clip(pid, x) for x in steps]
        if not all(clips):
            raise ValueError("Every move on this path has to be filmed first.")
        cuts = [x["at"] for x in steps]  # where each piece is left: the movie at the first turn's start, and so on
        movie = movie_file(p, steps[0].get("movie"))
    if not movie:
        raise ValueError("This project has no finished movie.")
    pieces = [(movie, cuts[0])] + [(c, cuts[n + 1] if n + 1 < len(cuts) else None) for n, c in enumerate(clips)]
    first = scenes.video_size(movie) or size_for(p, "wan")
    w, h = first[0] - first[0] % 2, first[1] - first[1] % 2
    out_dir = A.PROJECTS / pid / "exports"
    out_dir.mkdir(exist_ok=True)
    number = 1
    while (out_dir / f"{A.safe_name(p['name'])}_my_ending_{number}.mp4").exists():
        number += 1
    out = out_dir / f"{A.safe_name(p['name'])}_my_ending_{number}.mp4"
    cmd, chain = [A.FFMPEG, "-y", "-v", "error"], ""
    for n, (f, end) in enumerate(pieces):
        cmd += ["-i", str(f)]
        cut = f"trim=end={end:.4f}," if end is not None else ""
        chain += (f"[{n}:v]{cut}setpts=PTS-STARTPTS,scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                  f"setsar=1,fps={A.FPS}[v{n}];")
    chain += "".join(f"[v{n}]" for n in range(len(pieces))) + f"concat=n={len(pieces)}:v=1:a=0[v]"
    has_sound = bool(subprocess.run([A.FFPROBE, "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                                     "-of", "csv=p=0", str(movie)], capture_output=True, text=True).stdout.strip())
    maps = ["-map", "[v]"]
    if has_sound:
        fade = min(0.8, cuts[0] / 2) if cuts[0] > 0 else 0
        chain += (f";[0:a]atrim=end={cuts[0]:.4f},asetpts=PTS-STARTPTS"
                  + (f",afade=t=out:st={max(0.0, cuts[0] - fade):.4f}:d={fade:.4f}" if fade else "") + ",apad[a]")
        maps += ["-map", "[a]", "-c:a", "aac", "-b:a", "192k", "-shortest"]
    r = subprocess.run(cmd + ["-filter_complex", chain] + maps + ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17",
                                                                  "-movflags", "+faststart", str(out)],
                       capture_output=True, text=True)
    if r.returncode != 0 or not out.exists():
        out.unlink(missing_ok=True)
        raise ValueError("The movie of this path could not be put together. " + r.stderr[-300:])
    A.log(f"take over: saved {out.name} ({len(steps)} move{'' if len(steps) == 1 else 's'})")
    return {"file": out.name, "url": f"/movie/{pid}/{out.name}", "seconds": round(seconds_of(out), 1)}


# ---------------------------------------------------------------- ideas for the next move

# (made up without knowing what a character is: a rocket or a teapot can be one, so no walking, waving or sitting)
QUICK_ONE = ["{a} turns around", "{a} comes forward, toward the camera", "{a} turns and goes off into the distance",
             "{a} spins around once", "{a} suddenly jumps up", "{a} slowly rises into the air", "{a} shakes all over",
             "{a} speeds off to the left", "{a} stops still, then hurries forward", "{a} leans in for a closer look"]
QUICK_TWO = ["{a} and {b} turn toward each other", "{b} follows {a}", "{a} and {b} spin around together",
             "{b} comes up close to {a}", "{a} and {b} hurry off together"]
QUICK_WORLD = ["The camera slowly pulls back to show more of the place", "The camera slowly moves in closer",
               "A gust of wind blows through the scene", "It starts to snow", "The light slowly turns to evening",
               "The camera slowly circles around"]


def characters_at(p, turn_like):
    s = context_shot(p, turn_like) or {}
    named = {"who": s.get("who"), "text": f"{s.get('motion') or ''} {s.get('text') or ''}"}
    return [c["name"].strip() for c in A.shot_cast(p, named) if (c.get("name") or "").strip()]


def quick_ideas(names, salt):
    """Three moves made up here at once, without a model: one for the main character, one more (with a second
    character when there is one), one for the camera or the weather."""
    rnd = random.Random(salt)
    out = []
    if names:
        a = names[0]
        out.append(rnd.choice(QUICK_ONE).format(a=a))
        if len(names) > 1:
            out.append(rnd.choice(QUICK_TWO).format(a=a, b=names[1]))
        else:
            out.append(rnd.choice([x for x in QUICK_ONE if x.format(a=a) not in out]).format(a=a))
    else:
        out.append("Someone new walks into the picture")
    out += rnd.sample(QUICK_WORLD, 3 - len(out))
    return [{"label": x, "words": x} for x in out]


def where(p, b):
    """The context of a take-over point: (shot id, the moves before it on this path)."""
    src = str(b.get("from") or "movie")
    if src == "movie":
        try:
            at = float(b.get("at") or 0)
        except (TypeError, ValueError):
            at = 0.0
        s, _, _ = moment(p, at, movie_file(p, b.get("movie")))
        return (s["id"] if s else None), []
    steps = path_to(tree(p["id"]), src)
    return (steps[-1].get("shot") if steps else None), [x.get("move") for x in steps]


def writer_ready():
    return not STANDIN and A.RUNTIME.get("ollama") == "up" and bool(A.default_text_model())


IDEAS_SCHEMA = {"type": "object", "required": ["moves"], "properties": {"moves": {
    "type": "array", "minItems": 3, "maxItems": 3, "items": {
        "type": "object", "required": ["label", "words"],
        "properties": {"label": {"type": "string"}, "words": {"type": "string"}}}}}}

IDEAS_SYSTEM = (
    "You help someone steer a movie like a game. They stopped the movie at one moment and choose what happens next; "
    "a video model then films it, starting from the exact frame on the screen. Suggest three different next moves. "
    "Each one is a single simple action that can be seen and filmed in a few seconds, in the same place, carrying on "
    "from that moment: no cut to another place, no jump in time, no words on the screen, nothing that needs sound. "
    "Make the three different: one calm, one surprising, one bold or funny. "
    "label: what the button says, 3 to 7 plain words. "
    "words: one sentence for the video model, saying who moves and how, using the characters' names.")


def ideas(pid, b):
    """Ideas for the next move: three quick ones at once, or (writer: true) three from the local writing model."""
    p = project(pid)
    shot_id, before = where(p, b)
    names = characters_at(p, {"shot": shot_id})
    salt = f"{b.get('from')}|{b.get('at')}|{b.get('more') or 0}"
    quick = quick_ideas(names, salt)
    if not b.get("writer"):
        return {"ideas": quick, "writer": writer_ready()}
    if STANDIN:
        return {"ideas": quick, "note": "Test mode: the writer is not asked. These are quick ideas."}
    if not writer_ready():
        return {"ideas": quick, "note": "There is no writing model here yet (Models page), so these are quick ideas."}
    if not A.HEAVY.acquire(blocking=False):
        return {"ideas": quick, "note": "The writer cannot help while a picture or clip is being made: the two do not "
                                        "fit in the computer's memory together. These are quick ideas instead."}
    try:
        _, s = A.find_shot(p, shot_id) if shot_id else (-1, None)
        cast = [f"{c['name'].strip()}: {A.short_look(c.get('look'))}" for c in p.get("cast") or [] if c.get("name")]
        user = "\n".join(x for x in (
            f"The movie: {p['name']}. {(p.get('idea') or '').strip()[:600]}",
            f"Its look: {(p.get('style') or '').strip()[:300]}" if p.get("style") else "",
            "The characters: " + "; ".join(cast) if cast else "",
            f"What is on the screen when it was stopped: {(s or {}).get('text', '').strip()[:500]}" if s else "",
            f"Narration at that moment: {(s or {}).get('caption', '').strip()[:300]}" if s and s.get("caption") else "",
            "What the viewer already chose since then, in order: " + " / ".join(m for m in before if m) if before else "",
            "In the picture now: " + ", ".join(names) if names else "",
            "Suggest the three next moves.") if x)
        A.free_engine_memory()
        answer = A.ask_writer(IDEAS_SYSTEM, user, IDEAS_SCHEMA, 500)
    except Exception as e:
        return {"ideas": quick, "note": f"The writer could not answer ({str(e)[:120]}). These are quick ideas."}
    finally:
        A.HEAVY.release()
    moves = [{"label": " ".join(str(m.get("label") or "").split())[:80],
              "words": " ".join(str(m.get("words") or "").split())[:MOVE_MAX]}
             for m in (answer or {}).get("moves") or [] if isinstance(m, dict)]
    moves = [m for m in moves if m["label"] and m["words"]][:3]
    if not moves:
        return {"ideas": quick, "note": "The writer gave no usable ideas. These are quick ideas."}
    return {"ideas": moves, "from_writer": True}


# ---------------------------------------------------------------- the state the page shows

def turn_view(pid, turn, now, jobs_ahead):
    v = {k: turn.get(k) for k in ("id", "parent", "at", "move", "words", "seconds", "created", "finished", "source",
                                  "standin", "engine")}
    v["frame"] = f"/play/{pid}/file/{turn['frame']}" if turn.get("frame") else None
    clip = turn_clip(pid, turn)
    job = job_of(turn)
    if not turn.get("parent"):
        m = movie_file(A.P[pid], turn.get("movie"))
        v["movie"] = f"/movie/{pid}/{m.name}" if m else None
    if clip:
        v["status"], v["video"], v["length"] = "done", f"/play/{pid}/file/{clip.name}", round(seconds_of(clip), 3)
        v["made_by"] = "stand-in (nothing was filmed)" if turn.get("standin") else engine_label(
            A.P[pid], turn.get("engine"), turn.get("fast"))
    elif job and job["status"] != "done":   # (done without its clip: the file was taken away)
        jv = A.job_view(job, now)
        v["status"] = job["status"]
        v.update({k: jv.get(k) for k in ("phase", "progress", "remaining", "estimate", "elapsed", "error")})
        if job["status"] == "waiting":
            v["ahead"] = round(jobs_ahead.get(job["id"], 0))
    else:
        v["status"] = "stopped"
    return v


def view(pid):
    """Everything the play page needs, in one answer (asked every couple of seconds while a move is being made)."""
    p = project(pid)
    now = time.time()
    with A.LOCK:
        t = tree(pid)
        # how much work is ahead of each waiting job: the rest of the running one and every waiting one before it
        ahead, left = {}, 0.0
        for j in A.S["jobs"]:
            if j["status"] == "running":
                left += A.job_view(j, now).get("remaining") or 0
            elif j["status"] == "waiting":
                ahead[j["id"]] = left
                left += A.estimate_job(j)
        turns = [turn_view(pid, x, now, ahead) for x in sorted(t["turns"].values(), key=lambda x: x.get("created", 0))]
        running = next((j for j in A.S["jobs"] if j["status"] == "running"), None)
        st = A.S["settings"]
        queue = {"mode": st["mode"], "running_now": A.allowed_to_run(),
                 "busy": A.job_label(running) if running and running["kind"] != "play" else "",
                 "busy_left": round(A.job_view(running, now).get("remaining") or 0) if running else 0,
                 "night_start": st["night_start"], "night_end": st["night_end"]}
        engine = A.video_engine()
        fast = A.is_fast(p)
        lengths = [{"seconds": n, "estimate": round(A.estimate("video", p.get("shape", "wide"), n, fast, engine=engine))}
                   for n in LENGTHS]
    movie = movie_file(p)
    return {"id": pid, "name": p["name"], "shape": p.get("shape", "wide"), "system": A.models.SYSTEM,
            "movie": {"url": f"/movie/{pid}/{movie.name}", "seconds": round(seconds_of(movie), 3)} if movie else None,
            "turns": turns, "queue": queue, "engine": engine_label(p, engine, fast), "lengths": lengths,
            "default_length": DEFAULT_LENGTH, "why_not": "" if STANDIN else A.why_no("video"),
            "writer": writer_ready(), "standin": STANDIN, "standin_wait": STANDIN_WAIT if STANDIN else None}


# ---------------------------------------------------------------- web requests (app.Handler hands them over)

def handle_get(handler, path, query):
    """GET /play/<id> (the page), /play/<id>/state, /play/<id>/file/<name>. True when answered."""
    m = re.match(r"^/play/([A-Za-z0-9]+)(?:/(state|file/([A-Za-z0-9_.\-]+)))?/?$", path)
    if not m or m.group(1) not in A.P:
        return False
    pid, what, name = m.groups()
    if not what:
        handler.send_file(A.HERE / "play.html")
    elif what == "state":
        handler.send_json(view(pid))
    else:
        handler.send_file(folder(pid) / name)
    return True


def handle_post(handler, path, b):
    """POST /api/play/<id>/{turn, ideas} and /api/play/<id>/turn/<turn id>/{again, retry, stop, remove, save}."""
    parts = [x for x in path.split("/") if x][2:]
    if not parts or parts[0] not in A.P:
        raise ValueError("That project no longer exists.")
    pid, rest = parts[0], parts[1:]
    if rest == ["turn"]:
        return start_turn(pid, b)
    if rest == ["ideas"]:
        return ideas(pid, b)
    if len(rest) == 3 and rest[0] == "turn":
        tid, act = rest[1], rest[2]
        if act == "again":
            return start_turn(pid, {}, again=tid)
        if act == "retry":
            return retry_turn(pid, tid)
        if act == "stop":
            return stop_turn(pid, tid)
        if act == "remove":
            return remove_turn(pid, tid)
        if act == "save":
            return save_path(pid, tid)
    raise ValueError("Unknown request")
