#!/usr/bin/env python3
"""Makes a test video (moving ball + computer speech) and runs every Cutly tool on it.

  python3 selftest.py [--dir /tmp/cutly_test] [--only NAME]
Groups are independent, so run one at a time on slow machines.
"""
import argparse, hashlib, json, math, os, shutil, subprocess, sys
import numpy as np
import cv2
from PIL import Image, ImageDraw
from media import probe, grab

HERE = os.path.dirname(os.path.abspath(__file__))
W, H, FPS, DUR = 960, 540, 30, 8
SPEECH = "Cutly can circle the moving ball. It can also add captions to your video."
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))


def sh(*cmd, expect=0, **kw):
    p = subprocess.run(list(cmd), capture_output=True, text=True, **kw)
    if expect is not None and p.returncode != expect:
        print(" ".join(cmd)[:300], "\n", p.stdout[-1500:], p.stderr[-2500:])
    return p


def ball_at(t):
    return 130 + 85 * t, 300 + 70 * math.sin(t * 1.3)


def make_assets(d):
    os.makedirs(d, exist_ok=True)
    video = os.path.join(d, "test.mp4")
    if os.path.exists(video):
        return
    rng = np.random.default_rng(3)
    bg = np.zeros((H, W, 3), np.uint8)
    bg[:] = (70, 110, 90)
    bg = np.clip(bg + cv2.resize(rng.normal(0, 14, (54, 96, 3)), (W, H)), 0, 255).astype(np.uint8)
    cv2.rectangle(bg, (700, 60), (860, 190), (200, 190, 150), -1)
    cv2.putText(bg, "SIGN 123", (712, 135), cv2.FONT_HERSHEY_DUPLEX, 1.0, (40, 40, 40), 2)
    wav = os.path.join(d, "speech.wav")
    sh("ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"flite=text='{SPEECH}':voice=slt",
       "-af", "adelay=500:all=1,apad", "-t", str(DUR), "-ar", "48000", "-ac", "2", wav)
    p = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                          "-r", str(FPS), "-i", "-", "-i", wav, "-c:v", "libx264", "-preset", "veryfast",
                          "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", video], stdin=subprocess.PIPE)
    for f in range(FPS * DUR):
        im = bg.copy()
        x, y = map(int, ball_at(f / FPS))
        cv2.circle(im, (x, y), 42, (240, 140, 30), -1, cv2.LINE_AA)
        for dx, dy, r, c in ((-14, -12, 11, (60, 30, 10)), (16, 6, 9, (255, 240, 200)), (-6, 20, 7, (30, 30, 120))):
            cv2.circle(im, (x + dx, y + dy), r, c, -1, cv2.LINE_AA)
        p.stdin.write(im.tobytes())
    p.stdin.close()
    p.wait()
    logo = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    g = ImageDraw.Draw(logo)
    g.ellipse([10, 10, 290, 290], fill=(30, 110, 255, 255))
    g.polygon([(110, 80), (230, 150), (110, 220)], fill=(255, 255, 255, 255))
    logo.save(os.path.join(d, "logo.png"))
    sh("ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=640x640:r=30:d=2.5", "-f", "lavfi", "-i",
       "sine=f=520:d=2.5", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac",
       os.path.join(d, "clip2.mp4"))
    sh("ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=f=220:d=4", "-f", "lavfi", "-i", "sine=f=330:d=4",
       "-filter_complex", "amix=inputs=2,volume=0.8", os.path.join(d, "music.wav"))
    Image.fromarray(grab(video, 2.0, (W, H))).save(os.path.join(d, "photo.jpg"), quality=93)
    with open(os.path.join(d, "subs.srt"), "w") as f:
        f.write("1\n00:00:00,500 --> 00:00:02,600\nCutly can circle the moving ball.\n\n"
                "2\n00:00:02,900 --> 00:00:04,900\nIt can also add captions to your video.\n")


class Project:
    def __init__(self, d, name, source="test.mp4"):
        self.d, self.name = d, name
        self.path = os.path.join(d, "p_" + name)
        shutil.rmtree(self.path, ignore_errors=True)
        self.run("init", os.path.join(d, source))

    def run(self, *args, expect=0):
        return sh(sys.executable, os.path.join(HERE, "cutly.py"), "-p", self.path, *args, expect=expect)

    def add(self, *ops):
        p = self.run("add", json.dumps(list(ops)))
        check(f"add {'+'.join(o.get('shape', o['type']) for o in ops)}", p.returncode == 0)
        return p

    def data(self):
        with open(os.path.join(self.path, "project.json")) as f:
            return json.load(f)

    def render(self, ext="mp4", *extra):
        out = os.path.join(self.d, f"out_{self.name}.{ext}")
        for _ in range(8):
            p = self.run("render", "--out", out, "--budget", "200", *extra, expect=None)
            if p.returncode != 3:
                break
        check(f"render {self.name}", p.returncode == 0, p.stderr[-300:])
        if p.returncode == 0:
            c = self.run("check", out, expect=None)
            check(f"check {self.name}", c.returncode == 0, c.stdout.split("Now LOOK")[0].strip().replace("\n", " | ")[-260:])
            shutil.copy(os.path.join(self.path, "check.png"), os.path.join(self.d, f"check_{self.name}.png"))
        return out


