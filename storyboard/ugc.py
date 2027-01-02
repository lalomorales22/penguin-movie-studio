"""The UGC section (/ugc): made-up creators who talk to their phone about a product, in short upright videos of the
kind people post on TikTok, Reels and Shorts ("user-generated content").

A creator is a character: a name, a description, a voice, and a picture of her face (a casual selfie). The creators
live in one hidden project, "UGC creators", so they are also in the Characters section and every part of the app
that knows characters knows them.

A short is a project of its own, hidden from Movies (it has a "ugc" entry): the creator copied in, four shots, one
line each. Its jobs go through the app's one queue:
    ugc "frames"   one picture of her holding the product (drawn from her face picture), and three closer crops of
                   it, as the four shots' first frames (a phone jump cut between lines)
    video x 4      each shot filmed with LTX 2.5 to her spoken line, so her lips move with the words (the app reads
                   the line first); LTX is used even when Models chose another video model (app.engine_for)
    ugc "short"    every shot cut from just before its line to just after it, her voice, big captions a few words
                   at a time, 1080x1920, loud enough for phones -> the project's exports folder (the "movie")
A new creator's face picture is a ugc "face" job.

Shorts made elsewhere (a film kit) are shown too: files put in data/ugc/shorts/.

Standard library and Pillow (which the app already uses for captions).
"""

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

A = None                  # the app (app.py), handed over by attach()
HERE = Path(__file__).resolve().parent
W, H = 1080, 1920         # a finished short
LEAD, TRAIL = 0.22, 0.25  # seconds kept before each line and after it
CAP_SIZE = 76             # caption letters, in pixels of the finished short
LINES = 4                 # lines in a short
MOST_LINE = 160           # letters in one line (about five seconds of speech at most)
MOST_WORDS = 400

# Where she films. The words go into her pictures; the first few say it in the video prompt.
PLACES = {
    "garage": ("Garage workshop", "a home garage workshop: a wooden workbench with a soldering station, a small "
               "oscilloscope, spools of wire and parts bins, a pegboard wall with hand tools, a strip of LED light, a "
               "little cluttered and lived-in"),
    "office": ("Electronics office", "a small home electronics office: a desk with two monitors showing code, a "
               "soldering mat, little components, a shelf of labelled parts boxes and a few plants, an LED light strip "
               "glowing on the wall"),
    "bedroom": ("Bedroom", "a cosy bedroom: an unmade bed with soft pillows, fairy lights on the wall, a small desk "
                "and a plant by the window"),
    "kitchen": ("Kitchen", "a bright home kitchen: a counter with a coffee maker, a fruit bowl and a few jars, "
                "cabinets and a window behind"),
    "living": ("Living room", "a lived-in living room: a sofa with cushions and a throw, a bookshelf, a lamp and a "
               "plant, soft window light"),
    "car": ("In her car", "the front seat of a parked car, daylight through the windows, the seat belt across her, "
            "the headrest behind her"),
}
SELFIE = ("A real candid smartphone selfie video still, filmed vertically on a phone's front camera held at arm's "
          "length, slightly above eye level, natural mixed daylight and warm lamp light, a little phone-camera "
          "softness and noise, realistic skin texture, not a studio photo, not a model photo:")
STYLE = "Realistic handheld smartphone video, natural light, real skin"
# When a real photo of the product is shown instead, she holds nothing (a drawn product never looks quite right):
EMPTY = ("She talks excitedly, smiling and nodding, her hands out of the frame.",
         "She leans a little closer to the lens as she talks, eyebrows raised, her hands out of the frame.",
         "She glances down and to the side for a moment, then back into the camera with a smile.",
         "She smiles and nods at the camera as she finishes, her hands out of the frame.")
DOES = ("She holds it up toward the lens, then glances at it with a smile.",
        "She nods along as she talks, holding it steady near her face.",
        "She turns it in her hand to show it, then looks back at the camera.",
        "She points at the camera, smiling, holding it up one more time.")
# The four shots' first frames: (zoom, centre x, centre y) of her picture. 1 = the picture itself.
CROPS = ((1.0, .5, .5), (1.25, .5, .40), (1.12, .56, .42), (1.0, .5, .5))


def attach(app):
    global A
    A = app


# ---------------------------------------------------------------- the creators

def folder():
    d = A.DATA / "ugc"
    (d / "shorts").mkdir(parents=True, exist_ok=True)
    return d


def holder():
    """The hidden project the creators live in (made the first time it is needed). Call with A.LOCK held."""
    for p in A.P.values():
        if (p.get("ugc") or {}).get("role") == "creators":
            return p
    p = A.new_project("UGC creators", "commercial", "tall")
    p["ugc"] = {"role": "creators"}
    p["make_videos"] = False
    A.P[p["id"]] = p
    A.save_project(p)
    return p


def creator_view(p, c):
    voice, pitch = c.get("voice") or "", float(c.get("pitch") or 1.0)
    face = c.get("ref")
    return {"id": c["id"], "name": c.get("name") or "", "look": c.get("look") or "", "place": c.get("ugc_place") or "garage",
            "voice": voice, "pitch": pitch, "voice_name": A.voices.name_of(voice) if voice else "",
            "picture": f"/media/{p['id']}/{face}?v={int(c.get('ugc_made') or 0)}" if face else "",
            "drawing": drawing(p["id"], c["id"])}


def drawing(pid, cid):
    """'waiting', 'running' or '' for a creator's face picture."""
    for j in A.S["jobs"]:
        if j["project"] == pid and j["kind"] == "ugc" and j.get("step") == "face" and j.get("cast") == cid \
                and j["status"] in ("waiting", "running"):
            return j["status"]
    return ""


def clean(text, most):
    return " ".join(str(text or "").split())[:most]


