#!/usr/bin/env python3
"""Look: size, length and timestamped frame sheets with a 0-1 position grid.

  python3 look.py video.mp4 [--count 12] [--from 0:02 --to 0:06] [--times 1,2.5] [--out sheet.png]
"""
import argparse, math, sys
from PIL import Image, ImageDraw
from media import CutlyError, probe, grab, seconds, clock, font, even


def pick_times(duration, count=12, a=None, b=None):
    a = 0.0 if a is None else a
    b = duration if b is None else min(b, duration)
    step = (b - a) / count
    return [a + step * (i + 0.5) for i in range(count)]


def grid_overlay(im, fine=True):
    W, H = im.size
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    f = font("bold", max(10, min(W, H) // 30))
    for i in range(1, 10):
        x, y, major = W * i / 10, H * i / 10, i % 2 == 0
        if not (major or fine):
            continue
        alpha = 110 if major else 45
        d.line([(x, 0), (x, H)], fill=(255, 255, 255, alpha), width=1)
        d.line([(0, y), (W, y)], fill=(255, 255, 255, alpha), width=1)
        if major:
            for pos, label in (((x + 2, 1), f".{i}"), ((2, y + 1), f".{i}")):
                d.text(pos, label, font=f, fill=(255, 255, 0, 255), stroke_width=2, stroke_fill=(0, 0, 0, 255))
    return Image.alpha_composite(im.convert("RGBA"), layer).convert("RGB")


def sheet(frames, out):
    """frames: [(label, RGB array)] -> one labelled grid image."""
    if not frames:
        raise CutlyError("No frames to show.")
    h0, w0 = frames[0][1].shape[:2]
    vertical = h0 > w0
    cols = min(len(frames), 4 if vertical else 3)
    tw = 1 if len(frames) == 1 else 0
    tw = min(w0, 900) if tw else (360 if vertical else 520)
    th = int(round(h0 * tw / w0))
    head = 26
    rows = math.ceil(len(frames) / cols)
    page = Image.new("RGB", (cols * tw + (cols + 1) * 6, rows * (th + head) + (rows + 1) * 6), (32, 32, 36))
    d = ImageDraw.Draw(page)
    f = font("bold", 17)
    for i, (label, arr) in enumerate(frames):
        x = 6 + (i % cols) * (tw + 6)
        y = 6 + (i // cols) * (th + head + 6)
        d.text((x + 4, y + 1), label, font=f, fill=(255, 255, 255))
        page.paste(grid_overlay(Image.fromarray(arr).resize((tw, th), Image.LANCZOS)), (x, y + head))
    page.save(out)
    return out


def describe(path):
    i = probe(path)
    if i["kind"] == "image":
        return f"photo {i['w']}x{i['h']}"
    shape = "vertical" if i["h"] > i["w"] else "square" if i["h"] == i["w"] else "wide"
    return (f"{i['kind']} {i['w']}x{i['h']} ({shape}), {i['duration']:.2f}s, {i['fps']:.2f} fps, "
            f"{'has sound' if i['audio'] else 'no sound'}{', HDR (will be toned down)' if i['hdr'] else ''}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--count", type=int, default=12)
    ap.add_argument("--from", dest="a")
    ap.add_argument("--to", dest="b")
    ap.add_argument("--times")
    ap.add_argument("--out", default="sheet.png")
    args = ap.parse_args()
    i = probe(args.file)
    print(describe(args.file))
    if not i["video"]:
        return
    k = min(1.0, 1080 / max(i["w"], i["h"]))
    size = (even(i["w"] * k), even(i["h"] * k))
    if i["kind"] == "image":
        frames = [("photo", grab(args.file, 0, size))]
    else:
        times = ([seconds(x) for x in args.times.split(",")] if args.times else
                 pick_times(i["duration"], args.count, seconds(args.a), seconds(args.b)))
        frames = [(clock(t), grab(args.file, t, size)) for t in times]
    print("Sheet:", sheet(frames, args.out))


if __name__ == "__main__":
    try:
        main()
    except CutlyError as e:
        sys.exit(f"ERROR: {e}")
