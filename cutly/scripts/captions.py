"""Caption words, timing and the two caption styles. Words are never invented."""
import re, subprocess, unicodedata
from functools import lru_cache
import numpy as np
from PIL import Image, ImageDraw
from media import CutlyError, font, rgb, over, probe, seconds, is_emoji, emoji_image


def parse_srt(text):
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").replace("\ufeff", "").strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines):
            m = re.match(r"\s*([\d:,.]+)\s*-->\s*([\d:,.]+)", line)
            if m:
                a, b = (seconds(g.replace(",", ".")) for g in m.groups())
                words = re.sub(r"<[^>]+>|\{[^}]*\}", "", " ".join(lines[i + 1:])).strip()
                if words:
                    cues.append((a, b, words))
                break
    if not cues:
        raise CutlyError("No subtitle lines found in that SRT file.")
    return cues


def _spread(words, a, b):
    """Share a time span between words by their length."""
    weights = [len(w) + 2 for w in words]
    total, t, out = sum(weights), a, []
    for w, k in zip(words, weights):
        d = (b - a) * k / total
        out.append({"w": w, "a": round(t, 3), "b": round(t + d, 3)})
        t += d
    return out


def words_from_cues(cues):
    out = []
    for i, (a, b, text) in enumerate(cues):
        ws = _spread(text.split(), a, b)
        if ws:
            ws[-1]["end"] = True
        out += ws
    return out


def speech_intervals(path, a=0.0, b=None):
    """Loud stretches of the audio (a rough stand-in for where someone talks)."""
    info = probe(path)
    b = info["duration"] if b is None else b
    if not info["audio"]:
        return [(a, b)]
    p = subprocess.run(["ffmpeg", "-nostdin", "-v", "info", "-i", path, "-vn", "-af",
                        "highpass=f=200,lowpass=f=3500,silencedetect=noise=-35dB:d=0.3", "-f", "null", "-"],
                       capture_output=True, text=True, errors="replace")
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", p.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", p.stderr)]
    quiet = list(zip(starts, ends + [info["duration"]] * (len(starts) - len(ends))))
    spans, t = [], a
    for s, e in quiet:
        if s > t:
            spans.append((t, min(s, b)))
        t = max(t, e)
    if t < b:
        spans.append((t, b))
    return [(x, y) for x, y in spans if y - x > 0.15] or [(a, b)]


def words_from_text(text, spans):
    """The user's own words, timed by spreading them over the loud parts (estimated)."""
    words = text.split()
    if not words:
        raise CutlyError("The caption text is empty.")
    total = sum(b - a for a, b in spans)
    virtual = _spread(words, 0.0, total)

    def real(v, is_end):
        for a, b in spans:
            if v < b - a - 1e-6 or (is_end and v <= b - a + 1e-6):
                return a + v
            v -= b - a
        return spans[-1][1]

    for w in virtual:
        w["a"], w["b"] = round(real(w["a"], False), 3), round(real(w["b"], True), 3)
        w["b"] = max(w["b"], w["a"] + 0.05)
    return virtual


def chunk(words, style):
    """words carry output times 'a','b'. Returns [{words, a, b}]."""
    max_words, max_chars, gap = (3, 18, 0.5) if style == "bold" else (11, 64, 0.8)
    out, cur = [], []
    for w in sorted(words, key=lambda x: x["a"]):
        if cur:
            chars = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
            prev = cur[-1]
            if (len(cur) >= max_words or chars > max_chars or w["a"] - prev["b"] > gap or prev.get("end")
                    or re.search(r"[.!?…]$", prev["w"]) or (style == "bold" and re.search(r"[,;:]$", prev["w"]))):
                out.append(cur)
                cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    chunks = [{"words": c, "a": c[0]["a"], "b": c[-1]["b"]} for c in out]
    for this, nxt in zip(chunks, chunks[1:]):
        # hold across tiny gaps so the text doesn't flicker; never overlap the next one
        this["b"] = nxt["a"] if nxt["a"] - this["b"] < 0.35 else this["b"] + 0.15
    return chunks