def add_creator(b):
    name = clean(b.get("name"), 40)
    look = clean(b.get("look"), 400)
    if not name or not look:
        raise ValueError("Give her a name and describe how she looks.")
    place = b.get("place") if b.get("place") in PLACES else "garage"
    voice = clean(b.get("voice"), 80)
    with A.LOCK:
        p = holder()
        if any(c.get("name", "").strip().lower() == name.lower() for c in p["cast"]):
            raise ValueError(f"There is already a creator called {name}.")
        A.need_models("picture")
        c = {"id": A.new_id("c"), "name": name, "look": look, "ugc_place": place}
        if voice:
            c["voice"], c["pitch"] = voice, A.voices.clean_pitch(b.get("pitch") or 1)
        p["cast"].append(c)
        A.save_project(p)
        A.add_job(p["id"], None, "ugc", step="face")["cast"] = c["id"]
        A.save_state()
        return creator_view(p, c)


def change_creator(cid, b):
    with A.LOCK:
        p = holder()
        c = A.find_cast(p, cid)
        if not c:
            raise ValueError("That creator is not here any more.")
        if "look" in b and clean(b["look"], 400):
            c["look"] = clean(b["look"], 400)
        if b.get("place") in PLACES:
            c["ugc_place"] = b["place"]
        if "voice" in b:
            c["voice"] = clean(b["voice"], 80)
            c["pitch"] = A.voices.clean_pitch(b.get("pitch") or 1)
        if b.get("draw"):
            if drawing(p["id"], cid):
                raise ValueError("Her picture is already being drawn.")
            A.need_models("picture")
            A.add_job(p["id"], None, "ugc", step="face")["cast"] = cid
            A.save_state()
        A.save_project(p)
        return creator_view(p, c)


def remove_creator(cid):
    with A.LOCK:
        p = holder()
        p["cast"] = [c for c in p["cast"] if c["id"] != cid]
        A.S["jobs"] = [j for j in A.S["jobs"] if not (j["project"] == p["id"] and j.get("cast") == cid and j["status"] == "waiting")]
        A.save_project(p)
        A.save_state()
        return {"ok": True}


# ---------------------------------------------------------------- your products (real photos)
#
# A product is a photo you took of the real thing. Its background is lifted off on this Mac (Apple Vision, by the
# little cutout tool built from cutout.swift), and the short shows the real product on the lines you choose: popping
# up beside her like a sticker, or cutting to it full screen while she goes on talking. Elsewhere, or if the cut goes
# wrong, the photo is shown as it is, in a white frame.

PRODUCT_ID = re.compile(r"^u[a-z0-9]+$")
SHOWS = ("", "pop", "cut")            # a line shows: just her / the product pops up / cuts to the product
DEFAULT_SHOWS = ("", "pop", "cut", "pop")


def products_file():
    return folder() / "products.json"


def products():
    try:
        return json.loads(products_file().read_text())
    except (OSError, ValueError):
        return []


def save_products(items):
    tmp = products_file().with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1))
    tmp.replace(products_file())


def product_dir(uid):
    return folder() / "products" / uid


def find_product(uid):
    return next((x for x in products() if x["id"] == uid), None) if uid else None


def shown_picture(x):
    """The picture a short shows for product x: the cut-out, or the photo itself."""
    d = product_dir(x["id"])
    return d / "cut.png" if x.get("cut") and not x.get("plain") and (d / "cut.png").is_file() else d / "photo.png"


def product_view(x):
    v = int(x.get("made") or 0)
    cut = bool(x.get("cut")) and (product_dir(x["id"]) / "cut.png").is_file()
    return {"id": x["id"], "name": x.get("name") or "", "cut": cut, "plain": bool(x.get("plain")) or not cut,
            "photo": f"/ugc/products/{x['id']}/photo.png?v={v}",
            "picture": f"/ugc/products/{x['id']}/{'cut' if cut and not x.get('plain') else 'photo'}.png?v={v}"}


def cutout_possible():
    import platform
    return platform.system() == "Darwin" and bool(shutil.which("swiftc"))


