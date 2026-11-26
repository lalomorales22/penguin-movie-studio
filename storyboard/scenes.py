"""scenes.py: carrying a scene on from one shot into the next.

The video model makes five seconds at a time. A scene that needs longer is carried on: the next shot has no
picture of its own, it starts on the last frame of the shot before it ("Continue this scene" on the project
page, or "The video starts from: the end of the shot before"). Two things make such a join clean, and both are
done here to the new clip as soon as it is made:

  - its first frame is the frame the shot before ended on, which would be seen twice: it is dropped;
  - the light is kept as it is at the start. The fast video model lets a picture drift brighter and paler over
    a clip, like a haze rising. In a scene carried on over several shots each shot would start from the last
    one's haze and add its own. So every frame's brightness, contrast and color are brought back to those of
    the frame the clip started from, which is the frame the shot before ended on: a shift and a gain per
    color, smoothed over nine frames so the correction itself cannot flicker. The light then runs through
    the join unbroken. (A shot can switch this off, for a scene whose light is meant to change.)

Standard library, plus numpy for the light (it comes with the picture engine's Python; without it the first
frame is still dropped).
"""
import re
import shutil
import subprocess
from pathlib import Path


def _tools():
    ffmpeg = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    return ffmpeg, shutil.which("ffprobe") or str(Path(ffmpeg).with_name("ffprobe"))


def video_size(path):
    """(width, height) of a video file, or None."""
    r = subprocess.run([_tools()[1], "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0:s=x", str(path)], capture_output=True, text=True)
    m = re.match(r"(\d+)x(\d+)", r.stdout.strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def carry_on(src, dst, fps, steady=True):
    """Write clip `src` to `dst` as the continuation of the shot before it (see the top of this file).
    Returns a few words for the log; raises ValueError when the clip cannot be written."""
    ffmpeg = _tools()[0]
    save = ["-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps), "-crf", "14", "-movflags", "+faststart", str(dst)]
    note = "first frame dropped"
    size, frames, np = video_size(src), None, None
    if steady and size:
        try:
            import numpy as np
            w, h = size
            raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(src), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                 capture_output=True).stdout
            n = len(raw) // (w * h * 3)
            if n >= 14:
                frames = np.frombuffer(raw, np.uint8, n * w * h * 3).reshape(n, h, w, 3)
        except Exception as e:  # no numpy, or too little memory: the clip is still joined cleanly
            note += f" (the light was not steadied: {e})"
            frames = None
    if frames is None:
        r = subprocess.run([ffmpeg, "-y", "-v", "error", "-i", str(src), "-vf", "trim=start_frame=1,setpts=PTS-STARTPTS"] + save,
                           capture_output=True, text=True)
        if r.returncode != 0 or not Path(dst).exists():
            raise ValueError("Finishing the continued clip failed. " + r.stderr[-200:])
        return note
    small = frames[:, ::4, ::4].astype(np.float32)
    mean, std = small.mean(axis=(1, 2)), small.std(axis=(1, 2)) + 1e-3
    ref_m, ref_s = mean[0], std[0]                # the frame it started from: the last frame of the shot before
    sm, ss = np.empty_like(mean), np.empty_like(std)
    for i in range(1, len(frames)):               # nine frames around each one, fewer near the two ends; never the
        k = min(4, i - 1, len(frames) - 1 - i)    # starting frame itself: the model shifts the light right after it
        sm[i], ss[i] = mean[i - k:i + k + 1].mean(axis=0), std[i - k:i + k + 1].mean(axis=0)
    sm[0], ss[0] = mean[0], std[0]
    gain = np.clip(ref_s / ss, 0.6, 1.8)
    enc = subprocess.Popen([ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps),
                            "-i", "-"] + save, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for i in range(1, len(frames)):
            f = (frames[i].astype(np.float32) - sm[i]) * gain[i] + ref_m
            enc.stdin.write(np.clip(f + 0.5, 0, 255).astype(np.uint8).tobytes())
        enc.stdin.close()
    except BrokenPipeError:
        pass
    err = enc.stderr.read().decode(errors="replace")
    if enc.wait() != 0 or not Path(dst).exists():
        raise ValueError("Finishing the continued clip failed. " + err[-200:])
    return note + ", light kept as in the frame it starts from (it had drifted by %+.0f of 255, contrast to %.0f%%)" % (
        float((mean[-6:].mean(axis=0) - ref_m).mean()), 100 * float((std[-6:].mean(axis=0) / ref_s).mean()))
