"""Turns a plain request (positions and times as seen in the current edit) into a stored edit."""
import json, os
from media import CutlyError, probe, seconds, rgb
from compose import ANCHORS, aspect_value
import captions

SHAPES = {"arrow", "circle", "box", "line", "underline", "highlight", "scribble", "cross", "label", "spotlight", "path"}
TIME = {"start", "end", "dur", "seen_at"}
FIELDS = {
    "draw": {"shape", "box", "from", "to", "pos", "strokes", "text", "color", "width", "size", "draw_time",
             "follow", "track", "freeze", "hold", "screen"},
    "blur": {"box", "follow", "style", "shape", "strength"},
    "zoom": {"center", "box", "factor", "ramp", "follow", "track"},
    "filter": {"name", "strength"},
    "picture": {"file", "emoji", "pos", "size", "anim", "rotate", "outline", "shape", "opacity", "video_start"},
    "crop": {"aspect", "focus", "fit", "follow", "track"},
    "trim": set(), "cut": set(), "speed": {"factor"}, "freeze": set(),
    "join": {"file", "where"}, "transition": {"style", "at"}, "fade": {"in", "out"},
    "music": {"file", "volume", "duck"}, "volume": {"factor"},
    "captions": {"srt", "words_json", "text", "words", "style", "highlight", "pos_y", "size", "upper",
                 "times", "source"},
}
FILTERS = {"bw", "warm", "cool", "bright", "contrast", "vivid", "vintage", "soft", "sharpen", "vignette"}


def _file(path):
    path = os.path.abspath(os.path.expanduser(path))
    probe(path)
    return path


def _number(op, key, lo, hi, default):
    v = op.get(key, default)
    if not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise CutlyError(f"'{key}' must be a number from {lo} to {hi}.")
    return v


def _box(v):
    if not (isinstance(v, list) and len(v) == 4 and v[2] > 0 and v[3] > 0):
        raise CutlyError("A box is [x, y, width, height] in 0-1, with (x, y) the top-left corner.")
    return [float(n) for n in v]


def _point(v):
    if not (isinstance(v, list) and len(v) == 2):
        raise CutlyError("A point is [x, y] in 0-1.")
    return [float(n) for n in v]


class View:
    """Converts what you see at one output moment into source coordinates."""

    def __init__(self, comp, t):
        f = max(0, min(comp.tl.total - 1, int(round(t * comp.fps))))
        _, seg, local = comp.tl.at(f)[-1]
        self.src, self.t = seg.src, round(comp.tl.src_time(seg, local), 4)
        self.rect = comp.view(seg.src, f, self.t)

    def point(self, p):
        x, y = _point(p)
        rx, ry, rw, rh = self.rect
        return [round(rx + x * rw, 5), round(ry + y * rh, 5)]

    def box(self, b):
        x, y, w, h = _box(b)
        return self.point([x, y]) + [round(w * self.rect[2], 5), round(h * self.rect[3], 5)]


def _span(req, comp, default_dur=None):
    """(start, end) in edit seconds, or (None, None) for the whole video."""
    total = comp.tl.duration
    a, b, d = seconds(req.get("start"), total), seconds(req.get("end"), total), seconds(req.get("dur"))
    if a is None and b is None and d is None and default_dur is None:
        return None, None
    a = 0.0 if a is None else a
    if b is None:
        b = a + (d if d is not None else default_dur) if (d or default_dur) else total
    if comp.main["kind"] != "image":
        if a >= total:
            raise CutlyError(f"Start {a:.2f}s is past the end ({total:.2f}s).")
        b = min(b, total)
    if b <= a:
        raise CutlyError("End must be after start.")
    return a, b