def ball_box(t):
    x, y = ball_at(t)
    return [round((x - 45) / W, 3), round((y - 45) / H, 3), round(90 / W, 3), round(90 / H, 3)]


def t_draw(d):
    p = Project(d, "draw")
    out = p.run("look", "--count", "6")
    check("look sheet", out.returncode == 0 and os.path.exists(os.path.join(p.path, "look.png")))
    p.add({"type": "draw", "shape": "circle", "start": "0:01", "end": "0:06", "box": ball_box(1.0), "follow": True})
    p.add({"type": "draw", "shape": "arrow", "start": 0.3, "dur": 2.5, "from": [0.6, 0.55], "to": [0.73, 0.33], "color": "yellow"},
          {"type": "draw", "shape": "box", "start": 0.6, "dur": 2.5, "box": [0.72, 0.1, 0.18, 0.26], "color": "green"},
          {"type": "draw", "shape": "highlight", "start": 1.2, "dur": 2, "from": [0.73, 0.235], "to": [0.89, 0.235]},
          {"type": "draw", "shape": "label", "start": 2, "dur": 3, "text": "Ball! 🎯", "pos": [0.22, 0.2], "to": [0.3, 0.45]},
          {"type": "draw", "shape": "scribble", "start": 3.5, "dur": 1.5, "box": [0.06, 0.82, 0.25, 0.1], "color": "cyan"},
          {"type": "draw", "shape": "line", "start": 3.5, "dur": 1.5, "from": [0.4, 0.9], "to": [0.6, 0.86], "color": "white"},
          {"type": "draw", "shape": "cross", "start": 3.5, "dur": 1.5, "box": [0.65, 0.75, 0.1, 0.17], "color": "pink"},
          {"type": "draw", "shape": "underline", "start": 3.5, "dur": 1.5, "from": [0.74, 0.34], "to": [0.89, 0.34]},
          {"type": "draw", "shape": "spotlight", "start": 6.2, "dur": 1.5, "box": ball_box(6.2), "follow": True})
    # tracking accuracy against the known path
    sys.path.insert(0, HERE)
    import track
    tr = track.track(os.path.join(d, "test.mp4"), ball_box(1.0), 1.0, 0.0, 7.9, os.path.join(p.path, "cache"))
    errs = []
    for t, b in zip(tr["times"], tr["boxes"]):
        x, y = ball_at(t)
        errs.append(math.hypot((b[0] + b[2] / 2) * W - x, (b[1] + b[3] / 2) * H - y))
    check("tracking follows the ball (both directions)", max(errs) < 25 and not any(tr["lost"]),
          f"mean {np.mean(errs):.1f}px, worst {max(errs):.1f}px of a 90px ball")
    pv = os.path.join(d, "preview_draw.png")
    p.run("preview", "--at", "2.6", "--out", pv)
    check("preview one frame", os.path.exists(pv))
    out = p.render()
    diff = np.abs(grab(out, 2.6, (W, H)).astype(int) - np.array(Image.open(pv)).astype(int)).mean()
    check("preview matches final", diff < 4, f"mean difference {diff:.2f}/255")


