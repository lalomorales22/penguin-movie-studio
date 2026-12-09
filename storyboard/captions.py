"""captions.py: words on the finished movie.

Two kinds, both written per shot on the project page:
  - captions: a shot's narration line, shown on the picture while the shot plays, when the project's Captions
    switch is on (bottom or top of the picture, three looks, three sizes);
  - a title: big words over the middle of one shot ("CHAPTER ONE", a place, a date), shown whenever a shot has
    them. A second line is set smaller.
They are drawn here as see-through pictures with Pillow and laid over the movie by ffmpeg while it is joined,
so they look the same on every computer. A .srt file with the same lines is written next to the movie, for
sites that take captions as a file.

    state()                          {"ready", "why", "styles", "sizes", "places"} for the page
    settings(p)                      a project's caption settings, with the defaults filled in
    events(rows, opts, size)         what is shown when: [{kind, start, end, lines}]
    render(evs, opts, size, folder)  draw each event as a PNG cut to its own size; adds file, x, y to each
    overlay(evs, first, fps)         the ffmpeg inputs and filter that lay them over the picture
    srt(evs)                         the same lines as a .srt text
    preview(picture, caption, title, opts, size)   one JPEG: how a shot's words will look on its picture
"""
import io
import platform
from pathlib import Path

STYLES = (("clean", "Clean"), ("box", "On a dark band"), ("bold", "Big and bold"))
SIZES = (("small", "Small"), ("medium", "Medium"), ("large", "Large"))
PLACES = (("bottom", "At the bottom"), ("top", "At the top"))
DEFAULT = {"on": False, "style": "clean", "size": "medium", "place": "bottom"}
SCALE = {"small": 0.047, "medium": 0.060, "large": 0.078}     # letter height as a share of the picture's short side
LEAD, TAIL = 0.15, 0.12      # a caption comes this long after its shot begins and goes this long before it ends
VOICE_AT = 0.45              # a narration line starts this long after its shot begins (app.py, voices.track)
TITLE_IN = 0.25              # a title comes this long after its shot begins and goes this long before it ends
FADE = 0.35                  # how long a title takes to appear and to go
WHITE, INK = (255, 255, 255), (0, 0, 0)