def _track_box(op, req, view):
    if req.get("track"):
        return view.box(req["track"])
    if "box" in op:
        return list(op["box"])
    p = op.get("to") or op.get("pos") or op.get("from")
    if op.get("shape") == "path":
        xs = [q[0] for s in op["strokes"] for q in s["points"]]
        ys = [q[1] for s in op["strokes"] for q in s["points"]]
        return [min(xs), min(ys), max(max(xs) - min(xs), 0.04), max(max(ys) - min(ys), 0.04)]
    if op.get("shape") in ("line", "underline", "highlight"):
        p = [(op["from"][0] + op["to"][0]) / 2, (op["from"][1] + op["to"][1]) / 2]
    w, h = 0.11 * view.rect[2], 0.16 * view.rect[3]
    return [p[0] - w / 2, p[1] - h / 2, w, h]


def build(req, comp, project):
    """Returns the stored form of a new edit."""
    kind = req.get("type")
    if kind not in FIELDS:
        raise CutlyError(f"Unknown edit type '{kind}'. Types: {', '.join(sorted(FIELDS))}.")
    unknown = set(req) - FIELDS[kind] - TIME - {"type"}
    if unknown:
        raise CutlyError(f"'{kind}' doesn't take: {', '.join(sorted(unknown))}. "
                         f"It takes: {', '.join(sorted(FIELDS[kind] | TIME))}.")
    op = {"type": kind}
    total = comp.tl.duration

    if kind in ("trim", "cut", "speed"):
        a, b = _span(req, comp)
        if a is None:
            if kind != "speed":
                raise CutlyError(f"'{kind}' needs a start and/or end.")
            a, b = 0.0, total
        op["spans"] = comp.tl.range_to_spans(a, b)
        if kind == "speed":
            op["factor"] = _number(req, "factor", 0.1, 10, 1.0)
    elif kind == "freeze":
        op["at"] = comp.tl.out_to_src(seconds(req.get("start", 0), total))
        op["dur"] = seconds(req.get("dur", 2))
    elif kind == "join":
        path = _file(req["file"])
        key = f"s{len(project['sources']) + 1}"
        st = os.stat(path)
        project["sources"][key] = {"path": path, "size": st.st_size, "mtime": st.st_mtime}
        where = req.get("where", "end")
        if where not in ("start", "end"):
            where = comp.tl.out_to_src(seconds(where, total))
        op.update(source=key, where=where, dur=seconds(req.get("dur", 3)))
    elif kind == "transition":
        style = req.get("style", "fade")
        if style not in ("fade", "black", "slide", "wipe"):
            raise CutlyError("Transition style: fade, black, slide or wipe.")
        op.update(style=style, dur=seconds(req.get("dur", 0.5)), at=req.get("at", "all"))
        if len(comp.tl.segs) < 2:
            print("Note: there is only one piece now, so a transition shows once you cut or join.")
    elif kind == "fade":
        op.update({"in": _number(req, "in", 0, 10, 0), "out": _number(req, "out", 0, 10, 0)})
    elif kind == "music":
        op.update(file=_file(req["file"]), volume=_number(req, "volume", 0, 3, 0.3),
                  duck=bool(req.get("duck", True)), start_s=seconds(req.get("start", 0), total))
        if not probe(op["file"])["audio"]:
            raise CutlyError("That music file has no sound.")
    elif kind == "volume":
        a, b = _span(req, comp)
        op["spans"] = None if a is None else comp.tl.range_to_spans(a, b)
        op["factor"] = _number(req, "factor", 0, 8, 1.0)
    elif kind == "filter":
        a, b = _span(req, comp)
        if req.get("name") not in FILTERS:
            raise CutlyError(f"Filters: {', '.join(sorted(FILTERS))}.")
        op.update(spans=None if a is None else comp.tl.range_to_spans(a, b), name=req["name"],
                  strength=_number(req, "strength", 0, 2, 1.0))
    elif kind == "picture":
        a, b = _span(req, comp)
        op["spans"] = None if a is None else comp.tl.range_to_spans(a, b)
        if req.get("emoji"):
            op["emoji"] = req["emoji"]
        elif req.get("file"):
            op["file"] = _file(req["file"])
        else:
            raise CutlyError("A picture needs 'file' or 'emoji'.")
        pos = req.get("pos", "top-right")
        if isinstance(pos, str) and pos not in ANCHORS:
            raise CutlyError(f"pos is [x, y] (centre) or one of: {', '.join(ANCHORS)}.")
        op["pos"] = pos if isinstance(pos, str) else _point(pos)
        op["size"] = _number(req, "size", 0.02, 2, 0.14 if req.get("emoji") else 0.22)
        for k in ("anim", "rotate", "outline", "shape", "opacity"):
            if k in req:
                op[k] = req[k]
        if "video_start" in req:
            op["video_start"] = seconds(req["video_start"])
    elif kind == "crop":
        aspect_value(req.get("aspect", ""))
        view = View(comp, seconds(req.get("seen_at", 0), total))
        f = req.get("focus", [0.5, 0.5])
        f = [f, 0.5] if isinstance(f, (int, float)) else f
        op.update(aspect=req["aspect"], fit=req.get("fit", "fill"), focus=view.point(f), at={"src": view.src, "t": view.t})
        if op["fit"] not in ("fill", "blur"):
            raise CutlyError("fit is 'fill' (crop) or 'blur' (keep all, blurred bars).")
        if req.get("follow"):
            if not req.get("track"):
                raise CutlyError("To follow something, give 'track': [x,y,w,h] around it (and 'seen_at').")
            op.update(follow=True, track_box=view.box(req["track"]), spans=None)
    elif kind == "captions":
        op.update(_captions(req, comp, project))
    else:  # draw, blur, zoom
        default = {"draw": 3.0, "zoom": 3.0, "blur": None}[kind]
        freeze = req.get("freeze")
        if freeze:
            a = seconds(req.get("start", 0), total)
            b = None
        else:
            a, b = _span(req, comp, default)
        seen = seconds(req.get("seen_at"), total)
        view = View(comp, seen if seen is not None else (a or 0.0))
        op["at"] = {"src": view.src, "t": view.t}
        op["spans"] = None if (a is None or freeze) else comp.tl.range_to_spans(a, b)
        op["follow"] = bool(req.get("follow", False))
        if kind == "blur":
            op.update(box=view.box(req.get("box")), style=req.get("style", "pixel"),
                      shape=req.get("shape", "ellipse"), strength=_number(req, "strength", 0.3, 3, 1.0))
        elif kind == "zoom":
            if req.get("box"):
                x, y, w, h = _box(req["box"])
                center, factor = [x + w / 2, y + h / 2], min(3.0, max(1.2, 0.45 / max(w, h)))
            else:
                center, factor = req.get("center", [0.5, 0.5]), 1.6
            op.update(center=view.point(center), factor=_number(req, "factor", 1.05, 6, factor),
                      ramp=seconds(req.get("ramp", 0.4)))
        else:
            _draw(op, req, view)
            if freeze:
                if op["follow"]:
                    raise CutlyError("A frozen frame doesn't move, so use either freeze or follow.")
                hold = seconds(req.get("hold", 1.5))
                extra = seconds(req.get("dur")) if req.get("dur") else None
                op["freeze"] = round(extra or op["draw_time"] + hold, 3)
        if op["follow"]:
            if kind == "blur":
                op["track_box"] = list(op["box"])
            elif kind == "zoom":
                if req.get("track") or req.get("box"):
                    op["track_box"] = view.box(req.get("track") or req["box"])
                else:
                    raise CutlyError("To follow with a zoom, give 'box' or 'track' around the thing.")
            else:
                op["track_box"] = _track_box(op, req, view)
    return op