def cutout_tool():
    """The cutout program (built from cutout.swift the first time), or None where it cannot be built."""
    import platform
    if platform.system() != "Darwin" or not shutil.which("swiftc"):
        return None
    src, exe = HERE / "cutout.swift", folder() / "bin" / "cutout"
    if exe.is_file() and exe.stat().st_mtime >= src.stat().st_mtime:
        return exe
    exe.parent.mkdir(exist_ok=True)
    try:
        r = subprocess.run(["swiftc", "-O", str(src), "-o", str(exe)], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        A.log("cutout tool could not be built", r.stderr[-400:])
        return None
    return exe


def cut_out(photo, out):
    """Lift the product off its background -> a see-through PNG. False if it could not be done."""
    exe = cutout_tool()
    if not exe:
        return False
    try:
        r = subprocess.run([str(exe), str(photo), str(out)], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode != 0 or not out.is_file():
        out.unlink(missing_ok=True)
        return False
    from PIL import Image
    with Image.open(out) as im:
        if min(im.size) < 24:          # a speck, not the product
            ok = False
        else:
            ok = True
    if not ok:
        out.unlink(missing_ok=True)
    return ok


def add_product(handler, raw):
    """A photo of a real product, sent from the page (the body is the file)."""
    from urllib.parse import unquote
    name = clean(unquote(handler.headers.get("X-Product-Name") or ""), 60)
    ext = Path(unquote(handler.headers.get("X-Filename") or "")).suffix.lower()
    if not name:
        raise ValueError("Name the product.")
    if ext not in A.IMAGE_EXT:
        raise ValueError("Use a photo: PNG, JPEG, WebP or HEIC.")
    if not raw:
        raise ValueError("That file was empty.")
    if len(raw) > 60_000_000:
        raise ValueError("That photo is too big (over 60 MB).")
    uid = A.new_id("u").lower()
    d = product_dir(uid)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"upload{ext}"
    try:
        tmp.write_bytes(raw)
        A.to_png(tmp, d / "photo.png", limit=1600)
    except Exception:
        shutil.rmtree(d, ignore_errors=True)
        raise
    finally:
        tmp.unlink(missing_ok=True)
    cut = cut_out(d / "photo.png", d / "cut.png")
    x = {"id": uid, "name": name, "cut": cut, "plain": False, "made": time.time()}
    with A.LOCK:
        items = products()
        items.append(x)
        save_products(items)
    return product_view(x)


def change_product(uid, b):
    with A.LOCK:
        items = products()
        x = next((i for i in items if i["id"] == uid), None)
        if not x:
            raise ValueError("That product is not here any more.")
        if clean(b.get("name"), 60):
            x["name"] = clean(b["name"], 60)
        if "plain" in b:
            x["plain"] = bool(b["plain"])
        save_products(items)
        return product_view(x)


def remove_product(uid):
    with A.LOCK:
        save_products([x for x in products() if x["id"] != uid])
    if PRODUCT_ID.match(uid):
        shutil.rmtree(product_dir(uid), ignore_errors=True)   # shorts keep their own copy of the picture
    return {"ok": True}


def use_product(p, uid, shows):
    """Put product `uid` (or none) into short p, shown on each line as `shows` says. Call with A.LOCK held."""
    u = p["ugc"]
    x = find_product(uid)
    if uid and not x:
        raise ValueError("That product photo is not here any more.")
    if x:
        name = f"ugc_product_{int(time.time())}{shown_picture(x).suffix}"
        mdir = A.media_dir(p["id"])
        mdir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(shown_picture(x), mdir / name)
        shutil.copyfile(product_dir(x["id"]) / "photo.png", mdir / ("photo_" + name))
        u.update(photo=x["id"], picture=name, picture_cut=bool(x.get("cut")) and not x.get("plain"))
    else:
        u.pop("photo", None), u.pop("picture", None), u.pop("picture_cut", None)
    shows = list(shows or [])
    for k, s in enumerate(p["shots"]):
        show = shows[k] if k < len(shows) and shows[k] in SHOWS else (DEFAULT_SHOWS[k % 4] if x else "")
        s["ugc_show"] = show if x else ""


def reshow(pid, b):
    """Change the product a finished short shows, and on which lines; only the cutting is done again."""
    with A.LOCK:
        p = A.P.get(pid)
        if not p or not is_short(p):
            raise ValueError("That short is not here any more.")
        if any(j["project"] == pid and j["status"] in ("waiting", "running") for j in A.S["jobs"]):
            raise ValueError("It is still being made.")
        if not any(s.get("video") for s in p["shots"]):
            raise ValueError("None of its clips are filmed yet.")
        use_product(p, b.get("photo") or "", b.get("shows"))
        A.save_project(p)
        A.add_job(pid, None, "ugc", step="short")
        A.save_state()
        return short_view(p)


# ---------------------------------------------------------------- the shorts

def is_short(p):
    return (p.get("ugc") or {}).get("role") == "short"


def short_view(p):
    u = p["ugc"]
    jobs = [j for j in A.S["jobs"] if j["project"] == p["id"]]
    live = [j for j in jobs if j["status"] in ("waiting", "running")]
    failed = [j for j in jobs if j["status"] == "failed"]
    films = sum(1 for s in p["shots"] if s.get("video"))
    if p.get("movie") and (A.PROJECTS / p["id"] / "exports" / p["movie"]).is_file() and not live:
        state = "done"
    elif live:
        state = "making"
    elif failed:
        state = "failed"
    else:
        state = "stopped"
    c = (p.get("cast") or [{}])[0]
    return {"id": p["id"], "name": p["name"], "creator": c.get("name") or "", "product": u.get("product") or "",
            "state": state, "films": films, "shots": len(p["shots"]),
            "error": failed[-1].get("error") if failed and state == "failed" else "",
            "video": f"/movie/{p['id']}/{p['movie']}" if state == "done" else "",
            "picture": f"/media/{p['id']}/{p['shots'][0]['image']}" if p["shots"] and p["shots"][0].get("image") else "",
            "lines": [s.get("caption") or "" for s in p["shots"]], "made": p.get("created") or 0,
            "voice": c.get("voice") or "", "photo": u.get("photo") or "", "shows": [s.get("ugc_show") or "" for s in p["shots"]],
            "product_picture": f"/media/{p['id']}/{u['picture']}" if u.get("picture") else ""}


def files_view():
    """Shorts made elsewhere and put in data/ugc/shorts/."""
    out = []
    for f in sorted(folder().joinpath("shorts").glob("*.mp4")):
        out.append({"id": "file:" + f.name, "name": f.stem, "creator": "", "product": "", "state": "done", "films": 0,
                    "shots": 0, "error": "", "video": "/ugc/shorts/" + quote(f.name),
                    "picture": "/ugc/posters/" + quote(f.stem) + ".jpg", "lines": [],
                    "made": f.stat().st_mtime, "file": True})
    return out


def view():
    with A.LOCK:
        h = holder()
        creators = [creator_view(h, c) for c in h["cast"]]
        shorts = sorted((short_view(p) for p in A.P.values() if is_short(p)), key=lambda s: -s["made"])
    vs = A.voices.state()
    return {"creators": creators, "shorts": shorts, "files": files_view(),
            "products": [product_view(x) for x in products()], "cutout": cutout_possible(),
            "places": [[k, v[0]] for k, v in PLACES.items()],
            "voices": vs.get("voices") or [], "voices_ready": bool(vs.get("ready")), "voices_why": vs.get("why") or "",
            "ltx": bool(A.models.ltx_file()) and not A.models.ltx_missing(),
            "writer": True,
            "creators_project": h["id"]}


def short_name(creator, product):
    return f"{creator} - {product}"[:80]


def new_short(b):
    photo = find_product(b.get("photo")) if b.get("photo") else None
    if b.get("photo") and not photo:
        raise ValueError("That product photo is not here any more.")
    product = clean(b.get("product"), 60) or (photo or {}).get("name", "")
    looks = clean(b.get("looks"), 300) or product
    holds = not photo or bool(b.get("holds"))      # with a real photo she holds nothing, unless asked
    lines, shows = [], []
    for k, x in enumerate((b.get("lines") or [])[:LINES]):
        if clean(x, MOST_LINE):
            lines.append(clean(x, MOST_LINE))
            shows.append((b.get("shows") or [])[k] if k < len(b.get("shows") or []) else None)
    if not product:
        raise ValueError("Name the product.")
    if len(lines) < 2:
        raise ValueError("Write at least two lines for her to say.")
    if not A.models.ltx_file():
        raise ValueError("UGC shorts are filmed with LTX 2.5, which moves the lips to the words, and it is not on "
                         "this computer. Open Models to add it.")
    why = A.models.ltx_missing()
    if why:
        raise ValueError("LTX 2.5 also needs " + ", ".join(why) + ".")
    with A.LOCK:
        h = holder()
        c = A.find_cast(h, b.get("creator"))
        if not c:
            raise ValueError("Choose a creator.")
        if not c.get("ref"):
            raise ValueError(f"{c['name']}'s picture is not drawn yet.")
        if not c.get("voice"):
            raise ValueError(f"Choose a voice for {c['name']} first.")
        A.need_models("picture", "video")
        place = b.get("place") if b.get("place") in PLACES else (c.get("ugc_place") or "garage")
        p = A.new_project(short_name(c["name"], product), "commercial", "tall")
        p["ugc"] = {"role": "short", "creator": c["id"], "product": product, "looks": looks, "place": place, "holds": holds}
        p["style"], p["make_videos"] = STYLE, True
        p["captions"] = {"on": False}
        mdir = A.media_dir(p["id"])
        mdir.mkdir(parents=True, exist_ok=True)
        me = {k: c[k] for k in ("name", "look", "voice", "pitch") if c.get(k)}
        me["id"] = A.new_id("c")
        me["ref"] = f"{me['id']}_ref_1.png"
        me["refs"], me["ref_own"] = [me["ref"]], True
        shutil.copyfile(A.media_dir(h["id"]) / c["ref"], mdir / me["ref"])
        p["cast"] = [me]
        who = short_who(c)
        for k, line in enumerate(lines):
            s = A.new_shot(p)
            s.update(seconds=5, who=[me["name"]], speaker=A.CAST_TAG + me["id"], caption=line, lips=True, start_from="picture",
                     text=(f"A vertical smartphone selfie video filmed on a phone's front camera held at arm's length. "
                           + (f"{who} talks straight to the camera in her workspace, holding up {looks}. {DOES[k % len(DOES)]} "
                              if holds else f"{who} talks straight to the camera in her workspace. {EMPTY[k % len(EMPTY)]} ")
                           + "She keeps looking straight into the camera. The phone is handheld with a slight natural "
                           "sway; the camera stays close on her face."))
            p["shots"].append(s)
        use_product(p, photo["id"] if photo else "", shows)
        A.P[p["id"]] = p
        A.save_project(p)
        A.add_job(p["id"], None, "ugc", step="frames")
        for s in p["shots"]:
            A.add_job(p["id"], s["id"], "video")
        A.add_job(p["id"], None, "ugc", step="short")
        A.save_state()
        return short_view(p)


def short_who(c):
    """Her in a few words for the video prompt (the whole description is given too, by the app's who_is_who)."""
    return c["name"]


def her_voice(p):
    """Every line of a short is said in her own voice ("cast:<id>"). Shorts made before 1 Jan 2027 named her bare id
    there, which is no voice: the app then read the lines in its fallback narrator (Hugh, a British man)."""
    ids = {c["id"] for c in p.get("cast") or []}
    for s in p["shots"]:
        if s.get("speaker") in ids:
            s["speaker"] = A.CAST_TAG + s["speaker"]


def make_again(pid, b):
    """Start again what is missing or failed: the first frames, the clips, the short. b["shot"]: film one shot again.
    b["voice"]: give her this voice, and film every clip again to it (her lips follow the new line)."""
    with A.LOCK:
        p = A.P.get(pid)
        if not p or not is_short(p):
            raise ValueError("That short is not here any more.")
        if any(j["project"] == pid and j["status"] in ("waiting", "running") for j in A.S["jobs"]):
            raise ValueError("It is still being made.")
        A.need_models("video")
        her_voice(p)
        again = b.get("shot")
        voice = clean(b.get("voice"), 80)
        if voice:
            A.check_voice_choice(voice)
            if not A.voices.is_mine(voice) and voice not in (A.voices.state(block=True).get("voices") or []):
                raise ValueError("That voice is not on this computer.")
            c = (p.get("cast") or [None])[0]
            if not c:
                raise ValueError("This short has no creator.")
            c["voice"], c["pitch"] = voice, 1.0
            again = "all"
        A.save_project(p)
        if b.get("frames") or not all(s.get("image") for s in p["shots"]):
            A.need_models("picture")
            A.add_job(pid, None, "ugc", step="frames")
        for s in p["shots"]:
            if again in (s["id"], "all") or not s.get("video"):
                A.add_job(pid, s["id"], "video")
        A.add_job(pid, None, "ugc", step="short")
        A.save_state()
        return short_view(p)


def suggest(b):
    """Four lines for her, from the writing model."""
    product = clean(b.get("product"), 60)
    if not product:
        raise ValueError("Name the product first.")
    about = clean(b.get("about"), 400)
    with A.LOCK:
        c = A.find_cast(holder(), b.get("creator"))
        who = f"{c['name']}, {c['look']}" if c else "a friendly creator"
    system = ("You write short scripts for UGC affiliate videos: a real person talking to her phone camera about a "
              "product she owns and likes. Casual, warm, specific, like TikTok. No hashtags, no emojis, no prices, no "
              "claims you cannot know. Numbers as words are fine.")
    user = (f"Creator: {who}.\nProduct: {product}.\n" + (f"What to say about it: {about}\n" if about else "") +
            f"Write exactly {LINES} lines she says, one after another, about 15 seconds in all. Each line at most 14 "
            "words. The first line is a hook, the last one says where to find it (link below or in bio).")
    schema = {"type": "object", "properties": {"lines": {"type": "array", "items": {"type": "string"}}}, "required": ["lines"]}
    res = A.ask_writer(system, user, schema, 400)
    if not res:
        raise ValueError("No writing model is ready. Open Movies and choose one, or write the lines yourself.")
    return {"lines": [clean(x, MOST_LINE) for x in res.get("lines") or []][:LINES]}


# ---------------------------------------------------------------- jobs (kind "ugc")

def label(job):
    p = A.P.get(job["project"]) or {}
    if job.get("step") == "face":
        c = A.find_cast(p, job.get("cast")) or {}
        return f"UGC creator picture: {c.get('name', '(removed)')}"
    if job.get("step") == "frames":
        return f"UGC first frames: {p.get('name', '')}"
    return f"UGC short: {p.get('name', '')}"


def link(job):
    return "/ugc"


def blocked(job):
    p = A.P.get(job["project"])
    if not p:
        return "The project was deleted."
    if job.get("step") == "face":
        return None if A.find_cast(p, job.get("cast")) else "That creator was removed."
    if job.get("step") == "short":
        if any(j["project"] == p["id"] and j["kind"] in ("ugc", "video", "voice") and j is not job
               and j.get("step") != "short" and j["status"] in ("waiting", "running") for j in A.S["jobs"]):
            return "wait"
        return None if any(s.get("video") for s in p["shots"]) else "None of its clips could be filmed."
    return None


def frames_pending(pid):
    """Are a short's first frames still to be drawn? (Its clips wait for them.) Call with A.LOCK held."""
    return any(j["project"] == pid and j["kind"] == "ugc" and j.get("step") == "frames" and j["status"] in ("waiting", "running")
               for j in A.S["jobs"])


def estimate_job(job):
    if job.get("step") == "short":
        return 40
    return A.estimate("image", "tall", refs=1 if job.get("step") == "frames" else 0)


def calib_key(job):
    return None if job.get("step") == "short" else ("image_ref" if job.get("step") == "frames" else "image")


def run(job):
    """Called by app.run_job inside the app's one heavy lock."""
    if job.get("step") == "short":
        return build(job)
    why = A.why_no("picture")
    if why:
        raise A.JobFailed(why)
    A.ensure_comfy()
    return draw_face(job) if job.get("step") == "face" else draw_frames(job)


def draw(job, text, refs, seed, out):
    """One picture, 768x1344, into `out`. refs: picture files shown to the model (her face)."""
    w, h = A.SHAPES["tall"]["image"]
    inp = A.COMFY_DIR / "input"
    inp.mkdir(parents=True, exist_ok=True)
    names, tmp = [], []
    try:
        for n, f in enumerate(refs, 1):
            names.append(f"storyboard_{job['id']}_ref{n}{f.suffix}")
            tmp.append(inp / names[-1])
            shutil.copyfile(f, inp / names[-1])
        made = A.submit_and_wait(job, A.qwen_graph(text, w, h, seed, f"storyboard/{job['id']}", names))
        tmp.append(made)
        shutil.copyfile(made, out)
    finally:
        for f in tmp:
            f.unlink(missing_ok=True)


def draw_face(job):
    with A.LOCK:
        p = A.P[job["project"]]
        c = A.find_cast(p, job.get("cast"))
        if not c:
            raise A.JobFailed("That creator was removed.")
        place = PLACES.get(c.get("ugc_place") or "garage", PLACES["garage"])[1]
        text = (f"{SELFIE} a close selfie of {c['look']}, her head and shoulders filling most of the frame, looking "
                f"straight into the phone camera, a natural friendly half-smile, her hands out of the frame; behind "
                f"her, slightly out of focus, {place}")
        n = len(c.get("refs") or []) + 1
        name = f"{c['id']}_ref_{n}.png"
        mdir = A.media_dir(p["id"])
        mdir.mkdir(parents=True, exist_ok=True)
        seed = (int(p.get("seed") or 1) + 7919 * n) % (2 ** 48)
    draw(job, text, [], seed, mdir / name)
    with A.LOCK:
        c = A.find_cast(A.P[job["project"]], job.get("cast"))
        if not c:
            (mdir / name).unlink(missing_ok=True)
            return
        c.setdefault("refs", []).append(name)
        c["ref"], c["ref_own"], c["ugc_made"] = name, True, time.time()
        A.save_project(A.P[job["project"]])


def draw_frames(job):
    with A.LOCK:
        p = A.P[job["project"]]
        u = p["ugc"]
        c = p["cast"][0]
        mdir = A.media_dir(p["id"])
        face = mdir / c["ref"]
        place = PLACES.get(u.get("place") or "garage", PLACES["garage"])[1]
        text = (f"The same woman as in the reference picture. {SELFIE} a close selfie of {c['look']}, her head and "
                f"shoulders filling most of the frame, looking straight into the phone camera and in the middle of "
                f"speaking, her lips parted on a word, a natural friendly expression, "
                + (f"holding up {u['looks']} in one hand beside her face toward the camera" if u.get("holds", True)
                   else "her hands out of the frame, nothing in her hands")
                + f"; behind her, slightly out of focus, {place}")
        n = len(p["shots"][0].get("images") or []) + 1
        seed = (int(p.get("seed") or 1) + 1000 * (n - 1)) % (2 ** 48)
    hero = mdir / f"ugc_still_{n}.png"
    draw(job, text, [face], seed, hero)
    from PIL import Image
    im = Image.open(hero).convert("RGB")
    w, h = im.size
    names = []
    for k, (zoom, cx, cy) in enumerate(CROPS):
        cw, ch = w / zoom, h / zoom
        x0, y0 = min(max(0, cx * w - cw / 2), w - cw), min(max(0, cy * h - ch / 2), h - ch)
        names.append(f"ugc_start{k + 1}_{n}.png")
        im.resize((w, h), Image.LANCZOS, box=(x0, y0, x0 + cw, y0 + ch)).save(mdir / names[-1])
    with A.LOCK:
        p = A.P.get(job["project"])
        if not p:
            return
        for k, s in enumerate(p["shots"]):
            name = names[k % len(names)]
            s.setdefault("images", []).append(name)
            s["image"], s["start_from"] = name, "picture"
        A.save_project(p)


# ---------------------------------------------------------------- putting a short together

def chunks(text, most=3):
    """A line in pieces of up to three words, a new piece after a comma or a full stop."""
    out, cur = [], []
    for w in text.split():
        cur.append(w)
        if len(cur) >= most or w[-1] in ".!?,:;":
            out.append(" ".join(cur))
            cur = []
    if cur:
        out.append(" ".join(cur))
    return out


def caption_png(text, out):
    """Big white words with a thick black edge, two thirds of the way down, on a see-through 1080x1920 picture."""
    from PIL import Image, ImageDraw
    f = A.captions.font("heavy", CAP_SIZE)
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    lines, cur = [], ""
    for word in text.split():
        t = (cur + " " + word).strip()
        if d.textlength(t, font=f) > W * 0.86 and cur:
            lines.append(cur)
            cur = word
        else:
            cur = t
    lines.append(cur)
    y = int(H * 0.66)
    for ln in lines:
        d.text(((W - d.textlength(ln, font=f)) / 2, y), ln, font=f, fill="white", stroke_width=8, stroke_fill="black")
        y += int(CAP_SIZE * 1.26)
    im.save(out)


def ease_pop(x):
    """0 -> 1 with a little overshoot (a sticker popping on)."""
    import math
    if x >= 1:
        return 1.0
    c = 2.2
    return 1 + (c + 1) * (x - 1) ** 3 + c * (x - 1) ** 2 if x > 0 else 0.0


def sticker_of(pic, cut, box):
    """The product as a sticker no bigger than box=(w, h): a cut-out gets a thick white edge and a soft shadow; a
    photo with its background gets a white frame with rounded corners."""
    from PIL import Image, ImageDraw, ImageFilter
    im = Image.open(pic).convert("RGBA")
    edge = max(8, int(min(box) * 0.035))
    im.thumbnail((box[0] - 4 * edge, box[1] - 4 * edge), Image.LANCZOS)
    pad = 3 * edge
    canvas = Image.new("RGBA", (im.width + 2 * pad, im.height + 2 * pad), (0, 0, 0, 0))
    if cut:
        a = Image.new("L", canvas.size, 0)
        a.paste(im.getchannel("A"), (pad, pad))
        a = a.point(lambda v: 255 if v > 60 else 0)
        small = a.resize((max(1, a.width // 4), max(1, a.height // 4)), Image.BILINEAR)   # grow the edge cheaply
        grown = small.filter(ImageFilter.MaxFilter(2 * max(1, edge // 4) + 1)).resize(a.size, Image.BILINEAR)
        grown = grown.filter(ImageFilter.GaussianBlur(1.2)).point(lambda v: 255 if v > 100 else 0)
        white = Image.new("RGBA", canvas.size, (255, 255, 255, 255))
        white.putalpha(grown)
    else:
        grown = Image.new("L", canvas.size, 0)
        ImageDraw.Draw(grown).rounded_rectangle((pad - edge, pad - edge, pad + im.width + edge, pad + im.height + edge),
                                                radius=edge * 2, fill=255)
        white = Image.new("RGBA", canvas.size, (255, 255, 255, 255))
        white.putalpha(grown)
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    shadow.putalpha(grown.point(lambda v: v * 0.45).filter(ImageFilter.GaussianBlur(edge * 0.9)))
    out = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    out.alpha_composite(shadow, (edge // 2, edge))
    out.alpha_composite(white)
    if cut:
        out.alpha_composite(im, (pad, pad))
    else:
        m = Image.new("L", im.size, 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, im.width - 1, im.height - 1), radius=edge, fill=255)
        out.paste(im, (pad, pad), m)
    return out


def face_at(clip, times, work, tag):
    """The box (pixels of the finished 1080x1920 short) around her face over these moments of the clip, or None."""
    exe = cutout_tool()
    if not exe:
        return None
    pics = []
    for i, t in enumerate(times):
        out = work / f"face_{tag}_{i}.png"
        subprocess.run([A.FFMPEG, "-y", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(clip), "-frames:v", "1", "-vf",
                        f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},scale={W // 2}:{H // 2}", str(out)],
                       capture_output=True)
        if out.is_file():
            pics.append(str(out))
    if not pics:
        return None
    try:
        r = subprocess.run([str(exe), "--face", *pics], capture_output=True, text=True, timeout=60)
        x0, y0, x1, y1 = (float(v) for v in r.stdout.split())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    return x0 * W, y0 * H, x1 * W, y1 * H


def spot(face, size):
    """Where a sticker of natural `size` goes: (scale, centre x, centre y). In the biggest clear space beside, below or
    above her face, between the top of the picture and the captions; to her side when no face was found."""
    top, bottom, m = H * 0.12, H * 0.655, W * 0.025
    sw, sh = size
    if not face:
        return 1.0, W * 0.73, bottom - sh / 2
    fx0, fy0, fx1, fy1 = face[0] - W * 0.06, face[1] - H * 0.08, face[2] + W * 0.06, face[3] + H * 0.03
    places = [("below", m, fy1, W - m, bottom), ("right", fx1, top, W - m, bottom),
              ("left", m, top, fx0, bottom), ("above", m, top, W - m, fy0)]
    best = None
    for name, x0, y0, x1, y1 in places:
        if x1 - x0 < 40 or y1 - y0 < 40:
            continue
        sc = min((x1 - x0) / sw, (y1 - y0) / sh, 1.0)
        cx = (x0 + x1) / 2
        cy = y1 - min(sh * sc, y1 - y0) / 2 if name != "above" else (y0 + y1) / 2   # low in its space, near her hands
        if best is None or sc > best[0] + 0.02:
            best = (sc, cx, cy)
    if best is None or best[0] < 0.55:        # no room anywhere: a smaller one to her side, over her shoulder
        right = (face[0] + face[2]) / 2 < W / 2
        return 0.6, W * (0.78 if right else 0.22), bottom - sh * 0.3
    return best


def pop_frames(pic, cut, seconds, face, folder_):
    """Frames of the product popping up beside her and bobbing gently, for `seconds`. Returns (x, y) where the frames'
    top left corner goes on the 1080x1920 picture, placed clear of her face (see spot) and above the captions."""
    import math
    from PIL import Image
    st = sticker_of(pic, cut, (int(W * 0.50), int(H * 0.25)))
    sc, cx, cy = spot(face, st.size)
    if sc < 0.999:
        st = st.resize((max(1, int(st.width * sc)), max(1, int(st.height * sc))), Image.LANCZOS)
    size = int(max(st.size) * 1.25)                     # room to grow and tilt
    n = max(1, int(round(seconds * A.FPS)))
    tilt = -4 if cx > W / 2 else 4
    for i in range(n):
        t = i / A.FPS
        sc = ease_pop(t / 0.32)
        frame = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        if sc > 0.02:
            im = st.resize((max(1, int(st.width * sc)), max(1, int(st.height * sc))), Image.BILINEAR)
            im = im.rotate(tilt + 1.6 * math.sin(2 * math.pi * t / 2.3), resample=Image.BICUBIC, expand=True)
            bob = 7 * math.sin(2 * math.pi * t / 1.7)
            frame.alpha_composite(im, (max(0, (size - im.width) // 2), max(0, int((size - im.height) / 2 + bob))))
        frame.save(folder_ / f"{i:04d}.png", compress_level=1)
    return int(cx - size / 2), int(cy - size / 2)


def cut_frames(pic, photo, cut, seconds, folder_):
    """Full-screen frames of the product (she goes on talking): the product big in the middle over a soft blur of its
    own photo, pushing in slowly."""
    from PIL import Image, ImageFilter, ImageEnhance
    bg = Image.open(photo).convert("RGB")
    s = max(W / bg.width, H / bg.height) * 1.15
    bg = bg.resize((int(bg.width * s), int(bg.height * s)), Image.BILINEAR)
    bg = bg.crop(((bg.width - W) // 2, (bg.height - H) // 2, (bg.width - W) // 2 + W, (bg.height - H) // 2 + H))
    bg = ImageEnhance.Brightness(bg.filter(ImageFilter.GaussianBlur(38))).enhance(0.78).convert("RGBA")
    st = sticker_of(pic, cut, (int(W * 0.92), int(H * 0.52)))
    n = max(1, int(round(seconds * A.FPS)))
    for i in range(n):
        t = i / A.FPS
        sc = (0.92 + 0.08 * ease_pop(t / 0.28)) * (1 + 0.05 * t / max(seconds, 0.1))
        im = st.resize((int(st.width * sc), int(st.height * sc)), Image.BILINEAR)
        frame = bg.copy()
        frame.alpha_composite(im, ((W - im.width) // 2, int(H * 0.40 - im.height / 2)))
        frame.convert("RGB").save(folder_ / f"{i:04d}.jpg", quality=90)


def caption_times(cs, s_at, e_at, length):
    """(start, end) of each caption piece, shared out by letters between where the line starts and ends."""
    sizes = [len(x) + 2 for x in cs]
    out, edge = [], s_at
    for i in range(len(cs)):
        start = 0.0 if i == 0 else edge
        edge += (e_at - s_at) * sizes[i] / sum(sizes)
        out.append((start, length if i == len(cs) - 1 else edge))
    return out


def named_at(cs, times, product, fallback):
    """When she first says the product's name (the caption piece it is in), else `fallback`."""
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", product or "")]
    key = next((w for w in words if len(w) > 2), words[0] if words else "")
    for x, (start, _) in zip(cs, times):
        if key and key in x.lower():
            return start
    return fallback


def clip_seconds(f):
    r = subprocess.run([A.FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 5.0


def build(job):
    job["stage"] = "Cutting the short"
    with A.LOCK:
        p = A.P[job["project"]]
        mdir = A.media_dir(p["id"])
        shots = [(s["id"], s.get("lips_video") or s.get("video"), s.get("lips_voice") or s.get("voice"),
                  s.get("caption") or "", s.get("ugc_show") or "") for s in p["shots"] if s.get("video")]
        name = p["name"]
        u = p["ugc"]
        pic = mdir / u["picture"] if u.get("picture") else None
        if pic is not None and not pic.is_file():
            pic = None
        photo = mdir / ("photo_" + u["picture"]) if pic else None
        photo = photo if photo is not None and photo.is_file() else pic
        cut, product = bool(u.get("picture_cut")), u.get("product") or ""
    work = A.PROJECTS / p["id"] / "ugc_work"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    parts = []
    try:
        for k, (sid, clip, line, words, show) in enumerate(shots):
            clip, line = mdir / clip, (mdir / line if line else None)
            total = clip_seconds(clip)
            said = A.voices.seconds(line) if line and line.exists() else 0.0
            if said:
                t0 = max(0.0, A.voices.LEAD - LEAD)
                t1 = min(total, A.voices.LEAD + said + TRAIL)
            else:
                t0, t1 = 0.0, total
            length = t1 - t0
            # her voice for this piece: silence up to where the line starts, then the line
            audio = work / f"a{k}.wav"
            a = A.voices.load(line) if said else None
            rate = A.voices.RATE
            import array
            full = array.array("h", bytes(2 * int(round(length * rate))))
            if a is not None:
                at = int(round((A.voices.LEAD - t0) * rate))
                piece = a[:max(0, len(full) - at)]
                full[at:at + len(piece)] = piece
            A.voices.save(full, audio)
            # the captions, timed by the length of each piece of the line
            cs = chunks(words) if said else []
            inputs, chain, last = ["-ss", f"{t0:.3f}", "-t", f"{length:.3f}", "-i", str(clip), "-i", str(audio)], [], "v0"
            chain.append(f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},fps={A.FPS},setsar=1[v0]")
            s_at, e_at = (A.voices.LEAD - t0, A.voices.LEAD + said - t0) if said else (0.0, length)
            times = caption_times(cs, s_at, e_at, length) if cs else []
            # the real product: cut to it full screen, or popping up beside her (under the captions)
            if pic is not None and show in ("pop", "cut"):
                frames = work / f"f{k}"
                frames.mkdir()
                if show == "cut":
                    at = min(s_at + max(0.35, 0.3 * (e_at - s_at)), length - 0.6)
                    cut_frames(pic, photo, cut, length - at, frames)
                    pattern, x, y = "%04d.jpg", 0, 0
                else:
                    at = named_at(cs, times, product, s_at + 0.25 * (e_at - s_at))
                    at = min(max(at, 0.15), length - 0.6)
                    face = face_at(clip, [t0 + at, t0 + (at + length) / 2, t0 + length - 0.1], work, k)
                    x, y = pop_frames(pic, cut, length - at, face, frames)
                    pattern = "%04d.png"
                if at > 0:
                    inputs += ["-framerate", str(A.FPS), "-i", str(frames / pattern)]
                    idx = sum(1 for v in inputs if v == "-i") - 1
                    chain.append(f"[{idx}:v]setpts=PTS-STARTPTS+{at:.3f}/TB[o{k}]")
                    chain.append(f"[{last}][o{k}]overlay={x}:{y}:eof_action=pass[vp]")
                    last = "vp"
            for i, x in enumerate(cs):
                png = work / f"c{k}_{i}.png"
                caption_png(x, png)
                inputs += ["-i", str(png)]
                idx = sum(1 for v in inputs if v == "-i") - 1
                start, end = times[i]
                chain.append(f"[{last}][{idx}:v]overlay=0:0:enable='between(t,{start:.3f},{end:.3f})'[v{i + 1}]")
                last = f"v{i + 1}"
            out = work / f"p{k}.mp4"
            cmd = [A.FFMPEG, "-y", "-v", "error", *inputs, "-filter_complex", ";".join(chain), "-map", f"[{last}]",
                   "-map", "1:a", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                   "-r", str(A.FPS), "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "1", "-t", f"{length:.3f}", str(out)]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0 or not out.exists():
                raise A.JobFailed("Cutting one of the clips failed: " + r.stderr[-300:])
            parts.append(out)
        listing = work / "list.txt"
        listing.write_text("".join(f"file '{x.as_posix()}'\n" for x in parts))
        exports = A.PROJECTS / p["id"] / "exports"
        exports.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = exports / f"{re.sub(r'[^A-Za-z0-9._-]+', '_', name).strip('_') or 'UGC_short'}_{stamp}.mp4"   # (the /movie/ address takes no spaces)
        r = subprocess.run([A.FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
                            "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000", "-c:a", "aac",
                            "-b:a", "192k", "-movflags", "+faststart", str(dest)], capture_output=True, text=True)
        if r.returncode != 0 or not dest.exists():
            raise A.JobFailed("Putting the short together failed: " + r.stderr[-300:])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    with A.LOCK:
        p = A.P.get(job["project"])
        if p:
            p["movie"] = dest.name
            A.save_project(p)


# ---------------------------------------------------------------- the page

SHORT_FILE = re.compile(r"^[^/\\]+\.mp4$")
PRODUCT_FILE = re.compile(r"^/ugc/products/(u[a-z0-9]+)/(photo|cut)\.png$")


def poster(stem):
    """A still from a short in data/ugc/shorts (made the first time it is asked for), shown before it plays."""
    src = folder() / "shorts" / (stem + ".mp4")
    out = folder() / "posters" / (stem + ".jpg")
    if src.is_file() and not (out.is_file() and out.stat().st_mtime >= src.stat().st_mtime):
        out.parent.mkdir(exist_ok=True)
        subprocess.run([A.FFMPEG, "-y", "-v", "error", "-ss", "1.2", "-i", str(src), "-frames:v", "1", "-vf", "scale=540:-2",
                        "-q:v", "4", str(out)], capture_output=True)
    return out


def handle_get(handler, path, query):
    if path in ("/ugc", "/ugc/"):
        handler.send_file(HERE / "ugc.html")
    elif path == "/api/ugc":
        handler.send_json(view())
    elif path.startswith("/ugc/posters/") and path.endswith(".jpg") and "/" not in path[len("/ugc/posters/"):]:
        handler.send_file(poster(path[len("/ugc/posters/"):-4]))
    elif PRODUCT_FILE.match(path):
        m = PRODUCT_FILE.match(path)
        f = product_dir(m.group(1)) / f"{m.group(2)}.png"
        if not f.is_file():
            return False
        handler.send_file(f)
    elif path.startswith("/ugc/shorts/") and SHORT_FILE.match(path[len("/ugc/shorts/"):]):
        handler.send_file(folder() / "shorts" / path[len("/ugc/shorts/"):])
    else:
        return False
    return True


def handle_post(handler, path, b):
    parts = path.strip("/").split("/")          # api ugc ...
    if parts[2:] == ["creator"]:
        return add_creator(b)
    if len(parts) == 4 and parts[2] == "creator":
        return change_creator(parts[3], b)
    if len(parts) == 5 and parts[2] == "creator" and parts[4] == "remove":
        return remove_creator(parts[3])
    if parts[2:] == ["short"]:
        return new_short(b)
    if len(parts) == 5 and parts[2] == "short" and parts[4] == "again":
        return make_again(parts[3], b)
    if parts[2:] == ["write"]:
        return suggest(b)
    if len(parts) == 5 and parts[2] == "short" and parts[4] == "product":
        return reshow(parts[3], b)
    if len(parts) == 4 and parts[2] == "product":
        return change_product(parts[3], b)
    if len(parts) == 5 and parts[2] == "product" and parts[4] == "remove":
        return remove_product(parts[3])
    raise ValueError("Not found")