def t_edits(d):
    p = Project(d, "editlist")
    p.add({"type": "draw", "shape": "arrow", "start": 1, "dur": 2, "from": [0.2, 0.2], "to": [0.5, 0.5]})
    ident = p.data()["ops"][0]["id"]
    before = p.data()["ops"][0]["to"]
    p.run("move", ident, "-0.1", "0")
    check("move arrow left", abs(p.data()["ops"][0]["to"][0] - (before[0] - 0.1)) < 1e-3)
    p.run("undo")
    check("undo", p.data()["ops"][0]["to"] == before)
    p.run("redo")
    check("redo", p.data()["ops"][0]["to"][0] < before[0])
    p.run("set", ident, '{"color":"blue","start":2,"dur":1}')
    o = p.data()["ops"][0]
    check("set color and time", o["color"] == "blue" and abs(o["spans"][0]["a"] - 2) < 0.05)
    p.add({"type": "cut", "start": 0, "end": 1})
    check("times stay stuck to the footage after a cut", "0:01.00-0:02.00" in p.run("list").stdout,
          p.run("list").stdout.split("\n")[1][:80])
    p.run("remove", ident)
    check("remove", len(p.data()["ops"]) == 1)
    check("typo is rejected", p.run("add", '{"type":"draw","shape":"circle","boxx":[0,0,1,1]}', expect=1).returncode == 1)
    r = p.run("render", "--out", os.path.join(d, "test.mp4"), expect=1)
    check("refuses to overwrite the original", r.returncode == 1 and "original" in r.stderr)
    out = os.path.join(d, "out_resume.mp4")
    r = p.run("render", "--out", out, "--budget", "0", expect=3)
    check("long render stops in time", r.returncode == 3 and "NOT FINISHED" in r.stdout)
    for _ in range(5):
        r = p.run("render", "--out", out, "--budget", "0", expect=None)
        if r.returncode != 3:
            break
    check("resumed render finishes", r.returncode == 0 and abs(probe(out)["duration"] - 7) < 0.2)


def t_rerender(d):
    """A changed edit must show up in the next render (cached pieces must not go stale)."""
    p = Project(d, "rerender")
    cases = (("draw", {"type": "draw", "shape": "circle", "box": [0.1, 0.1, 0.2, 0.2], "start": 0, "dur": 3}),
             ("picture", {"type": "picture", "emoji": "⭐", "pos": [0.5, 0.2], "size": 0.1, "start": 0, "dur": 3}),
             ("blur", {"type": "blur", "box": [0.74, 0.12, 0.1, 0.15], "start": 0, "end": 3}))
    out = os.path.join(d, "out_rerender.mp4")

    def frame():
        p.run("render", "--out", out, "--budget", "200")
        return grab(out, 2.0, (W, H)).astype(int)

    for name, op in cases:
        p.add(op)
        ident = p.data()["ops"][-1]["id"]
        before = frame()
        p.run("move", ident, "0.08", "0.05")
        after = frame()
        check(f"moved {name} appears in the new render", int((np.abs(before - after).sum(2) > 60).sum()) > 200)
        p.run("undo")
        check(f"undo restores the {name}", np.abs(frame() - before).mean() < 0.5)
    r = p.run("render", "--out", out, "--budget", "200")
    check("unchanged pieces are reused", "0 piece(s) rendered" in r.stdout, r.stdout.strip()[:90])


def t_timeline(d):
    p = Project(d, "timeline")
    p.add({"type": "trim", "start": 0.5, "end": 7.5})
    p.add({"type": "cut", "start": 4, "end": 5})
    p.add({"type": "speed", "start": 0, "end": 2, "factor": 2}, {"type": "speed", "start": 3, "end": 4, "factor": 0.5})
    p.add({"type": "join", "file": os.path.join(d, "clip2.mp4")})
    p.add({"type": "transition", "style": "fade", "dur": 0.5}, {"type": "fade", "in": 0.4, "out": 0.6})
    p.add({"type": "freeze", "start": 1.5, "dur": 1})
    p.add({"type": "music", "file": os.path.join(d, "music.wav"), "volume": 0.4},
          {"type": "volume", "start": 0, "end": 1, "factor": 0.5})
    out = p.render()
    # by hand: 7s trimmed - 1s cut; 2s at 2x (-1s); 1s at half speed (+1s); +2.5s joined; +1s freeze;
    # two real cuts/joins faded 0.5s each (-1s) = 8.5s
    check("length matches hand calculation", abs(probe(out)["duration"] - 8.5) < 0.1, f"{probe(out)['duration']:.2f}s")
    gif = p.render("gif")
    check("GIF export", os.path.exists(gif) and probe(gif)["w"] == 480)
    p2 = Project(d, "slidewipe")
    p2.add({"type": "cut", "start": 2, "end": 3}, {"type": "join", "file": os.path.join(d, "clip2.mp4")},
           {"type": "join", "file": os.path.join(d, "photo.jpg"), "dur": 1.5},
           {"type": "transition", "style": "black", "dur": 0.6})
    p2.add({"type": "transition", "style": "slide", "dur": 0.6, "at": [2]},
           {"type": "transition", "style": "wipe", "dur": 0.6, "at": [3]})
    out2 = p2.render()
    # 7s after cut + 2.5 clip + 1.5 photo, dip-to-black keeps length, slide and wipe overlap 0.6s each
    check("slide/wipe/black length", abs(probe(out2)["duration"] - 9.8) < 0.1, f"{probe(out2)['duration']:.2f}s")
    # ducking: music must be quieter while the voice talks
    p3 = Project(d, "duck")
    p3.add({"type": "music", "file": os.path.join(d, "music.wav"), "volume": 0.6})
    a = p3.render()

    def tone(path, t):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-t", "0.6", "-i", path, "-ac", "1", "-ar",
                              "8000", "-f", "f32le", "-"], capture_output=True).stdout
        x = np.frombuffer(raw, np.float32)
        spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
        return spec[int(220 * len(x) / 8000) - 1:int(220 * len(x) / 8000) + 2].max()

    speaking, quiet = tone(a, 1.0), tone(a, 6.3)
    check("music gets quieter under the voice", speaking < quiet * 0.6,
          f"{20 * math.log10(speaking / quiet):.1f} dB while talking")