def _draw(op, req, view):
    shape = req.get("shape")
    if shape not in SHAPES:
        raise CutlyError(f"Shapes: {', '.join(sorted(SHAPES - {'path'}))}.")
    # a title with no target and nothing to follow stays put on screen
    screen = bool(req.get("screen", shape == "label" and "to" not in req and not req.get("follow")))
    conv_p = _point if screen else view.point
    conv_b = _box if screen else view.box
    need = {"arrow": ["from", "to"], "line": ["from", "to"], "underline": ["from", "to"],
            "highlight": ["from", "to"], "circle": ["box"], "box": ["box"], "spotlight": ["box"],
            "scribble": ["box"], "cross": ["box"], "label": ["text", "pos"], "path": ["strokes"]}[shape]
    missing = [k for k in need if k not in req]
    if missing:
        raise CutlyError(f"'{shape}' needs: {', '.join(missing)}.")
    op["shape"] = shape
    if screen:
        op["screen"] = True
    for k in ("from", "to", "pos"):
        if k in req:
            op[k] = conv_p(req[k])
    if "box" in req:
        op["box"] = conv_b(req["box"])
    if "strokes" in req:
        op["strokes"] = [{"color": s.get("color", "#ff3b30"), "width": s.get("width", 0.012),
                          "points": [conv_p(p) for p in s["points"]]} for s in req["strokes"]]
    if "text" in req:
        op["text"] = str(req["text"])
    op["color"] = req.get("color", "yellow" if shape in ("highlight", "label") else "red")
    rgb(op["color"])
    op["width"] = _number(req, "width", 0.2, 8, 1.0)
    op["size"] = _number(req, "size", 0.3, 5, 1.0)
    op["draw_time"] = seconds(req.get("draw_time", {"label": 0.8, "path": 1.8, "spotlight": 0.4}.get(shape, 0.6)))