def _layout(texts, fonts, size, max_w):
    space = fonts[0].getlength(" ")
    widths = [sum(emoji_image(c, size).width for c in t if is_emoji(c) and c not in "\ufe0f\u200d")
              + f.getlength("".join(c for c in t if not is_emoji(c))) for t, f in zip(texts, fonts)]
    lines, cur, w = [], [], 0.0
    for i, ww in enumerate(widths):
        if cur and w + space + ww > max_w:
            lines.append(cur)
            cur, w = [], 0.0
        w += (space if cur else 0) + ww
        cur.append(i)
    lines.append(cur)
    return lines, widths, space


def _right_to_left(text):
    return any(unicodedata.bidirectional(c) in ("R", "AL") for c in text)


@lru_cache(maxsize=96)
def caption_patch(texts, active, style, size, max_w, hi):
    kind = "impact" if style == "bold" else "medium"
    while True:
        fonts = [font(kind, size, t) for t in texts]  # per word, so mixed alphabets work
        lines, widths, space = _layout(texts, fonts, size, max_w)
        if (max(widths) <= max_w and len(lines) <= 3) or size <= 16:
            break
        size = int(size * 0.88)
    asc = max(f.getmetrics()[0] for f in fonts)
    desc = max(f.getmetrics()[1] for f in fonts)
    lh = int((asc + desc) * (0.92 if style == "bold" else 1.0))
    line_w = [sum(widths[i] for i in l) + space * (len(l) - 1) for l in lines]
    stroke = max(2, size // 9) if style == "bold" else 0
    pad = int(size * 0.45)
    W, H = int(max(line_w)) + 2 * pad, lh * len(lines) + 2 * pad
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if style == "clean":
        d.rounded_rectangle([pad * 0.3, pad * 0.6, W - pad * 0.3, H - pad * 0.5], size * 0.3, fill=(0, 0, 0, 165))
    for n, (l, lw) in enumerate(zip(lines, line_w)):
        x, base = (W - lw) / 2, pad + n * lh + asc
        for i in (l[::-1] if _right_to_left("".join(texts)) else l):
            color = hi if (style == "bold" and i == active) else (255, 255, 255)
            plain = "".join(c for c in texts[i] if not is_emoji(c))
            f = fonts[i]
            if style == "bold":
                d.text((x, base + stroke * 0.8), plain, font=f, anchor="ls", fill=(0, 0, 0, 120),
                       stroke_width=stroke, stroke_fill=(0, 0, 0, 120))
            d.text((x, base), plain, font=f, anchor="ls", fill=color + (255,), stroke_width=stroke,
                   stroke_fill=(10, 10, 10, 255))
            ex = x + f.getlength(plain)
            for c in texts[i]:
                if is_emoji(c) and c not in "\ufe0f\u200d":
                    em = emoji_image(c, size)
                    im.alpha_composite(em, (int(ex), max(0, int(base - size * 0.9))))
                    ex += em.width
            x += widths[i] + space
    return np.array(im)


def draw_captions(canvas, chunks, t, op, safe):
    """chunks are in output seconds. Call this after everything else so nothing hides captions."""
    c = next((c for c in chunks if c["a"] <= t < c["b"]), None)
    if not c:
        return
    H, W = canvas.shape[:2]
    style = op.get("style", "bold")
    vertical = H > W * 1.3
    if style == "bold":
        size = int(min(W, H) * (0.092 if vertical else 0.085) * op.get("size", 1.0))
    else:
        size = int(min(W, H) * (0.048 if vertical else 0.052) * op.get("size", 1.0))
    upper = op.get("upper", style == "bold")
    texts = tuple(w["w"].upper() if upper else w["w"] for w in c["words"])
    active = 0
    for i, w in enumerate(c["words"]):
        if t >= w["a"]:
            active = i
    max_w = int(W * (0.68 if vertical else 0.84))
    patch = caption_patch(texts, active if style == "bold" else -1, style, size, max_w,
                          rgb(op.get("highlight", "yellow")))
    ph, pw = patch.shape[:2]
    default_y = (0.70 if vertical else 0.84) if style == "bold" else (0.72 if vertical else 0.90)
    cy = op.get("pos_y", default_y) * H
    cy = min(max(cy, safe[1] + ph / 2), safe[3] - ph / 2)
    over(canvas, patch, (W - pw) / 2, cy - ph / 2)
