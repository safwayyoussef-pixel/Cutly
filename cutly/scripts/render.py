"""Render in small cached pieces, then join. Re-running continues where it stopped."""
import hashlib, json, os, shutil, subprocess, time
import numpy as np
from PIL import Image
from media import CutlyError, run, probe
import audio

VERSION = 2
CHUNK_SECONDS = 4


class NotFinished(Exception):
    def __init__(self, done, total):
        self.done, self.total = done, total


def signature(comp, a, b):
    """Everything that can change frames a..b. Unchanged pieces are reused."""
    fps = comp.fps
    segs = [[s.src, s.a, s.b, s.speed, s.hold, s.f0, s.frames, s.trans]
            for s in comp.tl.segs if s.f0 < b + fps * 2 and s.f0 + s.frames > a]
    ops = []
    for op in comp.ops:
        if op["id"] in comp.intervals:  # drawings, pictures, blurs, zooms, filters
            iv = comp.intervals[op["id"]]
            if any(x < b and y > a for x, y in iv):
                ops.append([op, iv])
        elif op["type"] == "crop":
            ops.append(op)
    fade = next((o for o in reversed(comp.ops) if o["type"] == "fade"), None)
    if fade and (a < fade.get("in", 0) * fps or b > comp.tl.total - fade.get("out", 0) * fps):
        ops.append([fade, comp.tl.total])
    caps = []
    if comp.caption_op:
        caps = [{k: v for k, v in comp.caption_op.items() if k != "words"},
                [c for c in comp.chunks if c["a"] < b / fps and c["b"] > a / fps]]
    files = []
    for s in comp.sources.values():
        files.append([s["path"], s["size"], s["mtime"]])
    for op in comp.ops:
        if op["type"] == "picture" and op.get("file"):
            files.append([op["file"], os.path.getmtime(op["file"])])
    blob = json.dumps([VERSION, comp.W, comp.H, fps, a, b, segs, ops, caps, files,
                       sorted(comp.decode.items())], sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()[:20]


def _encode_chunk(comp, a, b, path):
    tmp = path + ".part.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error", "-nostdin", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{comp.W}x{comp.H}", "-r", f"{comp.fps}", "-i", "-", "-an",
           "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-g", str(int(comp.fps * 2)),
           "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-video_track_timescale", "90000", tmp]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for f in range(a, b):
            p.stdin.write(np.ascontiguousarray(comp.frame(f)).tobytes())
        p.stdin.close()
        err = p.stderr.read()
        if p.wait():
            raise CutlyError("Encoding failed: " + err.decode(errors="replace")[-800:])
    finally:
        if p.poll() is None:
            p.kill()
    os.replace(tmp, path)


def check_output_path(comp, out):
    real = os.path.realpath(out)
    inputs = [s["path"] for s in comp.sources.values()] + [o["file"] for o in comp.ops if o.get("file")]
    if any(os.path.exists(real) and os.path.samefile(real, i) for i in inputs):
        raise CutlyError("Cutly never writes over an original file. Pick another output name.")


def render_video(comp, out, budget=150.0):
    check_output_path(comp, out)
    start = time.time()
    cdir = os.path.join(comp.cache_dir, "chunks")
    os.makedirs(cdir, exist_ok=True)
    step = max(1, int(round(CHUNK_SECONDS * comp.fps)))
    plan = [(a, min(a + step, comp.tl.total)) for a in range(0, comp.tl.total, step)]
    paths = [os.path.join(cdir, signature(comp, a, b) + ".mp4") for a, b in plan]
    slowest, made = 0.0, 0
    for n, ((a, b), path) in enumerate(zip(plan, paths)):
        if os.path.exists(path):
            continue
        if made and time.time() - start + slowest * 1.2 > budget:
            comp.close()
            raise NotFinished(sum(os.path.exists(x) for x in paths), len(plan))
        t = time.time()
        _encode_chunk(comp, a, b, path)
        slowest, made = max(slowest, time.time() - t), made + 1
    comp.close()

    work = os.path.join(comp.cache_dir, "final")
    os.makedirs(work, exist_ok=True)
    listing = os.path.join(work, "list.txt")
    with open(listing, "w") as f:
        f.writelines(f"file '{os.path.abspath(p)}'\n" for p in paths)
    tmp = os.path.join(work, "final.mp4")
    cmd = ["ffmpeg", "-y", "-v", "error", "-nostdin", "-f", "concat", "-safe", "0", "-i", listing]
    if audio.needs_audio(comp):
        wav = os.path.join(work, "audio.wav")
        audio.build(comp, wav)
        cmd += ["-i", wav, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-c:v", "copy", "-t", f"{comp.tl.duration:.5f}", "-movflags", "+faststart", tmp]
    run(cmd)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    shutil.copy(tmp, out)
    return made, len(plan)


def render_still(comp, out):
    check_output_path(comp, out)
    im = Image.fromarray(comp.frame(comp.tl.total - 1))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    im.save(out, quality=95)
    comp.close()


def make_gif(mp4, out, width=480, fps=12):
    dur = probe(mp4)["duration"]
    if dur > 20:
        print(f"Note: a {dur:.0f}s GIF will be large. Trimming first is better.")
    vf = (f"fps={fps},scale='min({width},iw)':-2:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];"
          "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle")
    run(["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", mp4, "-vf", vf, "-loop", "0", out])


def verify(comp, out):
    """Automatic checks on the finished file. Returns (problems, notes)."""
    bad, notes = [], []
    info = probe(out)
    if info["kind"] == "image":
        if (info["w"], info["h"]) != (comp.W, comp.H):
            bad.append(f"size is {info['w']}x{info['h']}, expected {comp.W}x{comp.H}")
        return bad, [f"image {info['w']}x{info['h']}"]
    if (info["w"], info["h"]) != (comp.W, comp.H):
        bad.append(f"size is {info['w']}x{info['h']}, expected {comp.W}x{comp.H}")
    full = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", out]).stdout
    dur = float(full)
    if abs(dur - comp.tl.duration) > max(0.15, 2 / comp.fps):
        bad.append(f"length is {dur:.2f}s, expected {comp.tl.duration:.2f}s")
    notes.append(f"{info['w']}x{info['h']}, {dur:.2f}s (expected {comp.tl.duration:.2f}s)")
    want = audio.needs_audio(comp)
    if want and not info["audio"]:
        bad.append("sound is missing")
    elif want:
        p = subprocess.run(["ffmpeg", "-nostdin", "-i", out, "-vn", "-af", "volumedetect", "-f", "null", "-"],
                           capture_output=True, text=True, errors="replace")
        line = next((l for l in p.stderr.splitlines() if "max_volume" in l), "")
        peak = float(line.split(":")[1].split()[0]) if line else -99.0
        notes.append(f"sound peak {peak} dB")
        if peak < -60:
            bad.append("sound is silent")
    else:
        notes.append("no sound (none in the source)")
    return bad, notes
