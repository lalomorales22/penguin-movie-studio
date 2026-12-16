"""world_maker.py: turns one picture of a movie into a world that can be looked at all the way round (worlds/set.js
opens it, worlds.py keeps it and starts this program).

It is a program of its own, run with the picture engine's Python (ComfyUI's), which has what it needs: numpy, scipy,
PIL and torch. It is called twice for a world, before and after the one slow step, which is ComfyUI's:

    python world_maker.py canvas JOB.json    puts the shot's picture on a canvas twice as wide as high that stands for
                                             everything round the camera; what nobody knows yet is pure green
    (ComfyUI)                                the picture model paints the green: worlds.py puts that in the app's queue
    python world_maker.py finish JOB.json    finds where the model put the shot's picture, lays the sharp picture back
                                             in, works out how far away everything is, and writes the world's two pictures

JOB.json names the files and the settings (see canvas() and finish()). What goes on is told on standard output, one
JSON line at a time: {"stage": "words for the page"}, and at the end {"ok": true, ...facts} or {"error": "words"}.
Everything else that is printed goes to standard error, for the app's log.

Where the steps and their numbers come from: tests on an Apple M4 with 24 GB, 14 December 2026, on two pictures of
The Great Pour (an empty shore and an empty plain at night). The painted picture took 10 to 12 minutes, everything
here about a minute and a half, nearly all of it the distances.

Directions: a look-around picture goes 360 degrees round from left to right with straight ahead in its middle, and
from straight up at the top to straight down at the bottom. A camera is three numbers in degrees: lens (how wide its
picture is), tilt (up) and turn (to the right).
"""
import json
import math
import os
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None

GREEN = (0, 255, 0)
SMALL = 2048           # width of the painted picture, and of the one the distances are worked out from
LARGE = (5632, 8192)   # widths for the world's own picture: the first that keeps the shot's picture as sharp as it is
FIT_DEGREES = 0.5      # the shot's picture is laid back in only when its bits sit this near to where a camera puts them
FIT_ALIKE = 0.4        # and differ there by at most this share of their own contrast: three shots did by 0.16 to 0.27 in
                       # the seven paintings made of them, and by 0.51 to 0.88 in paintings of another shot. (Counted in
                       # plain brightness, a colourful picture that is found to the dot differs about as much as a pale
                       # one that is not there at all.)
DEPTH_MODEL = "moge_2_vitl_normal_fp16.safetensors"


class Stop(Exception):
    """Something the person has to know about, in words for them."""


OUT = sys.stdout       # main() keeps this for the app and sends everything else that is printed to standard error


def tell(**what):
    """One line for the app."""
    OUT.write(json.dumps(what) + "\n")
    OUT.flush()


def save(img, path):
    """A picture file that is there whole or not at all."""
    tmp = Path(str(path) + ".tmp")
    img.save(tmp, "PNG")
    os.replace(tmp, path)


# ---------------------------------------------------------------- one camera, two kinds of picture

def lens_for(w, h):
    """How many degrees wide the shot's picture is taken to be. Nobody knows what lens a painted picture has: 90 degrees
    was right enough for the app's wide pictures (1344 x 768), and the same lens on the other shapes is this."""
    f = math.hypot(w, h) * 672 / math.hypot(1344, 768)
    return round(2 * math.degrees(math.atan(w / 2 / f)), 3)


def tilt_for(horizon, w, h, lens):
    """The tilt up that makes the ground level, for a horizon seen at `horizon` in the picture (0 its top, 1 its bottom)."""
    f = (w / 2) / math.tan(math.radians(lens) / 2)
    return math.degrees(math.atan((horizon - 0.5) * h / f))


def to_around(u, v, iw, ih, W, H, lens, tilt, turn):
    """A point of the shot's picture -> where a camera with this lens, tilt and turn has it on the look-around picture."""
    f = (iw / 2) / math.tan(math.radians(lens) / 2)
    xc, yc, zc = (u - iw / 2 + 0.5) / f, -(v - ih / 2 + 0.5) / f, np.ones_like(u)
    p = math.radians(tilt)
    X, Y, Z = xc, yc * math.cos(p) + zc * math.sin(p), -yc * math.sin(p) + zc * math.cos(p)
    lon, lat = np.arctan2(X, Z) + math.radians(turn), np.arctan2(Y, np.hypot(X, Z))
    return (lon / (2 * math.pi) + 0.5) * W - 0.5, (0.5 - lat / math.pi) * H - 0.5