def _captions(req, comp, project):
    src = req.get("source", "main")
    if src not in project["sources"]:
        raise CutlyError(f"No clip called '{src}'. Clips: {', '.join(project['sources'])}.")
    out = {"style": req.get("style", "bold")}
    if out["style"] not in ("bold", "clean"):
        raise CutlyError("Caption style: bold or clean.")
    for k in ("highlight", "pos_y", "size", "upper"):
        if k in req:
            out[k] = req[k]
    rgb(out.get("highlight", "yellow"))
    estimated = False
    if req.get("words"):
        words = [dict(w) for w in req["words"]]
    elif req.get("words_json"):
        with open(req["words_json"], encoding="utf-8") as f:
            words = json.load(f)["words"]
    elif req.get("srt"):
        with open(req["srt"], encoding="utf-8-sig", errors="replace") as f:
            words = captions.words_from_cues(captions.parse_srt(f.read()))
        estimated = True  # line times are exact, word times inside a line are estimated
        if req.get("times") == "output":
            for w in words:
                w["a"] = comp.tl.out_to_src(w["a"])["t"]
                w["b"] = comp.tl.out_to_src(max(w["a"], w["b"] - 0.01))["t"]
    elif req.get("text"):
        a, b = seconds(req.get("start")), seconds(req.get("end"))
        if a is not None or b is not None:
            sp = comp.tl.range_to_spans(a or 0.0, b or comp.tl.duration)[0]
            src, a, b = sp["src"], sp["a"], sp["b"]
        path = project["sources"][src]["path"]
        words = captions.words_from_text(req["text"], captions.speech_intervals(path, a or 0.0, b))
        estimated = True
    else:
        raise CutlyError("Captions need 'srt', 'text' or 'words_json'. Never make up words.")
    for w in words:
        w.setdefault("src", src)
    out.update(words=words, estimated=estimated)
    return out