_MAC, _WIN = "/System/Library/Fonts/", "C:/Windows/Fonts/"
# (file, the style name wanted inside a collection). The first one that opens is used.
FONTS = {
    "text": [(_MAC + "Avenir Next.ttc", "Demi Bold"), (_MAC + "HelveticaNeue.ttc", "Bold"),
             (_MAC + "Supplemental/Arial Bold.ttf", ""), (_WIN + "seguisb.ttf", ""), (_WIN + "segoeuib.ttf", ""),
             (_WIN + "arialbd.ttf", ""), ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", ""),
             ("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "")],
    "heavy": [(_MAC + "Supplemental/Impact.ttf", ""), (_MAC + "Avenir Next Condensed.ttc", "Heavy"),
              (_MAC + "Supplemental/Arial Black.ttf", ""), (_WIN + "impact.ttf", ""), (_WIN + "ariblk.ttf", ""),
              (_WIN + "arialbd.ttf", ""), ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "")],
}
_FOUND, _CACHE = {}, {}


def _pillow():
    from PIL import Image, ImageDraw, ImageFilter, ImageFont  # noqa: F401  (comes with the picture engine's Python)
    return Image, ImageDraw, ImageFilter, ImageFont


def state():
    try:
        _pillow()
        return {"ready": True, "why": "", "styles": STYLES, "sizes": SIZES, "places": PLACES}
    except Exception:  # only when the app runs on a Python without the engine's packages
        return {"ready": False, "why": "Captions need the Pillow package, which comes with the picture engine. "
                                       f"Run the setup again on {platform.node() or 'this computer'}.",
                "styles": STYLES, "sizes": SIZES, "places": PLACES}


def settings(p):
    """A project's caption settings with the defaults filled in (and nothing unknown)."""
    have = (p or {}).get("captions") or {}
    out = dict(DEFAULT)
    out["on"] = bool(have.get("on"))
    for key, known in (("style", STYLES), ("size", SIZES), ("place", PLACES)):
        if have.get(key) in [k for k, _ in known]:
            out[key] = have[key]
    return out


def _face(role):
    """(file, index) of the first font of that role that is on this computer, or None."""
    if role not in _FOUND:
        _, _, _, ImageFont = _pillow()
        _FOUND[role] = None
        for path, want in FONTS[role]:
            if not Path(path).is_file():
                continue
            pick = None
            for i in range(24):
                try:
                    name = ImageFont.truetype(path, 20, index=i).getname()[1]
                except Exception:
                    break
                if pick is None:
                    pick = i
                if not want or name == want:
                    pick = i
                    break
            if pick is not None:
                _FOUND[role] = (path, pick)
                break
    return _FOUND[role]


def font(role, px):
    px = max(8, int(round(px)))
    if (role, px) not in _CACHE:
        _, _, _, ImageFont = _pillow()
        face = _face(role)
        if face:
            _CACHE[(role, px)] = ImageFont.truetype(face[0], px, index=face[1])
        else:  # no known font file: Pillow's own
            try:
                _CACHE[(role, px)] = ImageFont.load_default(size=px)
            except TypeError:
                _CACHE[(role, px)] = ImageFont.load_default()
    return _CACHE[(role, px)]


def _nice(text):
    """Straight quotation marks become curly ones."""
    out, opened = [], False
    for ch in text:
        if ch == '"':
            out.append("\u201d" if opened else "\u201c")
            opened = not opened
        elif ch == "'":
            out.append("\u2019")
        else:
            out.append(ch)
    return "".join(out)


def _width(text, f):
    return f.getlength(text)


def wrap(text, f, width):
    """The words on as few lines as fit the width. Two lines are balanced, and split after a sentence or a
    comma where that leaves them fairly even."""
    words = text.split()
    if not words:
        return []
    if _width(text, f) <= width:
        return [" ".join(words)]
    best = None
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        wa, wb = _width(a, f), _width(b, f)
        if max(wa, wb) > width:
            continue
        cost = abs(wa - wb)
        end = a.rstrip("\u201d\"")[-1:]
        cost -= 0.6 * width if end in ".:!?" else 0.32 * width if end in ",;" else 0
        if best is None or cost < best[0]:
            best = (cost, [a, b])
    if best:
        return best[1]
    lines, line = [], ""                      # more than two lines: fill them one after another
    for w in words:
        if line and _width(line + " " + w, f) > width:
            lines.append(line)
            line = w
        else:
            line = (line + " " + w).strip()
    return lines + ([line] if line else [])


def _letter(size, opts):
    w, h = size
    px = min(w, h) * SCALE.get(opts.get("size"), SCALE["medium"])
    bold = opts.get("style") == "bold"
    return font("heavy" if bold else "text", px * (1.12 if bold else 1.0)), px


def pages(text, size, opts):
    """A caption's lines, in pages of two (three on a tall picture)."""
    f, _px = _letter(size, opts)
    text = _nice(" ".join((text or "").split()))
    if opts.get("style") == "bold":
        text = text.upper()
    lines = wrap(text, f, size[0] * (0.84 if size[0] >= size[1] else 0.88))
    per = 2 if size[0] >= size[1] else 3
    return [lines[i:i + per] for i in range(0, len(lines), per)]


def events(rows, opts, size, total=None):
    """What is shown when. rows: one per shot in the movie, {"begin", "seconds", "caption", "title", "voice"}
    (voice = how long the narrator takes for the line, or None when it is not spoken)."""
    out, caps = [], []
    if opts.get("on"):
        for n, r in enumerate(rows):
            if (r.get("caption") or "").strip():
                spoken = r.get("voice")
                start = r["begin"] + (VOICE_AT - 0.15 if spoken else LEAD)
                end = r["begin"] + r["seconds"] - TAIL
                if spoken:                       # a line that runs past its shot stays until it has been said
                    end = max(end, r["begin"] + VOICE_AT + spoken + 0.30)
                reply = (r.get("reply") or "").strip()
                if reply:
                    # a line and its answer: each shown while it is said (or each for half the shot when unspoken)
                    turn = r["begin"] + VOICE_AT + r["split"] if spoken and r.get("split") else (start + end) / 2
                    caps.append([start, turn - 0.2, n, r["caption"]])
                    caps.append([turn - 0.12, end, n, reply])
                    continue
                caps.append([start, end, n, r["caption"]])
        for k, c in enumerate(caps):
            if k + 1 < len(caps):
                c[1] = min(c[1], caps[k + 1][0] - 0.08)
            if total:
                c[1] = min(c[1], total - 0.04)
            pp = pages(c[3], size, opts)
            if not pp or c[1] - c[0] < 0.3:
                continue
            weight = [max(8, sum(len(line) for line in pg)) for pg in pp]
            at = c[0]
            for pg, wt in zip(pp, weight):
                d = (c[1] - c[0]) * wt / sum(weight)
                out.append({"kind": "caption", "start": round(at, 3), "end": round(at + d - (0.06 if len(pp) > 1 else 0), 3),
                            "lines": pg, "shot": c[2]})
                at += d
    for n, r in enumerate(rows):
        words = [x.strip() for x in (r.get("title") or "").replace("\r", "").replace("|", "\n").split("\n") if x.strip()]
        if words:
            start = r["begin"] + min(TITLE_IN, r["seconds"] / 6)
            end = max(start + 0.8, r["begin"] + r["seconds"] - min(TITLE_IN, r["seconds"] / 6))
            if total:
                end = min(end, total - 0.04)
            out.append({"kind": "title", "start": round(start, 3), "end": round(end, 3), "lines": words[:4], "shot": n})
    return sorted(out, key=lambda e: (e["start"], e["kind"]))


def _shadowed(layer, blur, dy, strength=0.85):
    Image, _, ImageFilter, _ = _pillow()
    a = layer.getchannel("A").filter(ImageFilter.GaussianBlur(blur))
    dark = Image.new("RGBA", layer.size, INK + (0,))
    dark.putalpha(a.point(lambda v: int(min(255, v * strength * 1.7))))
    under = Image.new("RGBA", layer.size, (0, 0, 0, 0))
    under.paste(dark, (0, dy))
    return Image.alpha_composite(under, layer)


def draw(ev, opts, size):
    """One event as a see-through picture the size of the movie."""
    Image, ImageDraw, _, _ = _pillow()
    w, h = size
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(out)
    tall = h > w
    if ev["kind"] == "title":
        base = min(w, h)
        heavy = opts.get("style") == "bold"
        y, blocks = 0, []
        for k, line in enumerate(ev["lines"]):
            line = _nice(line)
            px = base * (0.150 if k == 0 else 0.068)
            role = "heavy" if (heavy or k == 0) else "text"
            f = font(role, px)
            while px > 12 and _width(line, f) > w * 0.88:
                px -= 2
                f = font(role, px)
            blocks.append((line, f, px, y))
            y += px * (1.16 if k == 0 else 1.3)
        top = h * 0.47 - y / 2
        for line, f, px, yy in blocks:
            d.text(((w - _width(line, f)) / 2, top + yy), line, font=f, fill=WHITE,
                   stroke_width=max(2, int(round(px * 0.045))), stroke_fill=INK)
        return _shadowed(out, blur=max(3, base // 60), dy=max(2, base // 160))
    f, px = _letter(size, opts)
    lines = ev["lines"]
    step = px * 1.26
    block = step * (len(lines) - 1) + px
    edge = h * ((0.15 if tall else 0.065) if opts.get("place") != "top" else (0.11 if tall else 0.06))
    y = edge if opts.get("place") == "top" else h - edge - block
    style = opts.get("style")
    if style == "box":
        pad = px * 0.42
        widest = max(_width(line, f) for line in lines)
        d.rounded_rectangle([(w - widest) / 2 - pad * 1.4, y - pad, (w + widest) / 2 + pad * 1.4, y + block + pad * 1.25],
                            radius=px * 0.35, fill=INK + (168,))
    stroke = 0 if style == "box" else max(2, int(round(px * (0.13 if style == "bold" else 0.10))))
    for line in lines:
        d.text(((w - _width(line, f)) / 2, y), line, font=f, fill=WHITE, stroke_width=stroke, stroke_fill=INK)
        y += step
    return out if style == "box" else _shadowed(out, blur=max(2, int(px / 7)), dy=max(1, int(px / 14)))


def render(evs, opts, size, folder):
    """Draw every event, cut to its own box, into folder. Adds "file", "x", "y" to each; drops empty ones."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    kept = []
    for n, ev in enumerate(evs):
        im = draw(ev, opts, size)
        box = im.getbbox()
        if not box:
            continue
        box = (box[0] & ~1, box[1] & ~1, box[2], box[3])       # an even corner: the colors line up
        ev = dict(ev, file=folder / f"words_{n:03d}.png", x=box[0], y=box[1])
        im.crop(box).save(ev["file"])
        kept.append(ev)
    return kept


def overlay(evs, first, fps, source="[0:v]"):
    """(the extra ffmpeg inputs, the filter chain, the label of the finished picture) for laying the rendered
    events over `source`. `first` is the number the first extra input gets."""
    inputs, chain, last = [], [], source
    for k, ev in enumerate(evs):
        n, out = first + k, f"[w{k}]"
        span = f"enable='between(t,{ev['start']:.3f},{ev['end']:.3f})'"
        if ev["kind"] == "title":               # a title fades in and out: it plays as a little see-through film
            d = max(0.5, ev["end"] - ev["start"])
            fade = min(FADE, d / 3)
            inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{d:.3f}", "-i", str(ev["file"])]
            chain.append(f"[{n}:v]format=rgba,fade=t=in:st=0:d={fade:.3f}:alpha=1,fade=t=out:st={d - fade:.3f}:d={fade:.3f}:alpha=1,"
                         f"setpts=PTS+{ev['start']:.3f}/TB[t{k}]")
            chain.append(f"{last}[t{k}]overlay=x={ev['x']}:y={ev['y']}:eof_action=pass:{span}{out}")
        else:
            inputs += ["-i", str(ev["file"])]
            chain.append(f"{last}[{n}:v]overlay=x={ev['x']}:y={ev['y']}:{span}{out}")
        last = out
    return inputs, ";".join(chain), last


def _clock(t):
    ms = int(round(max(0.0, t) * 1000))
    return "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def srt(evs):
    """The events as a .srt text."""
    out = []
    for n, ev in enumerate(evs, 1):
        out.append(f"{n}\n{_clock(ev['start'])} --> {_clock(ev['end'])}\n" + "\n".join(ev["lines"]) + "\n")
    return "\n".join(out)


def preview(picture, caption, title, opts, size):
    """A JPEG of the shot's picture (or a plain grey one) at the movie's shape with its words on it."""
    Image, _, _, _ = _pillow()
    w, h = size
    w, h = w * 2, h * 2                                  # twice the movie's size: easier to look at
    if picture and Path(picture).is_file():
        im = Image.open(picture).convert("RGB")
        k = max(w / im.width, h / im.height)
        im = im.resize((max(w, round(im.width * k)), max(h, round(im.height * k))), Image.LANCZOS)
        x, y = (im.width - w) // 2, (im.height - h) // 2
        im = im.crop((x, y, x + w, y + h))
    else:
        im = Image.new("RGB", (w, h), (92, 104, 120))
    im = im.convert("RGBA")
    row = {"begin": 0.0, "seconds": 5.0, "caption": caption, "title": title, "voice": None}
    for ev in events([row], dict(opts, on=True), (w, h)):
        if ev["kind"] == "title" or ev["start"] < 1.0:    # the title and the caption's first page
            im = Image.alpha_composite(im, draw(ev, opts, (w, h)))
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=88)
    return buf.getvalue()
