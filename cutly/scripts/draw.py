"""Cutly Draw: hand-drawn marker shapes that draw themselves on screen.

All geometry here is in output pixels. `progress` (0..1) is how much has been drawn.
"""
import math, zlib
from functools import lru_cache
import numpy as np
import cv2
from PIL import Image, ImageDraw
from media import font, rgb, over, emoji_image, is_emoji


def ease(t):
    t = max(0.0, min(1.0, t))
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def pop(t):
    """Overshooting scale for pop-in."""
    t = max(0.0, min(1.0, t))
    c = 1.9
    return 1 + (c + 1) * (t - 1) ** 3 + c * (t - 1) ** 2


def _resample(pts, step=3.0):
    pts = np.asarray(pts, float)
    if len(pts) < 2:
        return np.repeat(pts, 2, axis=0)
    d = np.r_[0, np.cumsum(np.hypot(*np.diff(pts, axis=0).T))]
    if d[-1] < 1e-6:
        return pts[:2]
    s = np.linspace(0, d[-1], max(2, int(d[-1] / step) + 1))
    return np.c_[np.interp(s, d, pts[:, 0]), np.interp(s, d, pts[:, 1])]


def _wobble(pts, amp, rng):
    """Smooth sideways noise so lines look hand-made."""
    n = len(pts)
    if n < 3 or amp <= 0:
        return pts
    d = np.r_[0, np.cumsum(np.hypot(*np.diff(pts, axis=0).T))]
    tang = np.gradient(pts, axis=0)
    norm = np.c_[-tang[:, 1], tang[:, 0]]
    norm /= np.maximum(np.linalg.norm(norm, axis=1, keepdims=True), 1e-6)
    p1, p2 = rng.uniform(0, 7, 2)
    wave = np.sin(d / 47.0 + p1) * 0.7 + np.sin(d / 19.0 + p2) * 0.3
    return pts + norm * (wave * amp)[:, None]


def strokes_for(shape, g, width, seed):
    """List of polylines (in drawing order) for a shape."""
    rng = np.random.default_rng(zlib.crc32(str(seed).encode()))
    amp = width * 0.35
    out = []
    if shape in ("arrow", "line", "underline", "highlight"):
        p0, p1 = np.array(g["from"], float), np.array(g["to"], float)
        v = p1 - p0
        L = max(np.linalg.norm(v), 1.0)
        n = np.array([-v[1], v[0]]) / L
        if shape == "arrow":
            c = (p0 + p1) / 2 + n * L * 0.09
            t = np.linspace(0, 1, 40)[:, None]
            shaft = (1 - t) ** 2 * p0 + 2 * (1 - t) * t * c + t ** 2 * p1
            out.append(_wobble(_resample(shaft), amp * 0.6, rng))
            tip = out[0][-1]
            back = tip - c
            back /= max(np.linalg.norm(back), 1e-6)
            ang = math.atan2(-back[1], -back[0])
            size = min(max(width * 5.0, L * 0.2), L * 0.45)
            for side in (0.55, -0.55):
                end = tip + size * np.array([math.cos(ang + side), math.sin(ang + side)])
                out.append(_resample([tip, end]))
        else:
            a = amp * (0.25 if shape == "highlight" else 0.8)
            out.append(_wobble(_resample([p0, p1]), a, rng))
    elif shape == "circle":
        x, y, w, h = g["box"]
        cx, cy = x + w / 2, y + h / 2
        rx, ry = w / 2 + width * 1.2, h / 2 + width * 1.2
        t = np.linspace(0, 1, 160)
        th = np.radians(-115) + t * np.radians(400)
        r = 1 + 0.03 * np.sin(th * 2 + rng.uniform(0, 6)) + 0.075 * (t - 0.5)
        out.append(_resample(np.c_[cx + rx * r * np.cos(th), cy + ry * r * np.sin(th)]))
    elif shape == "box":
        x, y, w, h = g["box"]
        c = np.array([[x, y], [x + w, y], [x + w, y + h], [x, y + h]], float)
        c += rng.uniform(-width * 0.5, width * 0.5, c.shape)
        for i in range(4):
            a, b = c[i], c[(i + 1) % 4]
            u = (b - a) / max(np.linalg.norm(b - a), 1e-6)
            out.append(_wobble(_resample([a - u * width * 0.9, b + u * width * 1.3]), amp * 0.7, rng))
    elif shape == "scribble":
        x, y, w, h = g["box"]
        n = max(4, int(w / max(width * 2.6, 1)))
        pts = [[x + w * i / n + rng.uniform(-width, width) * 0.4,
                y + (h if i % 2 else 0) + rng.uniform(-width, width) * 0.5] for i in range(n + 1)]
        out.append(_resample(pts))
    elif shape == "cross":
        x, y, w, h = g["box"]
        out.append(_wobble(_resample([[x, y], [x + w, y + h]]), amp, rng))
        out.append(_wobble(_resample([[x + w, y], [x, y + h]]), amp, rng))
    elif shape == "path":
        for s in g["strokes"]:
            out.append(_resample(s["points"]))
    return out