def to_shot(x, y, iw, ih, W, H, lens, tilt, turn):
    """And the other way: a point of the look-around picture -> where it is in the shot's picture."""
    f = (iw / 2) / math.tan(math.radians(lens) / 2)
    lon = ((x + 0.5) / W - 0.5) * 2 * math.pi - math.radians(turn)
    lat = (0.5 - (y + 0.5) / H) * math.pi
    X, Y, Z = np.cos(lat) * np.sin(lon), np.sin(lat), np.cos(lat) * np.cos(lon)
    p = math.radians(tilt)
    xc, yc, zc = X, Y * math.cos(p) - Z * math.sin(p), Y * math.sin(p) + Z * math.cos(p)
    return f * xc / zc + iw / 2 - 0.5, -f * yc / zc + ih / 2 - 0.5


def place(still, width, lens, tilt, turn=0.0):
    """The shot's picture on a look-around canvas that is pure green everywhere else. -> (picture, share it covers)"""
    W, H = width, width // 2
    img = still
    iw, ih = img.size
    # made smaller first, so one point of it is about one point of the canvas (no shimmer from skipped points)
    f_src = (iw / 2) / math.tan(math.radians(lens) / 2)
    shrink = (W / (2 * math.pi)) / f_src
    if shrink < 1:
        img = img.resize((max(2, round(iw * shrink)), max(2, round(ih * shrink))), Image.LANCZOS)
    a = np.asarray(img, dtype=np.float32)
    ih, iw = a.shape[:2]
    f = (iw / 2) / math.tan(math.radians(lens) / 2)

    lon = ((np.arange(W) + 0.5) / W - 0.5) * 2 * math.pi - math.radians(turn)
    lat = (0.5 - (np.arange(H) + 0.5) / H) * math.pi
    lon, lat = np.meshgrid(lon, lat)
    x, y, z = np.cos(lat) * np.sin(lon), np.sin(lat), np.cos(lat) * np.cos(lon)
    p = math.radians(tilt)
    xc, yc, zc = x, y * math.cos(p) - z * math.sin(p), y * math.sin(p) + z * math.cos(p)
    safe = np.where(zc > 1e-6, zc, 1.0)
    u = f * xc / safe + iw / 2 - 0.5
    v = -f * yc / safe + ih / 2 - 0.5
    inside = (zc > 1e-6) & (u >= 0) & (u <= iw - 1) & (v >= 0) & (v <= ih - 1)

    u0 = np.clip(np.floor(u).astype(int), 0, iw - 2)
    v0 = np.clip(np.floor(v).astype(int), 0, ih - 2)
    du, dv = np.clip(u - u0, 0, 1)[..., None], np.clip(v - v0, 0, 1)[..., None]
    samp = (a[v0, u0] * (1 - du) * (1 - dv) + a[v0, u0 + 1] * du * (1 - dv)
            + a[v0 + 1, u0] * (1 - du) * dv + a[v0 + 1, u0 + 1] * du * dv)
    canvas = np.empty((H, W, 3), dtype=np.float32)
    canvas[:] = GREEN
    canvas[inside] = samp[inside]
    return Image.fromarray(np.clip(canvas + 0.5, 0, 255).astype(np.uint8)), float(inside.mean())


# ---------------------------------------------------------------- where the picture model put the shot's picture

# The picture model keeps what the shot shows, but paints it at a size and a place of its own choosing, different for
# every picture: the shore came out 4% larger and 6 degrees to the right, the night plain 24% smaller. So look where each
# bit of the shot went, and find the camera that puts them all there.