def patch(op, req, comp, project):
    """Change some fields of a stored edit; everything else stays as it was."""
    kind = op["type"]
    unknown = set(req) - FIELDS[kind] - TIME
    if unknown:
        raise CutlyError(f"'{kind}' doesn't take: {', '.join(sorted(unknown))}.")
    new = dict(op)
    iv = comp.tl.intervals(op) if ("spans" in op or op.get("freeze")) else []
    cur_a = iv[0][0] / comp.fps if iv else 0.0
    cur_b = iv[-1][1] / comp.fps if iv else comp.tl.duration
    view = View(comp, seconds(req.get("seen_at"), comp.tl.duration) if "seen_at" in req else cur_a)
    if TIME & set(req):
        if kind in ("trim", "cut"):
            raise CutlyError("To change a trim or cut, remove it (or undo) and add it again.")
        if op.get("freeze"):
            if "dur" in req:
                new["freeze"] = seconds(req["dur"])
            if "start" in req:
                new["at"] = comp.tl.out_to_src(seconds(req["start"]))
        elif kind == "music":
            new["start_s"] = seconds(req.get("start", op["start_s"]))
        elif kind == "freeze":
            new["dur"] = seconds(req.get("dur", op["dur"]))
            if "start" in req:
                new["at"] = comp.tl.out_to_src(seconds(req["start"]))
        else:
            a = seconds(req.get("start"), comp.tl.duration)
            b = seconds(req.get("end"), comp.tl.duration)
            a = cur_a if a is None else a
            if "dur" in req:
                b = a + seconds(req["dur"])
            elif b is None:
                b = cur_b if a < cur_b else a + (cur_b - cur_a)
            new["spans"] = comp.tl.range_to_spans(a, min(b, comp.tl.duration))
            if not new["spans"]:
                raise CutlyError("That time range is empty.")
    screen = op.get("screen") or kind == "picture"
    for k, v in req.items():
        if k in TIME:
            continue
        if k in ("from", "to") or (k == "pos" and kind == "draw"):
            new[k] = _point(v) if screen else view.point(v)
        elif k == "box":
            new[k] = _box(v) if screen else view.box(v)
        elif k in ("center", "focus"):
            new[k] = view.point([v, 0.5] if isinstance(v, (int, float)) else v)
        elif k == "track":
            new["track_box"] = view.box(v)
        elif k == "file":
            new[k] = _file(v)
        else:
            new[k] = v
    if kind == "captions" and {"srt", "text", "words_json", "words"} & set(req):
        new = {"type": kind, "id": op["id"], **_captions({k: v for k, v in {**op, **req}.items()
               if k in FIELDS[kind] and (k not in ("words",) or "words" in req)}, comp, project)}
    if new.get("follow") and ("box" in req or "to" in req or "track" in req or "seen_at" in req):
        new["at"] = {"src": view.src, "t": view.t}
        if "track" not in req:
            new["track_box"] = list(new["box"]) if "box" in new else _track_box(new, {}, view)
    elif new.get("follow") and not op.get("follow"):
        new["at"] = {"src": view.src, "t": view.t}
        new["track_box"] = new.get("track_box") or _track_box(new, {}, view)
    return new


def move(op, dx, dy, comp):
    """Nudge by a fraction of the screen (negative dx = left, negative dy = up)."""
    new = json.loads(json.dumps(op))
    kind = op["type"]
    if kind == "captions":
        vertical = comp.H > comp.W * 1.3
        base = (0.70 if vertical else 0.84) if op["style"] == "bold" else (0.72 if vertical else 0.90)
        new["pos_y"] = round(op.get("pos_y", base) + dy, 4)
        return new
    if kind == "picture":
        if isinstance(op["pos"], str):
            if op.get("emoji") or not op["file"].lower().endswith((".mp4", ".mov", ".webm", ".mkv")):
                ph, pw = comp._picture_patch(op).shape[:2]
            else:
                i = probe(op["file"])
                pw = op.get("size", 0.3) * comp.W
                ph = i["h"] * pw / i["w"]
            cx, cy = comp.picture_center(op["pos"], pw, ph)
            new["pos"] = [cx / comp.W, cy / comp.H]
        new["pos"] = [round(new["pos"][0] + dx, 4), round(new["pos"][1] + dy, 4)]
        return new
    if kind not in ("draw", "blur", "zoom", "crop"):
        raise CutlyError(f"A {kind} edit has no position to move.")
    iv = comp.tl.intervals(op) if "spans" in op else []
    rect = (0, 0, 1, 1) if op.get("screen") else View(comp, iv[0][0] / comp.fps if iv else 0).rect
    ddx, ddy = dx * rect[2], dy * rect[3]
    keys = ["pos"] if op.get("shape") == "label" else ["box", "from", "to", "pos", "center", "focus", "track_box"]
    for k in keys:
        if k in new:
            new[k][0] = round(new[k][0] + ddx, 5)
            new[k][1] = round(new[k][1] + ddy, 5)
    for s in new.get("strokes", []):
        s["points"] = [[round(x + ddx, 5), round(y + ddy, 5)] for x, y in s["points"]]
    return new