def _lengths(strokes):
    return [float(np.hypot(*np.diff(s, axis=0).T).sum()) + 1.0 for s in strokes]


def _raster(canvas, polylines, width, color, alpha=1.0, multiply=False, shadow=True):
    """polylines: list of (points, fraction_of_stroke_to_draw)."""
    drawn = [(s, f) for s, f in polylines if f > 0]
    if not drawn:
        return
    H, W = canvas.shape[:2]
    allp = np.vstack([s for s, _ in drawn])
    pad = int(width * 2 + 8)
    x0, y0 = np.floor(allp.min(0)).astype(int) - pad
    x1, y1 = np.ceil(allp.max(0)).astype(int) + pad
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
    if x1 <= x0 or y1 <= y0:
        return
    mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
    for s, f in drawn:
        k = max(2, int(math.ceil(len(s) * f)))
        p = ((s[:k] - [x0, y0]) * 16).astype(np.int32)
        for i in range(len(p) - 1):
            # gentle pressure change along the stroke
            th = max(1, int(round(width * (1 + 0.12 * math.sin(i / 9.0)))))
            cv2.line(mask, tuple(p[i]), tuple(p[i + 1]), 255, th, cv2.LINE_AA, 4)
    roi = canvas[y0:y1, x0:x1].astype(np.float32)
    m = mask.astype(np.float32) / 255.0
    if shadow:
        off = max(1, int(width * 0.22))
        sh = cv2.GaussianBlur(mask, (0, 0), max(1.0, width * 0.25)).astype(np.float32) / 255.0
        sh = np.roll(np.roll(sh, off, 0), off, 1)
        roi *= (1 - 0.45 * alpha * sh * (1 - m))[..., None]
    col = np.array(color, np.float32)
    src = roi * col / 255.0 if multiply else col
    roi += (src - roi) * (m * alpha)[..., None]
    canvas[y0:y1, x0:x1] = np.clip(roi + 0.5, 0, 255).astype(np.uint8)


