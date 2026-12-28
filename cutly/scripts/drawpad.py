"""Make the finger-drawing page, and turn its pasted code back into an animated drawing."""
import base64, hashlib, io, json, os, re, time
from PIL import Image
from media import CutlyError, seconds, clock
from compose import Composer
from ops import View

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "drawpad.html")


def make(project, at="0", out=None):
    comp = Composer(project)
    t = 0.0 if comp.main["kind"] == "image" else seconds(at, comp.tl.duration)
    f = max(0, min(comp.tl.total - 1, int(round(t * comp.fps))))
    if comp.main["kind"] == "image":
        comp.still = True
    im = Image.fromarray(comp.frame(f))
    view = View(comp, t)
    comp.close()
    im.thumbnail((1000, 1000), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=80)
    pad = hashlib.sha1(f"{view.src}{view.t}{time.time()}".encode()).hexdigest()[:6]
    pdir = os.path.join(project["dir"], "pads")
    os.makedirs(pdir, exist_ok=True)
    with open(os.path.join(pdir, pad + ".json"), "w") as fh:
        json.dump({"src": view.src, "t": view.t, "rect": view.rect}, fh)
    data = {"id": pad, "when": clock(t), "image": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}
    with open(TEMPLATE, encoding="utf-8") as fh:
        html = fh.read().replace("/*DATA*/null", json.dumps(data))
    out = out or os.path.join(project["dir"], f"cutly_drawpad_{pad}.html")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(html)
    return out


def parse(code):
    code = re.sub(r"\s+", "", code)
    m = re.search(r"CUTLY1\.([0-9a-f]{6})\.([A-Za-z0-9_-]+)\.(\d+)", code)
    if not m:
        raise CutlyError("That isn't a Cutly drawing code. It starts with 'CUTLY1.'. Copy the whole box.")
    pad, body, check = m.group(1), m.group(2), int(m.group(3))
    if sum(map(ord, body)) % 65521 != check:
        raise CutlyError("The code is cut off or changed. Copy the whole box again.")
    data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    strokes = []
    for color, width, flat in data["s"]:
        x = y = 0
        pts = []
        for dx, dy in zip(flat[::2], flat[1::2]):
            x, y = x + dx, y + dy
            pts.append((x / 1000.0, y / 1000.0))
        if len(pts) == 1:
            pts.append((pts[0][0] + 0.002, pts[0][1]))
        strokes.append(("#" + color, width / 1000.0, pts))
    return pad, strokes


def decode(project, code, freeze=True, follow=False, dur=None):
    """Returns a normal 'add' request for the drawing."""
    pad, strokes = parse(code)
    info_file = os.path.join(project["dir"], "pads", pad + ".json")
    if not os.path.exists(info_file):
        raise CutlyError("This code is from a different project or an old Draw Pad. Make a new one.")
    with open(info_file) as fh:
        info = json.load(fh)
    comp = Composer(project)
    iv = comp.tl.span_intervals([{"src": info["src"], "a": info["t"], "b": info["t"] + 0.05}])
    if not iv and comp.main["kind"] != "image":
        raise CutlyError("The moment you drew on has since been cut out.")
    t = 0.0 if comp.main["kind"] == "image" else iv[0][0] / comp.fps
    now = View(comp, t).rect
    comp.close()
    r = info["rect"]

    def moved(p):  # pad position -> source -> what's on screen now
        sx, sy = r[0] + p[0] * r[2], r[1] + p[1] * r[3]
        return [(sx - now[0]) / now[2], (sy - now[1]) / now[3]]

    req = {"type": "draw", "shape": "path", "start": round(t, 3), "follow": follow,
           "draw_time": round(min(3.0, 0.6 + 0.35 * len(strokes)), 2),
           "strokes": [{"color": c, "width": w * r[2] / now[2], "points": [moved(p) for p in pts]}
                       for c, w, pts in strokes]}
    if freeze:
        req["freeze"] = True
        if dur:
            req["dur"] = dur
    else:
        req["dur"] = dur or 4.0
    return req
