"""Builds any single output frame. Preview and final render both use this, so they match."""
import os
import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFilter
from media import (CutlyError, FrameReader, probe, rgb, even, over, load_image, emoji_image,
                   IMAGE_EXT)
from timeline import Timeline
import draw, track, captions

ANCHORS = {"top-left": (0, 0), "top": (.5, 0), "top-right": (1, 0), "left": (0, .5), "center": (.5, .5),
           "right": (1, .5), "bottom-left": (0, 1), "bottom": (.5, 1), "bottom-right": (1, 1)}
ASPECTS = {"9:16": 9 / 16, "1:1": 1.0, "16:9": 16 / 9, "4:5": 4 / 5, "4:3": 4 / 3, "3:4": 3 / 4}


def aspect_value(a):
    if a in ASPECTS:
        return ASPECTS[a]
    try:
        w, h = str(a).split(":")
        return float(w) / float(h)
    except Exception:
        raise CutlyError(f"Unknown shape '{a}'. Use {', '.join(ASPECTS)} or W:H.")


def safe_rect(W, H):
    """Area not covered by app buttons (wide margins on vertical video)."""
    if H > W * 1.3:
        return (0.05 * W, 0.12 * H, 0.84 * W, 0.78 * H)
    return (0.03 * W, 0.03 * H, 0.97 * W, 0.97 * H)


def base_rect(src_w, src_h, canvas_aspect, fill=True, focus=(0.5, 0.5)):
    """Part of the source (in 0..1 units) that maps onto the whole canvas."""
    a = src_w / src_h
    wider = canvas_aspect > a
    if fill:
        rw, rh = (1.0, a / canvas_aspect) if wider else (canvas_aspect / a, 1.0)
        rx = min(max(focus[0] - rw / 2, 0), 1 - rw)
        ry = min(max(focus[1] - rh / 2, 0), 1 - rh)
    else:
        rw, rh = (canvas_aspect / a, 1.0) if wider else (1.0, a / canvas_aspect)
        rx, ry = (1 - rw) / 2, (1 - rh) / 2
    return (rx, ry, rw, rh)