def block_moves(canvas, painted, block=48, search=40):
    """For every bit of the shot on the canvas: x, y (its middle), dx, dy (where the painted picture has it), how much
    the two differ there, and the bit's own contrast (both the mean distance in brightness, of 255)."""
    can = np.asarray(canvas).astype(np.float32)
    pan = np.asarray(painted).astype(np.float32)
    inside = ~((can[..., 0] < 8) & (can[..., 1] > 247) & (can[..., 2] < 8))
    ys, xs = np.where(inside)
    y0, y1, x0, x1 = ys.min(), ys.max(), xs.min(), xs.max()
    g1, g2 = can.mean(-1), pan.mean(-1)
    H, W = g1.shape

    def err(b0, by, bx, dy, dx):
        yy, xx = by + dy, bx + dx
        if yy < 0 or xx < 0 or yy + block > H or xx + block > W:
            return None
        t = g2[yy:yy + block, xx:xx + block]
        return float(np.abs(b0 - (t - t.mean())).mean())

    rows = []
    for by in range(y0, y1 - block, block // 2):
        for bx in range(x0, x1 - block, block // 2):
            if not inside[by:by + block, bx:bx + block].all():
                continue
            blk = g1[by:by + block, bx:bx + block]
            if blk.std() < 8:                              # a flat sky tells nothing
                continue
            b0 = blk - blk.mean()
            best = None
            for dy in range(-search, search + 1, 2):       # every second point first, then the points around the best
                for dx in range(-search, search + 1, 2):
                    e = err(b0, by, bx, dy, dx)
                    if e is not None and (best is None or e < best[0]):
                        best = (e, dx, dy)
            for dy in range(best[2] - 1, best[2] + 2):
                for dx in range(best[1] - 1, best[1] + 2):
                    e = err(b0, by, bx, dy, dx)
                    if e is not None and e < best[0]:
                        best = (e, dx, dy)
            rows.append((bx + block / 2, by + block / 2, best[1], best[2], best[0], float(np.abs(b0).mean())))
    return np.array(rows)


def fit(canvas, painted, iw, ih, lens, tilt, turn=0.0, search=40):
    """The camera that puts the shot's bits where the painted picture has them, or None when there is too little in the
    shot to go by. The canvas was made with lens, tilt and turn."""
    from scipy.optimize import least_squares
    W, H = canvas.size
    while True:                                            # look further away while bits sit at the search's limit
        r = block_moves(canvas, painted, search=search)
        if len(r) < 8:
            return None
        at_limit = float(((np.abs(r[:, 2]) >= search - 1) | (np.abs(r[:, 3]) >= search - 1)).mean())
        if at_limit < 0.03 or search >= 120:
            break
        search = int(search * 1.6)
    g = r[r[:, 4] <= np.percentile(r[:, 4], 70)]           # the third that fits worst says little
    u, v = to_shot(g[:, 0], g[:, 1], iw, ih, W, H, lens, tilt, turn)
    qx, qy = g[:, 0] + g[:, 2], g[:, 1] + g[:, 3]

    def resid(prm):
        x, y = to_around(u, v, iw, ih, W, H, *prm)
        return np.concatenate([x - qx, y - qy])

    s = least_squares(resid, [lens, tilt, turn], loss="soft_l1", f_scale=2.0)
    x, y = to_around(u, v, iw, ih, W, H, *s.x)
    return {"lens": round(float(s.x[0]), 3), "tilt": round(float(s.x[1]), 3), "turn": round(float(s.x[2]), 3),
            "bits": int(len(g)), "searched": search, "differ": round(float(np.median(g[:, 4])), 1),
            "unlike": round(float(np.median(g[:, 4] / g[:, 5])), 2),             # 0: the same, 1: nothing in common
            "left_over": round(float(np.median(np.hypot(x - qx, y - qy))) / (W / 360), 2)}


def find_shot(still, canvas, painted, lens, tilt, rounds=4):
    """Where the picture model painted the shot: fit once, then place the shot anew with the camera just found and fit
    again until the numbers stand still. When the model changed the scene's size a lot, a bit of the canvas looks like no
    bit of the painted picture, and the first fit is only rough."""
    iw, ih = still.size
    rep = fit(canvas, painted, iw, ih, lens, tilt)
    for _ in range(rounds if rep else 0):
        again = place(still, canvas.size[0], rep["lens"], rep["tilt"], rep["turn"])[0]
        nxt = fit(again, painted, iw, ih, rep["lens"], rep["tilt"], rep["turn"])
        if nxt is None:
            break
        moved = max(abs(nxt[k] - rep[k]) for k in ("lens", "tilt", "turn"))
        rep = nxt
        if moved < 0.05:
            break
    return rep


def is_there(found):
    """Whether what find_shot() found is the shot, and not just the likeliest spot in a picture of something else."""
    return bool(found) and found["left_over"] <= FIT_DEGREES and found["unlike"] <= FIT_ALIKE


# ---------------------------------------------------------------- the join at the back

def level(img, band=4, reach=None, cap=40.0, blur=9):
    """Smooth the line where a look-around picture's left edge meets its right edge: half of what the two differ by in
    colour is taken from each side, fading out over an eighth of the width, and the line itself is blurred a little."""
    from scipy import ndimage
    H, W, _ = img.shape
    reach = reach or W // 8
    left, right = img[:, :band].mean(1), img[:, -band:].mean(1)
    d = ndimage.gaussian_filter1d(left - right, sigma=10, axis=0, mode="nearest")
    d = np.clip(d, -cap, cap)                                        # a hill on one side and sky on the other are left alone
    fade = (1 - np.arange(reach) / reach) ** 2                       # 1 at the join, 0 at `reach`
    out = img.copy()
    out[:, :reach] -= 0.5 * d[:, None, :] * fade[None, :, None]
    out[:, W - reach:] += 0.5 * d[:, None, :] * fade[::-1][None, :, None]
    rolled = np.roll(out, W // 2, axis=1)                            # the join is now in the middle
    soft = ndimage.gaussian_filter1d(rolled, sigma=2.0, axis=1, mode="wrap")
    x = np.abs(np.arange(W) - (W // 2 - 0.5))
    k = np.clip(1 - x / blur, 0, 1)[None, :, None]
    rolled = rolled * (1 - k) + soft * k
    return np.roll(rolled, -(W // 2), axis=1)


# ---------------------------------------------------------------- the sharp picture, laid back in

def colour_change(part, samp, inside, edge, sigma):
    """The 3 x 4 change of colours that turns the painted picture's into the shot's, measured where both show the same
    things (softened by `sigma` points, so a shift of a few points does not matter)."""
    from scipy.ndimage import gaussian_filter
    m = inside.astype(np.float32)
    w = np.maximum(gaussian_filter(m, sigma), 1e-4)[..., None]
    P = np.stack([gaussian_filter(part[..., c] * m, sigma) for c in range(3)], -1) / w
    F = np.stack([gaussian_filter(samp[..., c] * m, sigma) for c in range(3)], -1) / w
    sel = inside & (edge > 2 * sigma)
    X = np.concatenate([P[sel], np.full((int(sel.sum()), 1), 255.0, np.float32)], 1).astype(np.float64)
    lam = 0.02 * len(X) * 255.0 ** 2 / 3            # pulls gently towards "no change" where colours are few
    eye = np.concatenate([np.eye(3), np.zeros((1, 3))])
    M = np.linalg.solve(X.T @ X + lam * np.eye(4), X.T @ F[sel].astype(np.float64) + lam * eye)
    return M[:3], M[3] * 255.0


def recolour(a, change):
    """That change, done. What it adds to every point is taken back in the dark, so a black sky stays black (added to
    black it shows as a lighter band round the shot)."""
    A, b = change
    return np.clip(a @ A + b * np.clip(a.mean(-1, keepdims=True) / 32.0, 0, 1), 0, 255)


def meeting(still, painted, change, cam, reach=32.0, soft=2.5):
    """How much brighter (or darker) the painted surroundings have to be made to meet the shot's picture: 3 numbers to
    multiply by for each dot of a small look-around picture. At the shot's edge it is what the two differ by there,
    and `reach` degrees further out it is nothing. So the shot keeps its own tones up to its edge, and no box shows
    where a grassy plain is lit in the shot and dim beside it."""
    from scipy import ndimage as nd
    W, H = 1024, 512
    px = W / 360
    P = recolour(np.asarray(painted.resize((W, H), Image.BOX), dtype=np.float32), change)
    F = np.asarray(place(still, W, *cam)[0]).astype(np.float32)
    m = ~((F[..., 0] < 8) & (F[..., 1] > 247) & (F[..., 2] < 8))

    def soften(z):
        return nd.gaussian_filter(z, soft * px)

    w = np.maximum(soften(m.astype(np.float32)), 1e-3)[..., None]
    Fs = np.stack([soften(F[..., c] * m) for c in range(3)], -1) / w
    Ps = np.stack([soften(P[..., c] * m) for c in range(3)], -1) / w
    each = np.clip((Fs + 6) / (Ps + 6), 0.55, 2.4)
    all3 = np.clip((Fs.mean(-1, keepdims=True) + 6) / (Ps.mean(-1, keepdims=True) + 6), 0.55, 2.4)
    g = np.sqrt(each * all3)                                   # all of the change in brightness, half of the one in colour
    core = nd.binary_erosion(m, iterations=2)
    if not core.any():
        return np.ones((H, W, 3), np.float32)
    far, (iy, ix) = nd.distance_transform_edt(~core, return_indices=True)        # outside: as at the nearest spot of the edge
    out = np.stack([nd.gaussian_filter(g[iy, ix][..., c], 3 * px, mode=("nearest", "wrap")) for c in range(3)], -1)
    k = np.clip(1 - far / px / reach, 0, 1)[..., None]
    return (1 + (np.where(core[..., None], g, out) - 1) * k * k * (3 - 2 * k)).astype(np.float32)


def lay_in(still, painted, width, lens, tilt, turn, fade=3.0):
    """The painted picture at `width`, brought to the shot's colours, with the shot's own sharp picture in it, which fades
    out over the last `fade` degrees before its edge."""
    from scipy.ndimage import map_coordinates, spline_filter
    W, H = width, width // 2
    base = painted if painted.size == (W, H) else painted.resize((W, H), Image.LANCZOS)
    img = still
    iw, ih = img.size
    f_src = (iw / 2) / math.tan(math.radians(lens) / 2)
    shrink = (W / (2 * math.pi)) / f_src               # points of the result for one point of the shot, at its middle
    if shrink < 1:
        img = img.resize((max(2, round(iw * shrink)), max(2, round(ih * shrink))), Image.LANCZOS)
    a = np.asarray(img, dtype=np.float32)
    ih, iw = a.shape[:2]
    f = (iw / 2) / math.tan(math.radians(lens) / 2)

    # only the part of the result the shot can reach
    half_w, half_h = math.radians(lens) / 2 * 1.6 + 0.05, math.atan((ih / 2) / f) + 0.05
    x0 = max(0, int((0.5 + (math.radians(turn) - half_w) / (2 * math.pi)) * W))
    x1 = min(W, int((0.5 + (math.radians(turn) + half_w) / (2 * math.pi)) * W) + 1)
    y0 = max(0, int((0.5 - (math.radians(tilt) + half_h) / math.pi) * H))
    y1 = min(H, int((0.5 - (math.radians(tilt) - half_h) / math.pi) * H) + 1)
    x, y = np.meshgrid(np.arange(x0, x1, dtype=np.float32), np.arange(y0, y1, dtype=np.float32))
    u, v = to_shot(x, y, iw, ih, W, H, lens, tilt, turn)
    inside = (u >= 0) & (u <= iw - 1) & (v >= 0) & (v <= ih - 1)
    edge = np.minimum(np.minimum(u, iw - 1 - u), np.minimum(v, ih - 1 - v))     # the shot's points to its nearest edge
    # the shot is read with smooth curves through its points, which keeps more of its fine detail than straight lines
    uu, vv = np.clip(u, 0, iw - 1), np.clip(v, 0, ih - 1)
    samp = np.stack([map_coordinates(spline_filter(a[..., c], order=3, mode="nearest"), [vv, uu], order=3,
                                     mode="nearest", prefilter=False) for c in range(3)], -1)
    samp = np.clip(samp, 0, 255).astype(np.float32)

    out = np.asarray(base).copy()
    change = colour_change(out[y0:y1, x0:x1].astype(np.float32), samp, inside, edge * (W / (2 * math.pi)) / f, max(2.0, W / 1408 * 4))
    gain = [Image.fromarray(g).resize((W, H), Image.BICUBIC)
            for g in np.moveaxis(meeting(still, painted, change, (lens, tilt, turn)), -1, 0)]
    for r in range(0, H, 256):                     # the whole picture, in strips to spare memory
        strip = recolour(out[r:r + 256].astype(np.float32), change)
        strip *= np.stack([np.asarray(g.crop((0, r, W, min(H, r + 256)))) for g in gain], -1)
        out[r:r + 256] = np.clip(strip + 0.5, 0, 255).astype(np.uint8)
    t = np.clip(edge / max(1e-6, fade / lens * iw), 0, 1)
    t = np.where(inside, t * t * (3 - 2 * t), 0.0)[..., None].astype(np.float32)
    part = out[y0:y1, x0:x1].astype(np.float32)
    out[y0:y1, x0:x1] = np.clip(samp * t + part * (1 - t) + 0.5, 0, 255).astype(np.uint8)
    return Image.fromarray(out)


def wide_enough(still, lens):
    """The width of the world's picture that keeps the shot's picture as sharp as it is."""
    f = (still.size[0] / 2) / math.tan(math.radians(lens) / 2)
    return next((W for W in LARGE if W / (2 * math.pi) / f >= 1), LARGE[-1])


# ---------------------------------------------------------------- how far away everything is

def distances(around, comfy, model):
    """How far away everything in a look-around picture is, in no particular unit (H x W numbers, the sky far behind
    everything else). It is MoGe 2, with the code ComfyUI has for it, but not inside ComfyUI: its own node for this
    (MoGePanoramaInference) ends ComfyUI on a Mac, because it hands half-precision numbers to a part of torch that cannot
    take them on the processor. Here the picture is cut into its twelve views in full precision. It runs on the
    processor only: about a minute and 5 to 6 GB on an M4."""
    argv, sys.argv = sys.argv, [sys.argv[0], "--cpu"]          # ComfyUI's code reads the command line when it is loaded
    sys.path.insert(0, str(comfy))
    try:
        import torch
        import comfy.utils as comfy_utils
        from comfy.ldm.moge import panorama as P
        from comfy.ldm.moge.model import MoGeModel
    except ImportError as e:
        print("cannot load MoGe from ComfyUI:", repr(e), file=sys.stderr)
        raise Stop("This ComfyUI is too old to work out distances from a picture. Update ComfyUI (its own updater or "
                   "“git pull”), then press the button again: the painted picture is kept.")
    finally:
        sys.argv = argv
    net = MoGeModel(comfy_utils.load_torch_file(str(model), safe_load=True))
    W, H = around.size
    image = torch.from_numpy(np.asarray(around, dtype=np.float32) / 255.0)
    merge_w, merge_h = min(W, SMALL), min(W, SMALL) // 2
    extrinsics, intrinsics = P.get_panorama_cameras()
    views = P.split_panorama_image(image.movedim(-1, -3).contiguous(), extrinsics, intrinsics, 512)
    found, masks, n = [], [], views.shape[0]
    with torch.no_grad():
        for k in range(n):           # one at a time: four at a time took 12 GB and was no faster
            tell(stage=f"Working out how far away everything is: view {k + 1} of {n}")
            r = net.infer(views[k:k + 1], resolution_level=5, fov_x=90.0, force_projection=True,
                          apply_mask=False, apply_metric_scale=False, refine_steps=3)
            found.extend(list(r["points"].float().norm(dim=-1).cpu().numpy()))
            masks.extend(list(r["mask"].cpu().numpy()))
    tell(stage="Putting the twelve views together")
    depth, kept = P.merge_panorama_depth(merge_w, merge_h, found, masks, list(extrinsics), intrinsics)
    depth, kept = torch.from_numpy(depth), torch.from_numpy(kept)
    if kept.any() and not kept.all():      # what no view called solid (the sky) goes far away
        depth = torch.where(kept, depth, torch.quantile(depth[kept], 0.95) * 5.0)
    return depth.numpy().astype(np.float32)


def camera_height(distance):
    """How high the camera stands above the ground, in the units of `distance`: the middle height of what it sees between
    22 and 72 degrees below the horizon, all around."""
    H = distance.shape[0]
    rows = np.arange(int(H * 0.62), int(H * 0.90))
    up = np.sin((0.5 - (rows + 0.5) / H) * math.pi)[:, None]
    y = distance[rows] * up
    return float(np.median(-y[np.isfinite(y)]))


def write_nearness(distance, path):
    """How near everything is, for worlds/set.js: one camera height divided by the distance, two bytes a dot, the
    low one first; 65535 means `most`. -> the numbers the page needs to read it."""
    high = camera_height(distance)
    if not high > 0:
        raise Stop("No ground could be made out below the camera in this picture, so nobody could stand in it.")
    near = np.where(np.isfinite(distance) & (distance > 0), high / np.maximum(distance, 1e-9), 0.0)
    most = float(min(4.0, max(1.5, np.percentile(near, 99.99) * 1.2)))
    raw = np.clip(np.rint(near / most * 65535.0), 0, 65535).astype("<u2")
    tmp = Path(str(path) + ".tmp")
    tmp.write_bytes(raw.tobytes())
    os.replace(tmp, path)
    return {"size": [int(distance.shape[1]), int(distance.shape[0])], "most": round(most, 6)}


# ---------------------------------------------------------------- the two calls

def open_picture(path):
    try:
        return Image.open(path).convert("RGB")
    except (OSError, ValueError) as e:
        raise Stop(f"A picture could not be read: {Path(path).name} ({e}).")


def canvas(job):
    """{"still": the shot's picture, "horizon": where its horizon is (0 top, 1 bottom), "canvas": the file to write}"""
    still = open_picture(job["still"])
    w, h = still.size
    lens = lens_for(w, h)
    tilt = tilt_for(float(job["horizon"]), w, h, lens)
    img, share = place(still, SMALL, lens, tilt)
    save(img, job["canvas"])
    return {"lens": lens, "tilt": round(tilt, 3), "share": round(share, 3), "size": list(img.size)}


def finish(job):
    """{"still", "horizon", "canvas": as for canvas(); "painted": what the picture model made of it; "around" and
    "nearness": the files to write; "comfy": ComfyUI's folder; "model": MoGe's file}"""
    took, t = {}, time.time()

    def lap(name):
        nonlocal t
        took[name] = round(time.time() - t, 1)
        t = time.time()

    still, green, painted = open_picture(job["still"]), open_picture(job["canvas"]), open_picture(job["painted"])
    w, h = still.size
    if painted.size != green.size:
        painted = painted.resize(green.size, Image.LANCZOS)
    tell(stage="Finding the shot’s picture in the painted one")
    lens = lens_for(w, h)
    tilt = tilt_for(float(job["horizon"]), w, h, lens)
    found = find_shot(still, green, painted, lens, tilt)
    good = is_there(found)
    cam = [found[k] for k in ("lens", "tilt", "turn")] if good else [lens, tilt, 0.0]
    lap("find")
    tell(stage="Closing the picture at the back")
    joined = Image.fromarray(np.clip(level(np.asarray(painted, dtype=np.float64)), 0, 255).round().astype(np.uint8))
    if good:
        tell(stage="Laying the sharp picture back in")
        wide = wide_enough(still, cam[0])
        small = lay_in(still, joined, SMALL, *cam)
        large = lay_in(still, joined, wide, *cam)
    else:              # the model painted something else there: its own picture is all there is
        small = large = joined
    save(large, job["around"])
    size = list(large.size)
    del large, painted, green
    lap("lay_in")
    tell(stage="Working out how far away everything is")
    distance = distances(small, Path(job["comfy"]), Path(job["model"]))
    facts = write_nearness(distance, job["nearness"])
    lap("distances")
    return {"film": {"lens": cam[0], "tilt": round(cam[1], 3), "turn": cam[2], "shape": round(w / h, 4)}, "laid_in": good,
            "fit": found, "ground": facts, "picture": size, "took": took}


def main():
    global OUT
    # what the app reads has the standard output to itself; whatever else is printed goes to its log
    OUT = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    try:
        what, path = sys.argv[1:3]
        job = json.loads(Path(path).read_text(encoding="utf-8"))
        tell(ok=True, **{"canvas": canvas, "finish": finish}[what](job))
    except Stop as e:
        tell(error=str(e))
        return 1
    except MemoryError:
        tell(error="This computer ran out of memory for this step. Close other programs and try again: the painted picture is kept.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