def t_looks(d):
    p = Project(d, "looks")
    p.add({"type": "picture", "file": os.path.join(d, "logo.png"), "pos": "top-right", "size": 0.14, "anim": "pop"},
          {"type": "picture", "emoji": "🔥", "pos": [0.12, 0.15], "size": 0.1, "start": 1, "dur": 3},
          {"type": "picture", "file": os.path.join(d, "logo.png"), "pos": "bottom-left", "size": 0.12, "outline": True,
           "rotate": -12, "anim": "fade", "start": 2, "dur": 3},
          {"type": "picture", "file": os.path.join(d, "clip2.mp4"), "pos": "bottom-right", "size": 0.25, "start": 0.5, "dur": 2})
    p.add({"type": "blur", "box": [0.73, 0.11, 0.17, 0.24], "style": "pixel", "shape": "rect"})
    p.add({"type": "blur", "box": ball_box(2.0), "seen_at": 2.0, "start": 1, "end": 5, "follow": True, "style": "soft"})
    p.add({"type": "zoom", "start": 5, "end": 7.5, "box": ball_box(5.0), "follow": True})
    p.add({"type": "filter", "name": "warm", "start": 6, "end": 8})
    out = p.render()
    x, y = map(int, ball_at(3.0))
    before = grab(os.path.join(d, "test.mp4"), 3.0, (W, H))[y - 25:y + 25, x - 25:x + 25].astype(float)
    after = grab(out, 3.0, (W, H))[y - 25:y + 25, x - 25:x + 25].astype(float)
    sharp = lambda a: cv2.Laplacian(cv2.cvtColor(a.astype(np.uint8), cv2.COLOR_RGB2GRAY), cv2.CV_64F).var()
    check("blur follows the moving ball", sharp(after) < sharp(before) * 0.25,
          f"detail {sharp(before):.0f} -> {sharp(after):.0f}")
    p2 = Project(d, "allfilters")
    for name in ("bw", "warm", "cool", "bright", "contrast", "vivid", "vintage", "soft", "sharpen", "vignette"):
        p2.run("add", json.dumps({"type": "filter", "name": name, "start": 0, "end": 1}))
    check("all 10 filters", len(p2.data()["ops"]) == 10)


def t_captions(d):
    for name, req in (("cap_srt", {"srt": os.path.join(d, "subs.srt"), "style": "bold"}),
                      ("cap_text", {"text": SPEECH, "style": "clean"})):
        p = Project(d, name)
        p.add(dict({"type": "captions"}, **req))
        p.render()
    words = p.data()["ops"][0]["words"]
    check("captions keep the given words exactly", " ".join(w["w"] for w in words) == SPEECH)
    check("estimated timing stays inside the speech", 0.3 < words[0]["a"] < 0.9 and words[-1]["b"] < 7.0,
          f"first {words[0]['a']}s, last {words[-1]['b']}s")
    r = sh(sys.executable, os.path.join(HERE, "transcribe.py"), os.path.join(d, "test.mp4"), "--out",
           os.path.join(d, "words.json"), expect=None, timeout=200)
    check("speech-to-text: works, or says what to allow", r.returncode == 0 or (r.returncode == 2 and "hf.co" in r.stdout),
          "available" if r.returncode == 0 else "blocked here, message shown")