class Composer:
    def __init__(self, project, still=False, cache_dir=None, photo_seconds=5.0):
        self.p = project
        self.ops = project["ops"]
        self.sources = project["sources"]
        self.still = still
        self.cache_dir = cache_dir or os.path.join(project["dir"], "cache")
        self.main = probe(self.sources["main"]["path"])
        self.fps = project["fps"]
        self.tl = Timeline(self.sources, self.ops, self.fps, photo_seconds)
        self.crop = next((o for o in reversed(self.ops) if o["type"] == "crop"), None)
        self._size()
        self.safe = safe_rect(self.W, self.H)
        self.readers, self.tracks, self.assets, self.warnings = {}, {}, {}, []
        self.intervals = {o["id"]: self.tl.intervals(o) for o in self.ops
                          if o["type"] in ("draw", "blur", "zoom", "filter", "picture", "volume")}
        self.caption_op = next((o for o in reversed(self.ops) if o["type"] == "captions"), None)
        self.chunks = self._caption_chunks() if self.caption_op else []

    # ---------- geometry ----------
    def _size(self):
        w, h = self.main["w"], self.main["h"]
        fill = True
        if self.crop:
            A = aspect_value(self.crop["aspect"])
            fill = self.crop.get("fit", "fill") == "fill"
            rx, ry, rw, rh = base_rect(w, h, A, fill)
            cw, ch = rw * w, rh * h
        else:
            cw, ch = w, h
        k = 1.0
        if not self.p.get("full") and max(cw, ch) > 1920 and self.main["kind"] != "image":
            k = 1920 / max(cw, ch)
        if self.crop and min(w, h) >= 1080 and abs(cw / ch - 9 / 16) < 0.01:
            k = 1920 / ch
        elif self.crop and min(cw, ch) < 720:
            k = 720 / min(cw, ch)  # small crops are scaled up so text and drawings stay sharp
        if self.main["kind"] == "image" and not self.p.get("full") and max(cw, ch) > 4096:
            k = 4096 / max(cw, ch)
        self.W, self.H = even(cw * k), even(ch * k)
        self.fill = fill
        zmax = max([o.get("factor", 1.0) for o in self.ops if o["type"] == "zoom"] + [1.0])
        self.decode = {}
        for key, s in self.sources.items():
            info = probe(s["path"])
            r = base_rect(info["w"], info["h"], self.W / self.H, self.fill if key == "main" else False)
            k = min(1.0, self.W * zmax / (r[2] * info["w"]))
            self.decode[key] = (even(info["w"] * k), even(info["h"] * k))

    def _track(self, op, box):
        """Tracking data for an op that follows something."""
        if op["id"] not in self.tracks:
            src, t0 = op["at"]["src"], op["at"]["t"]
            info = probe(self.sources[src]["path"])
            if op.get("spans") is None:
                a, b = 0.0, info["duration"]
            else:
                times = [sp for sp in op["spans"] if sp["src"] == src]
                a = min([sp["a"] for sp in times] + [t0])
                b = max([sp["b"] for sp in times] + [t0])
            tr = track.track(self.sources[src]["path"], box, t0, a, b, self.cache_dir)
            for x, y in track.lost_ranges(tr):
                what = {"draw": "The drawing is hidden then", "blur": "The blur is widened to cover the gap, "
                        "but the face or area MAY STILL SHOW"}.get(op["type"], "Holding the last position")
                self.warnings.append(f"{op['id']}: lost the object from {x:.2f}s to {y:.2f}s (source time). "
                                     f"{what} - look at these frames.")
            self.tracks[op["id"]] = tr
        return self.tracks[op["id"]]

    def motion(self, op, src, t):
        """(dx, dy, scale) of a followed object at source time t compared with the start."""
        if not op.get("follow") or op["at"]["src"] != src:
            return 0.0, 0.0, 1.0
        box = op["track_box"]
        now = track.box_at(self._track(op, box), t)
        dx = now[0] + now[2] / 2 - (box[0] + box[2] / 2)
        dy = now[1] + now[3] / 2 - (box[1] + box[3] / 2)
        k = ((now[2] * now[3]) / max(box[2] * box[3], 1e-9)) ** 0.5
        return dx, dy, min(max(k, 0.7), 1.4)

    def view(self, src, f, t):
        """Source rectangle shown at output frame f (crop plus zoom)."""
        info = probe(self.sources[src]["path"])
        focus = (0.5, 0.5)
        if self.crop and src == "main":
            focus = self.crop.get("focus", focus)
            if self.crop.get("follow"):
                tr = self._track(self.crop, self.crop["track_box"])
                pts = [track.box_at(tr, t + d / 4) for d in range(-3, 4)]  # slow, smooth camera
                focus = (float(np.mean([b[0] + b[2] / 2 for b in pts])),
                         float(np.mean([b[1] + b[3] / 2 for b in pts])))
        rx, ry, rw, rh = base_rect(info["w"], info["h"], self.W / self.H,
                                   self.fill if src == "main" else False, focus)
        for op in self.ops:
            if op["type"] != "zoom" or op["at"]["src"] != src:
                continue
            for a, b in self.intervals[op["id"]]:
                if not (a <= f < b):
                    continue
                ramp = max(op.get("ramp", 0.4), 0.001) * self.fps
                k = 1.0 if self.still else draw.ease(min((f - a + 1) / ramp, (b - f) / ramp, 1.0))
                z = 1 + (op["factor"] - 1) * k
                dx, dy, _ = self.motion(op, src, t)
                tx, ty = op["center"][0] + dx, op["center"][1] + dy
                nw, nh = rw / z, rh / z
                cx = rx + rw / 2 + (tx - (rx + rw / 2)) * k
                cy = ry + rh / 2 + (ty - (ry + rh / 2)) * k
                cx = min(max(cx, rx + nw / 2), rx + rw - nw / 2)
                cy = min(max(cy, ry + nh / 2), ry + rh - nh / 2)
                rx, ry, rw, rh = cx - nw / 2, cy - nh / 2, nw, nh
        return (rx, ry, rw, rh)

    def to_px(self, rect, x, y):
        return [(x - rect[0]) / rect[2] * self.W, (y - rect[1]) / rect[3] * self.H]

    # ---------- layers ----------
    def _source_frame(self, i, seg, local):
        key = (i, seg.src)
        size = self.decode[seg.src]
        path = self.sources[seg.src]["path"]
        if key not in self.readers:
            for k in [k for k in self.readers if k[0] >= 0 and abs(k[0] - i) > 1]:
                self.readers.pop(k).close()
            self.readers[key] = FrameReader(path, seg.a, seg.speed, self.fps, size)
        r = self.readers[key]
        return r.frame(0 if seg.hold else local)

    def _blur(self, img, src, f, t):
        H, W = img.shape[:2]
        for op in self.ops:
            if op["type"] != "blur" or op["at"]["src"] != src:
                continue
            if not (self.still or any(a <= f < b for a, b in self.intervals[op["id"]])):
                continue
            dx, dy, k = self.motion(op, src, t)
            x, y, w, h = op["box"]
            cx, cy = x + w / 2 + dx, y + h / 2 + dy
            w, h = w * k * 1.2, h * k * 1.2  # padding so edges don't peek out
            shape = op.get("shape", "ellipse")
            if op.get("follow") and op["at"]["src"] == src:
                wide = track.cover_box(self._track(op, op["track_box"]), t)
                if wide:  # unsure where it is: cover the whole way between
                    cx, cy = wide[0] + wide[2] / 2, wide[1] + wide[3] / 2
                    w, h, shape = wide[2] * 1.2, wide[3] * 1.2, "rect"
            x0, y0 = max(0, int((cx - w / 2) * W)), max(0, int((cy - h / 2) * H))
            x1, y1 = min(W, int((cx + w / 2) * W) + 1), min(H, int((cy + h / 2) * H) + 1)
            if x1 - x0 < 2 or y1 - y0 < 2:
                continue
            roi = img[y0:y1, x0:x1]
            rh, rw = roi.shape[:2]
            s = op.get("strength", 1.0)
            if op.get("style", "pixel") == "pixel":
                cells = max(3, int(6 / s))
                sm = cv2.resize(roi, (max(2, int(cells * rw / max(rw, rh))), max(2, int(cells * rh / max(rw, rh)))),
                                interpolation=cv2.INTER_AREA)
                out = cv2.resize(sm, (rw, rh), interpolation=cv2.INTER_NEAREST)
            else:
                out = cv2.GaussianBlur(roi, (0, 0), max(3.0, max(rw, rh) * 0.14 * s))
            if shape == "ellipse":
                m = np.zeros((rh, rw), np.uint8)
                # the padded ellipse, placed around the true centre even when clipped at an edge
                cv2.ellipse(m, (int(cx * W) - x0, int(cy * H) - y0), (int(w * W / 2 * 1.05), int(h * H / 2 * 1.05)),
                            0, 0, 360, 255, -1)
                m = m.astype(np.float32)[..., None] / 255.0
                out = (roi * (1 - m) + out * m).astype(np.uint8)
            img[y0:y1, x0:x1] = out
        return img

    def _layer(self, i, seg, local, f):
        t = self.tl.src_time(seg, local)
        img = self._blur(self._source_frame(i, seg, local), seg.src, f, t)
        rect = self.view(seg.src, f, t)
        h, w = img.shape[:2]
        sx, sy, sw, sh = rect[0] * w, rect[1] * h, rect[2] * w, rect[3] * h
        if abs(sx) < .01 and abs(sy) < .01 and abs(sw - self.W) < .5 and abs(sh - self.H) < .5 and w == self.W and h == self.H:
            return img, rect, seg.src, t
        kx, ky = sw / self.W, sh / self.H
        M = np.float32([[kx, 0, sx + 0.5 * kx - 0.5], [0, ky, sy + 0.5 * ky - 0.5]])
        flags = cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP
        if sx < -1 or sy < -1 or sx + sw > w + 1 or sy + sh > h + 1:  # bars: fill with a blurred copy
            small = cv2.resize(img, (64, max(2, int(64 * h / w))), interpolation=cv2.INTER_AREA)
            cover = max(self.W / small.shape[1], self.H / small.shape[0])
            bg = cv2.resize(cv2.GaussianBlur(small, (0, 0), 2), None, fx=cover, fy=cover)
            oy, ox = (bg.shape[0] - self.H) // 2, (bg.shape[1] - self.W) // 2
            bg = (bg[oy:oy + self.H, ox:ox + self.W] * 0.55).astype(np.uint8)
            out = cv2.warpAffine(img, M, (self.W, self.H), dst=bg, flags=flags, borderMode=cv2.BORDER_TRANSPARENT)
        else:
            out = cv2.warpAffine(img, M, (self.W, self.H), flags=flags, borderMode=cv2.BORDER_REPLICATE)
        return out, rect, seg.src, t

    # ---------- effects ----------
    def _filter(self, c, name, s):
        x = c.astype(np.float32)
        gray = (x @ np.float32([0.299, 0.587, 0.114]))[..., None]
        if name == "bw":
            y = np.repeat(gray, 3, 2)
        elif name == "warm":
            y = x * np.float32([1.10, 1.02, 0.86])
        elif name == "cool":
            y = x * np.float32([0.88, 1.0, 1.13])
        elif name == "bright":
            y = x * 1.08 + 14
        elif name == "contrast":
            y = (x - 128) * 1.25 + 128
        elif name == "vivid":
            y = gray + (x - gray) * 1.4
        elif name == "vintage":
            y = (gray + (x - gray) * 0.6) * np.float32([1.06, 0.98, 0.84]) * 0.9 + 22
        elif name == "soft":
            y = x * 0.65 + cv2.GaussianBlur(x, (0, 0), 4) * 0.35 + 6
        elif name == "sharpen":
            y = x * 1.8 - cv2.GaussianBlur(x, (0, 0), 1.5) * 0.8
        elif name == "vignette":
            H, W = c.shape[:2]
            if "vig" not in self.assets:
                yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
                d = ((xx / W - .5) ** 2 + (yy / H - .5) ** 2) * 2
                self.assets["vig"] = (1 - 0.75 * np.clip(d - 0.15, 0, 1))[..., None]
            y = x * self.assets["vig"]
        else:
            raise CutlyError(f"Unknown filter '{name}'.")
        return np.clip(x + (y - x) * s, 0, 255).astype(np.uint8)

    def _draw(self, c, op, rect, src, t, progress):
        screen = op.get("screen")
        if not screen and op["at"]["src"] != src:
            return
        if op.get("follow") and not screen and track.is_lost(self._track(op, op["track_box"]), t):
            return  # better no drawing than a circle around nothing
        dx, dy, k = (0.0, 0.0, 1.0) if screen else self.motion(op, src, t)
        short = min(self.W, self.H)
        zoom = 1.0
        if not screen:
            bx, by, tb = 0.0, 0.0, op.get("track_box")
            if tb:
                bx, by = tb[0] + tb[2] / 2, tb[1] + tb[3] / 2

        def pt(p):
            if screen:
                return [p[0] * self.W, p[1] * self.H]
            x, y = p
            if op.get("follow"):
                x, y = bx + (x - bx) * k + dx, by + (y - by) * k + dy
            return self.to_px(rect, x, y)

        g, shape = {}, op["shape"]
        if "box" in op:
            x, y, w, h = op["box"]
            a, b = pt([x, y]), pt([x + w, y + h])
            g["box"] = [a[0], a[1], b[0] - a[0], b[1] - a[1]]
        for key in ("from", "to", "pos"):
            if key in op:
                g[key] = pt(op[key])
        width = max(2.0, short * 0.011 * op.get("width", 1.0))
        if shape == "highlight":
            width = max(8.0, short * 0.045 * op.get("width", 1.0))
        if shape == "label":
            g["text"] = op["text"]
            g["size"] = max(12, int(short * 0.055 * op.get("size", 1.0)))
        if shape == "path":
            g["strokes"] = [{"points": [pt(p) for p in s["points"]], "color": s["color"],
                             "width": max(1.5, s["width"] * self.W)} for s in op["strokes"]]
        draw.render_drawing(c, shape, g, rgb(op.get("color", "red")), width, progress, op["id"],
                            safe=self.safe if shape == "label" else None)

    def _picture_patch(self, op):
        key = op["id"]
        if key in self.assets:
            return self.assets[key]
        w = max(4, int(op.get("size", 0.2) * self.W))
        if op.get("emoji"):
            im = emoji_image(op["emoji"], max(8, w))
            if im.width != w:
                im = im.resize((w, max(1, int(im.height * w / im.width))), Image.LANCZOS)
        else:
            im = load_image(op["file"], mode="RGBA")
            im = im.resize((w, max(1, int(round(im.height * w / im.width)))), Image.LANCZOS)
        im = self._decorate(im, op)
        self.assets[key] = np.array(im)
        return self.assets[key]

    def _decorate(self, im, op):
        shape = op.get("shape")
        if shape in ("round", "circle"):
            if shape == "circle":
                s = min(im.size)
                im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width + s) // 2, (im.height + s) // 2))
            m = Image.new("L", (im.width * 3, im.height * 3), 0)
            d = ImageDraw.Draw(m)
            full = [0, 0, m.width - 1, m.height - 1]
            d.ellipse(full, fill=255) if shape == "circle" else d.rounded_rectangle(full, min(m.size) // 8, fill=255)
            a = np.minimum(np.array(im.getchannel("A")), np.array(m.resize(im.size, Image.LANCZOS)))
            im.putalpha(Image.fromarray(a))
        if op.get("outline"):
            b = max(2, im.width // 28)
            big = Image.new("RGBA", (im.width + 4 * b, im.height + 4 * b), (0, 0, 0, 0))
            big.alpha_composite(im, (2 * b, 2 * b))
            ring = big.getchannel("A").filter(ImageFilter.MaxFilter(2 * b + 1))
            white = Image.new("RGBA", big.size, (255, 255, 255, 0))
            white.putalpha(ring)
            white.alpha_composite(big)
            im = white
        if op.get("rotate"):
            im = im.rotate(-op["rotate"], Image.BICUBIC, expand=True)
        return im

    def _picture(self, c, op, f, a, b):
        is_video = op.get("file") and os.path.splitext(op["file"])[1].lower() not in IMAGE_EXT
        if is_video:  # picture-in-picture
            info = probe(op["file"])
            w = even(op.get("size", 0.3) * self.W)
            size = (w, even(info["h"] * w / info["w"]))
            key = (-99, op["id"])
            if key not in self.readers:
                self.readers[key] = FrameReader(op["file"], op.get("video_start", 0.0), 1.0, self.fps, size)
            frame = self.readers[key].frame(max(0, f - a))
            im = Image.fromarray(frame).convert("RGBA")
            op2 = dict(op, shape=op.get("shape", "round"), outline=op.get("outline", True))
            patch = np.array(self._decorate(im, op2))
        else:
            patch = self._picture_patch(op)
        anim = "none" if self.still else op.get("anim", "pop")
        since, left = (f - a) / self.fps, (b - f) / self.fps
        scale, alpha = 1.0, op.get("opacity", 1.0)
        if anim == "pop":
            scale = draw.pop(min(1.0, (since + 1 / self.fps) / 0.35))
            alpha *= min(1.0, left / 0.15)
        elif anim == "fade":
            alpha *= min(1.0, (since + 1 / self.fps) / 0.4, left / 0.4)
        ph, pw = patch.shape[:2]
        cx, cy = self.picture_center(op.get("pos", "top-right"), pw, ph)
        if abs(scale - 1) > 0.004:
            if scale < 0.04:
                return
            patch = cv2.resize(patch, (max(1, int(pw * scale)), max(1, int(ph * scale))), interpolation=cv2.INTER_LINEAR)
        over(c, patch, cx - patch.shape[1] / 2, cy - patch.shape[0] / 2, alpha)

    def picture_center(self, pos, pw, ph):
        if not isinstance(pos, str):
            return pos[0] * self.W, pos[1] * self.H
        ax, ay = ANCHORS[pos]
        x0, y0, x1, y1 = self.safe
        return x0 + pw / 2 + ax * max(0, x1 - x0 - pw), y0 + ph / 2 + ay * max(0, y1 - y0 - ph)

    def _caption_chunks(self):
        words = []
        for w in self.caption_op["words"]:
            spans = [{"src": w["src"], "a": w["a"], "b": max(w["b"], w["a"] + 0.02)}]
            iv = self.tl.span_intervals(spans)
            if iv:  # words that were cut out simply disappear
                words.append(dict(w, a=iv[0][0] / self.fps, b=iv[0][1] / self.fps))
        return captions.chunk(words, self.caption_op.get("style", "bold"))

    # ---------- the frame ----------
    def frame(self, f):
        f = max(0, min(self.tl.total - 1, f))
        layers = self.tl.at(f)
        i, seg, local = layers[-1]
        c, rect, src, t = self._layer(i, seg, local, f)
        if seg.trans:
            style, n = seg.trans
            if style == "black":
                half = max(1, n // 2)
                if local < half:
                    c = (c * ((local + 1) / (half + 1))).astype(np.uint8)
            elif len(layers) > 1:
                pi, ps, pl = layers[-2]
                prev = self._layer(pi, ps, pl, f)[0]
                k = (local + 1) / (n + 1)
                if style == "fade":
                    c = cv2.addWeighted(c, k, prev, 1 - k, 0)
                else:
                    x = int(self.W * draw.ease(k))
                    out = prev.copy()
                    if style == "slide" and x > 0:
                        out[:, :self.W - x] = prev[:, x:]
                        out[:, self.W - x:] = c[:, :x]
                    elif x > 0:  # wipe
                        out[:, :x] = c[:, :x]
                    c = out
        if i + 1 < len(self.tl.segs):
            nxt = self.tl.segs[i + 1]
            if nxt.trans and nxt.trans[0] == "black":
                half = max(1, nxt.trans[1] // 2)
                left = seg.frames - local
                if left <= half:
                    c = (c * (left / (half + 1))).astype(np.uint8)

        def active(op):
            for a, b in self.intervals[op["id"]]:
                if a <= f < b:
                    return a, b
            return (0, self.tl.total) if self.still else None

        for op in self.ops:
            if op["type"] == "filter" and active(op):
                c = self._filter(c, op["name"], op.get("strength", 1.0))
        c = np.ascontiguousarray(c)
        for kind in ("draw", "picture"):
            for op in sorted(self.ops, key=lambda o: o.get("shape") != "spotlight"):  # spotlights first
                if op["type"] != kind:
                    continue
                iv = active(op)
                if not iv:
                    continue
                if kind == "picture":
                    self._picture(c, op, f, *iv)
                else:
                    first = min(a for a, _ in self.intervals[op["id"]]) if self.intervals[op["id"]] else 0
                    dt = op.get("draw_time", 0.6)
                    p = 1.0 if self.still or dt <= 0 else min(1.0, (f - first + 1) / (dt * self.fps))
                    self._draw(c, op, rect, src, t, p)
        if self.caption_op:  # captions last: nothing may cover them
            captions.draw_captions(c, self.chunks, (f + 0.5) / self.fps, self.caption_op, self.safe)
        fade = next((o for o in reversed(self.ops) if o["type"] == "fade"), None)
        if fade and not self.still:
            k = 1.0
            if fade.get("in"):
                k = min(k, f / (fade["in"] * self.fps))
            if fade.get("out"):
                k = min(k, (self.tl.total - 1 - f) / (fade["out"] * self.fps))
            if k < 1:
                c = (c * max(0.0, k)).astype(np.uint8)
        return c

    def close(self):
        for r in self.readers.values():
            r.close()
        self.readers = {}