@lru_cache(maxsize=64)
def label_patch(text, size, color):
    """Text on a colored marker tag, as RGBA."""
    lines = text.split("\n")
    f = font("marker", size, text)
    asc, desc = f.getmetrics()
    lh = int((asc + desc) * 0.95)

    def runs(line):
        out, cur, emo = [], "", False
        for ch in line:
            e = is_emoji(ch)
            if cur and e != emo:
                out.append((cur, emo))
                cur = ""
            cur, emo = cur + ch, e
        return out + [(cur, emo)] if cur else out

    def width_of(line):
        return sum(emoji_image(t, size).width if e else f.getlength(t) for t, e in runs(line))

    w = int(max(width_of(l) for l in lines))
    px, py = int(size * 0.45), int(size * 0.2)
    W, H = w + 2 * px + 12, lh * len(lines) + 2 * py + 12
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    r = int(size * 0.35)
    d.rounded_rectangle([8, 9, W - 2, H - 1], r, fill=(0, 0, 0, 90))
    d.rounded_rectangle([3, 3, W - 7, H - 7], r, fill=color + (255,))
    lum = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
    ink = (20, 20, 20, 255) if lum > 140 else (255, 255, 255, 255)
    for i, line in enumerate(lines):
        x = 3 + px + (w - width_of(line)) / 2
        y = 3 + py + i * lh
        for t, e in runs(line):
            if e:
                em = emoji_image(t, size)
                im.alpha_composite(em, (int(x), int(y + (asc - size) * 0.6)))
                x += em.width
            else:
                d.text((x, y), t, font=f, fill=ink)
                x += f.getlength(t)
    return np.array(im.rotate(2.0, Image.BICUBIC, expand=True))


@lru_cache(maxsize=4)
def _spot_mask(W, H, box):
    x, y, w, h = box
    m = np.zeros((H, W), np.uint8)
    cv2.ellipse(m, (int(x + w / 2), int(y + h / 2)), (int(w / 2 * 1.15), int(h / 2 * 1.15)), 0, 0, 360, 255, -1)
    return cv2.GaussianBlur(m, (0, 0), max(2.0, min(W, H) * 0.018)).astype(np.float32)[..., None] / 255.0


def render_drawing(canvas, shape, g, color, width, progress, seed, alpha=1.0, safe=None):
    H, W = canvas.shape[:2]
    if shape == "spotlight":
        m = _spot_mask(W, H, tuple(int(round(v / 2) * 2) for v in g["box"]))
        dim = 0.68 * ease(progress) * alpha
        canvas[:] = (canvas * (1 - dim * (1 - m)) + 0.5).astype(np.uint8)
        return
    if shape == "label":
        patch = label_patch(g["text"], g["size"], color)
        ph, pw = patch.shape[:2]
        cx, cy = g["pos"]
        sx0, sy0, sx1, sy1 = safe or (0, 0, W, H)
        cx = min(max(cx, sx0 + pw / 2), sx1 - pw / 2)
        cy = min(max(cy, sy0 + ph / 2), sy1 - ph / 2)
        if g.get("to"):
            tx, ty = g["to"]
            v = np.array([tx - cx, ty - cy], float)
            k = max(abs(v[0]) / (pw / 2 + width), abs(v[1]) / (ph / 2 + width), 1.0)
            start = np.array([cx, cy]) + v / k
            if np.linalg.norm(np.array([tx, ty]) - start) > width * 3:
                render_drawing(canvas, "arrow", {"from": start.tolist(), "to": [tx, ty]}, color, width,
                               ease((progress - 0.3) / 0.7), seed, alpha)
        k = pop(progress / 0.4)
        if k <= 0.05:
            return
        if abs(k - 1) > 0.005:
            patch = cv2.resize(patch, (max(1, int(pw * k)), max(1, int(ph * k))), interpolation=cv2.INTER_AREA)
        over(canvas, patch, cx - patch.shape[1] / 2, cy - patch.shape[0] / 2, alpha)
        return

    strokes = strokes_for(shape, g, width, seed)
    if not strokes:
        return
    lens = _lengths(strokes)
    left = ease(progress) * sum(lens) if shape != "path" else progress * sum(lens)
    parts = []
    for s, L in zip(strokes, lens):
        parts.append((s, max(0.0, min(1.0, left / L))))
        left -= L
    if shape == "highlight":
        _raster(canvas, parts, width, color, 0.55 * alpha, multiply=True, shadow=False)
    elif shape == "path":
        for (s, f), st in zip(parts, g["strokes"]):
            _raster(canvas, [(s, f)], st["width"], rgb(st["color"]), alpha)
    else:
        _raster(canvas, parts, width, color, alpha)