def t_vertical(d):
    p = Project(d, "vertical")
    p.add({"type": "crop", "aspect": "9:16", "follow": True, "track": ball_box(2.0), "seen_at": 2.0})
    p.add({"type": "draw", "shape": "label", "start": 1, "dur": 4, "text": "Watch this", "pos": [0.05, 0.02]},
          {"type": "picture", "file": os.path.join(d, "logo.png"), "pos": "top-right", "size": 0.18})
    p.add({"type": "captions", "srt": os.path.join(d, "subs.srt")})
    p.render()
    for i, (aspect, fit) in enumerate((("1:1", "fill"), ("16:9", "blur"), ("9:16", "blur"))):
        q = Project(d, f"crop{i}")
        q.add({"type": "crop", "aspect": aspect, "fit": fit}, {"type": "trim", "start": 1, "end": 2})
        out = q.render()
        i_ = probe(out)
        want = {"1:1": 1, "16:9": 16 / 9, "9:16": 9 / 16}[aspect]
        check(f"crop {aspect} {fit}", abs(i_["w"] / i_["h"] - want) < 0.01, f"{i_['w']}x{i_['h']}")


def t_photo(d):
    p = Project(d, "photo", "photo.jpg")
    p.add({"type": "draw", "shape": "circle", "box": ball_box(2.0)},
          {"type": "draw", "shape": "label", "text": "Here", "pos": [0.55, 0.85], "to": [0.34, 0.75]},
          {"type": "picture", "emoji": "⭐", "pos": "top-left", "size": 0.1})
    p.render("jpg")
    p.render("mp4", "--seconds", "3")


def t_drawpad(d):
    p = Project(d, "drawpad")
    r = p.run("drawpad", "--at", "3", "--out", os.path.join(d, "drawpad.html"))
    check("Draw Pad page made", r.returncode == 0)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        ctx = b.new_context(viewport={"width": 390, "height": 800}, has_touch=True, device_scale_factor=2)
        pg = ctx.new_page()
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto("file://" + os.path.join(d, "drawpad.html"))
        pg.wait_for_function("document.getElementById('c').width > 300")
        cdp = ctx.new_cdp_session(pg)

        def finger(points):
            box = pg.locator("#c").bounding_box()
            pts = [{"x": box["x"] + u * box["width"], "y": box["y"] + v * box["height"]} for u, v in points]
            cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [pts[0]]})
            for q in pts[1:]:
                cdp.send("Input.dispatchTouchEvent", {"type": "touchMove", "touchPoints": [q]})
            cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})

        finger([(0.40 + 0.09 * math.cos(a / 8), 0.45 + 0.16 * math.sin(a / 8)) for a in range(0, 52)])
        pg.get_by_label("Yellow").click()
        finger([(0.75, 0.6 + i * 0.001) if i < 0 else (0.75 - i * 0.02, 0.8 - i * 0.015) for i in range(12)])
        finger([(0.1, 0.1), (0.2, 0.2)])
        pg.click("#undo")
        code = pg.input_value("#code")
        pg.click("#copy")
        pg.wait_for_timeout(300)
        msg = pg.inner_text("#msg")
        pg.screenshot(path=os.path.join(d, "drawpad_phone.png"), full_page=True)
        wide = pg.evaluate("document.documentElement.scrollWidth")
        b.close()
    check("finger drawing gives a code", code.startswith("CUTLY1.") and not errors, f"{len(code)} characters {errors}")
    check("Copy button answers", bool(msg), msg)
    check("fits a phone screen", wide <= 390, f"{wide}px")
    r = p.run("paste", code[:-40], expect=1)
    check("cut-off code is rejected", r.returncode == 1)
    wrapped = "\n".join(code[i:i + 60] for i in range(0, len(code), 60))
    r = p.run("paste", wrapped)
    ops = p.data()["ops"]
    check("pasted code becomes an animated drawing", r.returncode == 0 and len(ops[0]["strokes"]) == 2)
    p.render()


GROUPS = {"draw": t_draw, "edits": t_edits, "rerender": t_rerender, "timeline": t_timeline, "looks": t_looks, "captions": t_captions,
          "vertical": t_vertical, "photo": t_photo, "drawpad": t_drawpad}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="/tmp/cutly_test")
    ap.add_argument("--only")
    a = ap.parse_args()
    make_assets(a.dir)
    original = hashlib.sha1(open(os.path.join(a.dir, "test.mp4"), "rb").read()).hexdigest()
    for name, fn in GROUPS.items():
        if a.only and name not in a.only.split(","):
            continue
        print(f"== {name}")
        try:
            fn(a.dir)
        except Exception as e:
            import traceback
            traceback.print_exc()
            check(f"{name} crashed", False, str(e))
    check("original file unchanged", hashlib.sha1(open(os.path.join(a.dir, "test.mp4"), "rb").read()).hexdigest() == original)
    print(f"\n{sum(results)}/{len(results)} passed")
    sys.exit(0 if all(results) else 1)
