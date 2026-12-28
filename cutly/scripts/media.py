"""Shared helpers: probing, frame reading, fonts, times, colors."""
import json, os, subprocess, re
from functools import lru_cache
import numpy as np
from PIL import Image, ImageFont, ImageOps

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
COLORS = {"red": "#ff3b30", "yellow": "#ffd60a", "green": "#32d74b", "blue": "#0a84ff",
          "white": "#ffffff", "black": "#111111", "orange": "#ff9f0a", "pink": "#ff375f",
          "purple": "#bf5af2", "cyan": "#64d2ff"}


class CutlyError(Exception):
    pass


def rgb(c):
    c = COLORS.get(str(c).lower(), str(c))
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", c):
        raise CutlyError(f"Unknown color '{c}'. Use a name ({', '.join(COLORS)}) or #rrggbb.")
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def seconds(v, end=None):
    """1.5, '1.5', '0:05', '1:02:03.5' or 'end'."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().lower()
    if s == "end" and end is not None:
        return float(end)
    try:
        total = 0.0
        for part in s.split(":"):
            total = total * 60 + float(part)
        return total
    except ValueError:
        raise CutlyError(f"Can't read the time '{v}'. Use seconds or m:ss.")


def clock(t):
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m)}:{s:05.2f}"


def even(v):
    return max(2, int(round(v / 2.0)) * 2)


def run(cmd, **kw):
    p = subprocess.run(cmd, capture_output=True, **kw)
    if p.returncode:
        err = p.stderr.decode(errors="replace") if isinstance(p.stderr, bytes) else p.stderr
        raise CutlyError(f"{cmd[0]} failed:\n{err[-1800:]}")
    return p


@lru_cache(maxsize=64)
def probe(path):
    if not os.path.isfile(path):
        raise CutlyError(f"File not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXT:
        with Image.open(path) as im:
            w, h = ImageOps.exif_transpose(im).size
        return {"kind": "image", "w": w, "h": h, "fps": 30.0, "duration": 0.0,
                "audio": False, "hdr": False, "video": True}
    out = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]).stdout
    d = json.loads(out)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    a = any(s["codec_type"] == "audio" for s in d["streams"])
    dur = float(d.get("format", {}).get("duration") or 0)
    if v is None:
        return {"kind": "audio", "w": 0, "h": 0, "fps": 0, "duration": dur,
                "audio": a, "hdr": False, "video": False}
    w, h = int(v["width"]), int(v["height"])
    sar = v.get("sample_aspect_ratio", "1:1")
    if sar and sar not in ("1:1", "0:1", "N/A"):
        n, m = map(int, sar.split(":"))
        w = even(w * n / m)
    rot = 0
    for sd in v.get("side_data_list", []):
        rot = int(sd.get("rotation", rot))
    rot = int(v.get("tags", {}).get("rotate", rot))
    if abs(rot) % 180 == 90:
        w, h = h, w
    fps = 30.0
    for key in ("avg_frame_rate", "r_frame_rate"):
        n, m = (v.get(key) or "0/0").split("/")
        if float(m) and float(n):
            fps = float(n) / float(m)
            break
    vdur = float(v.get("duration") or 0)
    return {"kind": "video", "w": w, "h": h, "fps": fps, "duration": vdur or dur, "audio": a,
            "hdr": v.get("color_transfer") in ("smpte2084", "arib-std-b67"), "video": True}


def decode_filters(info, size, speed=1.0, fps=None):
    f = []
    if fps:
        f.append(f"setpts=(PTS-STARTPTS)/{speed},fps={fps}")
    if info["hdr"]:
        f.append("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable,"
                 "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
    f.append(f"scale={size[0]}:{size[1]},setsar=1")
    return ",".join(f)


def load_image(path, size=None, mode="RGB"):
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert(mode)
    if size and im.size != tuple(size):
        im = im.resize(size, Image.LANCZOS)
    return im


class FrameReader:
    """Sequential frames from one stretch of a video. frame(i) is the i-th output frame."""

    def __init__(self, path, start, speed, fps, size):
        self.path, self.start, self.speed, self.fps, self.size = path, start, speed, fps, size
        self.proc, self.next, self.last = None, 0, None
        self.info = probe(path)

    def _open(self, i):
        self.close()
        ss = max(0.0, self.start + i * self.speed / self.fps)
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{ss:.4f}", "-i", self.path, "-an",
               "-vf", decode_filters(self.info, self.size, self.speed, self.fps),
               "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.next = i

    def frame(self, i):
        if self.info["kind"] == "image":
            if self.last is None:
                self.last = np.asarray(load_image(self.path, self.size))
            return self.last.copy()
        if self.last is not None and i == self.next - 1:
            return self.last.copy()
        if self.proc is None or i < self.next or i > self.next + 60:
            self._open(i)
        n = self.size[0] * self.size[1] * 3
        while self.next <= i:
            buf = self.proc.stdout.read(n)
            if len(buf) < n:
                break
            self.last = np.frombuffer(buf, np.uint8).reshape(self.size[1], self.size[0], 3)
            self.next += 1
        if self.last is None:
            # Asked past the end of the file: use the final frame.
            self.last = grab(self.path, max(0.0, self.info["duration"] - 0.25), self.size)
        if self.next <= i:
            self.next = i + 1
        return self.last.copy()

    def close(self):
        if self.proc:
            self.proc.kill()
            self.proc.stdout.close()
            self.proc.wait()
            self.proc = None


def grab(path, t, size):
    """One frame at time t as an RGB array."""
    info = probe(path)
    if info["kind"] == "image":
        return np.array(load_image(path, size))
    dur = info["duration"]
    for ss in (min(t, max(0.0, dur - 1.0 / info["fps"])), max(0.0, dur - 0.3), 0.0):
        p = run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{max(0.0, ss):.4f}", "-i", path,
                 "-frames:v", "1", "-vf", decode_filters(info, size), "-pix_fmt", "rgb24",
                 "-f", "rawvideo", "-"])
        if len(p.stdout) >= size[0] * size[1] * 3:
            return np.frombuffer(p.stdout, np.uint8)[:size[0] * size[1] * 3].reshape(size[1], size[0], 3).copy()
    raise CutlyError(f"Couldn't read a frame from {path}")


# ---------- fonts ----------
_FONT_FILES = {
    "impact": ["Anton-Regular.ttf"],
    "heavy": ["Montserrat[wght].ttf", "Poppins-Bold.ttf"],
    "bold": ["Poppins-Bold.ttf"],
    "medium": ["Poppins-Medium.ttf"],
    "marker": ["ComicRelief-Bold.ttf", "Poppins-Bold.ttf"],
}


@lru_cache(maxsize=None)
def _find_font(name):
    for root in ("/usr/share/fonts", os.path.expanduser("~/.fonts"), "/Library/Fonts", "C:/Windows/Fonts"):
        for d, _, files in os.walk(root):
            if name in files:
                return os.path.join(d, name)
    return None


@lru_cache(maxsize=None)
def _coverage(path):
    try:
        from fontTools.ttLib import TTFont
        return frozenset(TTFont(path, fontNumber=0, lazy=True).getBestCmap())
    except Exception:
        return None


def _fallback_for(ch):
    try:
        p = run(["fc-match", "-f", "%{file}", f":charset={ord(ch):x}:weight=bold"]).stdout.decode()
        return p or None
    except (CutlyError, FileNotFoundError):
        return None


@lru_cache(maxsize=512)
def font(kind, size, text=""):
    """A PIL font of this kind that can draw `text` (falls back for other scripts)."""
    path = next((p for p in map(_find_font, _FONT_FILES[kind]) if p), None)
    if path:
        cov = _coverage(path)
        missing = [c for c in text if cov is not None and ord(c) not in cov and c.strip() and not is_emoji(c)]
        if missing:
            path = _fallback_for(missing[0]) or path
    else:
        path = _find_font("DejaVuSans-Bold.ttf")
    if not path:
        return ImageFont.load_default(size)
    f = ImageFont.truetype(path, size)
    if "[wght]" in path:
        try:
            f.set_variation_by_name("ExtraBold")
        except Exception:
            pass
    return f


def is_emoji(c):
    o = ord(c)
    return o >= 0x1F000 or 0x2600 <= o <= 0x27BF or o in (0x200D, 0xFE0F, 0x2B50, 0x2B55)


@lru_cache(maxsize=128)
def emoji_image(s, size):
    path = _find_font("NotoColorEmoji.ttf")
    if not path:
        raise CutlyError("No color emoji font is installed here.")
    f = ImageFont.truetype(path, 109)  # the only size this bitmap font has
    from PIL import ImageDraw
    im = Image.new("RGBA", (int(f.getlength(s)) + 40, 180), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((20, 20), s, font=f, embedded_color=True)
    box = im.getbbox()
    if not box:
        raise CutlyError(f"Can't draw emoji '{s}'.")
    im = im.crop(box)
    w = max(1, int(round(im.width * size / im.height)))
    return im.resize((w, max(1, size)), Image.LANCZOS)


def over(canvas, patch, x, y, opacity=1.0, multiply=False):
    """Alpha-composite RGBA array `patch` onto RGB array `canvas` at top-left (x, y)."""
    H, W = canvas.shape[:2]
    h, w = patch.shape[:2]
    x, y = int(round(x)), int(round(y))
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0 or opacity <= 0:
        return
    p = patch[y0 - y:y1 - y, x0 - x:x1 - x]
    a = p[..., 3:4].astype(np.float32) * (opacity / 255.0)
    dst = canvas[y0:y1, x0:x1].astype(np.float32)
    src = p[..., :3].astype(np.float32)
    if multiply:
        src = dst * src / 255.0
    canvas[y0:y1, x0:x1] = (dst + (src - dst) * a + 0.5).astype(np.uint8)
