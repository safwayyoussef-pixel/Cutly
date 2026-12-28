#!/usr/bin/env python3
"""Cutly: edit videos and photos through a saved edit list. Originals are never changed.

  init FILE            start a project
  look                 frame sheet of the current edit (with position grid)
  add JSON             add one edit, or a list of edits (see references/edit-list.md)
  set ID JSON          change some fields     move ID DX DY   nudge (0-1 units)
  remove ID | undo | redo | list
  preview --at T       one finished frame     render --out F  (run again if it says NOT FINISHED)
  check FILE           verify the render and make a sheet of every edit
  drawpad --at T       make the finger-drawing page        paste CODE   animate the drawing
"""
import argparse, json, os, sys
from media import CutlyError, probe, seconds, clock
from compose import Composer
from look import sheet, pick_times, describe
import ops as edits
import render


def path_of(args):
    return os.path.abspath(args.project)


def load(args):
    f = os.path.join(path_of(args), "project.json")
    if not os.path.exists(f):
        raise CutlyError(f"No project in {path_of(args)}. Run: cutly.py init FILE")
    with open(f, encoding="utf-8") as fh:
        p = json.load(fh)
    p["dir"] = path_of(args)
    for s in p["sources"].values():
        if not os.path.exists(s["path"]):
            raise CutlyError(f"The original is missing: {s['path']}")
        st = os.stat(s["path"])
        if st.st_size != s["size"] or abs(st.st_mtime - s["mtime"]) > 1:
            print(f"Warning: {os.path.basename(s['path'])} changed since the project started.")
    return p


def save(p):
    tmp = os.path.join(p["dir"], "project.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in p.items() if k != "dir"}, f, indent=1, ensure_ascii=False)
    os.replace(tmp, os.path.join(p["dir"], "project.json"))


def commit(p, new_ops):
    p["history"] = (p["history"] + [p["ops"]])[-100:]
    p["redo"] = []
    p["ops"] = new_ops


def when(comp, op):
    if op["type"] in ("trim", "cut", "join", "transition", "fade", "music", "captions", "crop"):
        return ""
    if op["type"] == "freeze":
        return f" {op['dur']}s hold"
    iv = comp.tl.intervals(op) if ("spans" in op or op.get("freeze")) else []
    if "spans" in op and op["spans"] is None and not op.get("freeze"):
        return " whole video"
    return " " + ", ".join(f"{clock(a / comp.fps)}-{clock(b / comp.fps)}" for a, b in iv) if iv else " (not visible now)"


def summary(op):
    skip = {"id", "type", "spans", "at", "words", "strokes", "track_box"}
    bits = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in op.items() if k not in skip}
    if "words" in op:
        bits["words"] = len(op["words"])
    return json.dumps(bits, ensure_ascii=False)


def report(p, comp, ids):
    """Show the new state and anything that needs a look."""
    for op in p["ops"]:
        if op["id"] in ids:
            if op.get("follow"):
                comp._track(op, op["track_box"])
            print(f"  {op['id']}{when(comp, op)} {summary(op)}")
            x0, y0, x1, y1 = comp.safe
            if comp.H > comp.W * 1.3 and op["type"] == "draw" and op.get("shape") != "label":
                iv = comp.tl.intervals(op)
                if iv:
                    f = iv[0][0]
                    rect = comp.view(op["at"]["src"], f, op["at"]["t"])
                    pts = [op[k][:2] for k in ("box", "from", "to") if k in op]
                    if "box" in op:
                        pts.append([op["box"][0] + op["box"][2], op["box"][1] + op["box"][3]])
                    for q in pts:
                        x, y = (q[0] * comp.W, q[1] * comp.H) if op.get("screen") else comp.to_px(rect, *q)
                        if not (x0 <= x <= x1 and y0 <= y <= y1):
                            print("  Warning: part of this drawing is where app buttons may cover it.")
                            break
            if op.get("freeze"):
                print(f"  The video now pauses there, so later times move by {op['freeze']}s.")
            if op["type"] == "captions" and op.get("estimated"):
                print("  Note: word timing is estimated. Tell the user to check the sync.")
    for w in comp.warnings:
        print("  WARNING", w)
    print(f"Video is now {comp.tl.duration:.2f}s, {comp.W}x{comp.H}." if comp.main["kind"] != "image"
          else f"Photo {comp.W}x{comp.H}.")


def cmd_init(args):
    d = path_of(args)
    if os.path.exists(os.path.join(d, "project.json")) and not args.force:
        raise CutlyError(f"A project already exists in {d}. Keep using it, or add --force to start over.")
    src = os.path.abspath(args.file)
    info = probe(src)
    if not info["video"]:
        raise CutlyError("That file has no picture.")
    os.makedirs(d, exist_ok=True)
    st = os.stat(src)
    fps = 30.0 if info["kind"] == "image" else round(min(info["fps"], 30.0), 3)
    p = {"version": 1, "dir": d, "fps": fps, "full": args.full, "next_id": 1, "ops": [], "history": [], "redo": [],
         "sources": {"main": {"path": src, "size": st.st_size, "mtime": st.st_mtime}}}
    save(p)
    print("Project ready:", d)
    print(describe(src))
    if max(info["w"], info["h"]) > 1920 and info["kind"] != "image" and not args.full:
        print("Large video: output is limited to 1920 on the long side (use --full to keep size).")


def cmd_look(args):
    p = load(args)
    comp = Composer(p, still=False)
    out = args.out or os.path.join(p["dir"], "look.png")
    if comp.main["kind"] == "image":
        comp.still = True
        frames = [("photo", comp.frame(0))]
    else:
        if args.times:
            ts = [seconds(x) for x in args.times.split(",")]
        else:
            ts = pick_times(comp.tl.duration, args.count, seconds(args.a), seconds(args.b))
        frames = [(clock(t), comp.frame(int(round(t * comp.fps)))) for t in ts]
    comp.close()
    print(f"{comp.W}x{comp.H}, {comp.tl.duration:.2f}s. Grid numbers are x (across) and y (down), 0-1.")
    print("Sheet:", sheet(frames, out))


def cmd_add(args):
    p = load(args)
    raw = open(args.json[1:], encoding="utf-8").read() if args.json.startswith("@") else args.json
    try:
        reqs = json.loads(raw)
    except json.JSONDecodeError as e:
        raise CutlyError(f"That isn't valid JSON: {e}")
    reqs = reqs if isinstance(reqs, list) else [reqs]
    new_ops, ids = list(p["ops"]), []
    for req in reqs:
        comp = Composer(dict(p, ops=new_ops))
        op = edits.build(req, comp, p)
        op["id"] = f"{op['type']}{p['next_id']}"
        p["next_id"] += 1
        new_ops.append(op)
        ids.append(op["id"])
    comp = Composer(dict(p, ops=new_ops))
    for op in new_ops:  # fail now, not halfway through a render
        if op["id"] in ids:
            iv = comp.intervals.get(op["id"]) or [(0, 1)]
            comp.frame((iv[0][0] + iv[0][1]) // 2)
    commit(p, new_ops)
    save(p)
    print("Added:")
    report(p, comp, ids)
    comp.close()


def find(p, ident):
    for i, op in enumerate(p["ops"]):
        if op["id"] == ident:
            return i
    raise CutlyError(f"No edit called '{ident}'. Run: cutly.py list")


def cmd_change(args):
    p = load(args)
    i = find(p, args.id)
    comp = Composer(p)
    if args.cmd == "set":
        new = edits.patch(p["ops"][i], json.loads(args.json), comp, p)
    else:
        new = edits.move(p["ops"][i], args.dx, args.dy, comp)
    new_ops = p["ops"][:i] + [new] + p["ops"][i + 1:]
    comp = Composer(dict(p, ops=new_ops))
    iv = comp.intervals.get(new["id"]) or [(0, 1)]
    comp.frame((iv[0][0] + iv[0][1]) // 2)
    commit(p, new_ops)
    save(p)
    print("Changed:")
    report(p, comp, [new["id"]])
    comp.close()


def cmd_remove(args):
    p = load(args)
    i = find(p, args.id)
    commit(p, p["ops"][:i] + p["ops"][i + 1:])
    save(p)
    print("Removed", args.id)


def cmd_undo(args):
    p = load(args)
    a, b = ("history", "redo") if args.cmd == "undo" else ("redo", "history")
    if not p[a]:
        raise CutlyError(f"Nothing to {args.cmd}.")
    p[b].append(p["ops"])
    p["ops"] = p[a].pop()
    save(p)
    print(f"{args.cmd.title()} done.")
    cmd_list(args)


def cmd_list(args):
    p = load(args)
    comp = Composer(p)
    print(f"{comp.W}x{comp.H}, {comp.tl.duration:.2f}s, {len(p['ops'])} edit(s)")
    for op in p["ops"]:
        print(f"  {op['id']}{when(comp, op)} {summary(op)}")


def cmd_preview(args):
    p = load(args)
    comp = Composer(p)
    t = seconds(args.at, comp.tl.duration)
    if comp.main["kind"] == "image":
        comp.still, t = True, 0
    frame = comp.frame(int(round(t * comp.fps)))
    comp.close()
    out = args.out or os.path.join(p["dir"], "preview.png")
    if args.grid:
        sheet([(clock(t), frame)], out)
    else:
        from PIL import Image
        Image.fromarray(frame).save(out)
    for w in comp.warnings:
        print("WARNING", w)
    print("Preview:", out)


def cmd_render(args):
    p = load(args)
    photo = probe(p["sources"]["main"]["path"])["kind"] == "image"
    ext = os.path.splitext(args.out)[1].lower()
    if photo and ext in (".png", ".jpg", ".jpeg", ".webp"):
        comp = Composer(p, still=True)
        render.render_still(comp, args.out)
        print("Done:", args.out)
        return
    if not photo and ext not in (".mp4", ".mov", ".gif"):
        raise CutlyError("A video needs an output ending in .mp4, .mov or .gif.")
    comp = Composer(p, photo_seconds=args.seconds)
    mp4 = args.out if ext != ".gif" else os.path.join(p["dir"], "for_gif.mp4")
    try:
        made, total = render.render_video(comp, mp4, args.budget)
    except render.NotFinished as e:
        print(f"NOT FINISHED: {e.done}/{e.total} pieces ready. Run the same command again.")
        sys.exit(3)
    if ext == ".gif":
        render.make_gif(mp4, args.out)
    for w in comp.warnings:
        print("WARNING", w)
    print(f"Done: {args.out} ({made} piece(s) rendered, {total - made} reused). Now run: cutly.py check {args.out}")


def cmd_check(args):
    p = load(args)
    photo = probe(p["sources"]["main"]["path"])["kind"] == "image"
    info = probe(args.file)
    comp = Composer(p, still=photo and info["kind"] == "image",
                    photo_seconds=info["duration"] if photo and info["duration"] else 5.0)
    if args.file.lower().endswith(".gif"):
        print(f"GIF {info['w']}x{info['h']}, {info['duration']:.2f}s")
        bad, notes = [], []
    else:
        bad, notes = render.verify(comp, args.file)
    fps = comp.fps
    marks = []
    for op in comp.ops:
        for a, b in comp.intervals.get(op["id"], [])[:2]:
            if op["type"] != "volume":
                marks.append(((a + b) // 2, op["id"]))
                if op.get("follow") or op["type"] == "blur":
                    marks += [(a + (b - a) // 8, op["id"]), (b - 2 - (b - a) // 8, op["id"])]
        if op["type"] == "freeze":
            marks += [(s.f0 + s.frames // 2, op["id"]) for s in comp.tl.segs if getattr(s, "owner", None) == op["id"]]
    for op in comp.ops:
        iv = comp.intervals.get(op["id"])
        if not iv or not (op["type"] == "blur" or op.get("follow")):
            continue
        a, b = iv[0][0], iv[-1][1]
        if op["type"] == "blur":  # privacy: sample many moments
            marks += [(a + int((b - a - 1) * k / 6), op["id"]) for k in range(7)]
        if op.get("follow"):
            import track
            for x, y in track.lost_ranges(comp._track(op, op["track_box"])):
                for u, v in comp.tl.span_intervals([{"src": op["at"]["src"], "a": x, "b": y + 0.05}]):
                    marks.append(((u + v) // 2, op["id"] + " LOST"))
    for s in comp.tl.segs[1:]:
        if not getattr(s, "real_cut", False):
            continue
        marks.append((s.f0 + (s.trans[1] // 2 if s.trans else 1), "join/cut"))
    for c in comp.chunks[:: max(1, len(comp.chunks) // 3)][:3]:
        w = c["words"][len(c["words"]) // 2]
        marks.append((int((w["a"] + w["b"]) / 2 * fps), "captions"))
    if not marks:
        marks = [(int(comp.tl.total * k / 4), "frame") for k in (1, 2, 3)]
    marks = sorted(set((max(0, min(comp.tl.total - 1, f)), n) for f, n in marks))
    if len(marks) > 24:  # keep every LOST frame, thin out the rest
        keep = [m for m in marks if "LOST" in m[1]]
        rest = [m for m in marks if "LOST" not in m[1]]
        n = max(8, 24 - len(keep))
        marks = sorted(keep + [rest[int(i * (len(rest) - 1) / (n - 1))] for i in range(n)])
    size = (info["w"], info["h"])
    from media import grab
    frames = [(f"{clock(f / fps)} {name}", grab(args.file, f / fps + 0.001, size)) for f, name in marks]
    out = os.path.join(p["dir"], "check.png")
    sheet(frames, out)
    for n in notes:
        print(" ", n)
    for w in comp.warnings:
        print("  WARNING", w)
    print("PROBLEMS: " + "; ".join(bad) if bad else "Automatic checks passed.")
    print("Now LOOK at this sheet:", out)
    sys.exit(1 if bad else 0)


def cmd_drawpad(args):
    import drawpad
    p = load(args)
    print("Draw Pad:", drawpad.make(p, args.at, args.out))


def cmd_paste(args):
    import drawpad
    p = load(args)
    req = drawpad.decode(p, args.code, freeze=not (args.no_freeze or args.follow), follow=args.follow, dur=args.dur)
    args.json = json.dumps(req)
    cmd_add(args)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", "-p", default=os.environ.get("CUTLY_PROJECT", "cutly_project"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    def cmd(name, fn):
        s = sub.add_parser(name)
        s.set_defaults(fn=fn)
        s.add_argument("--project", "-p", default=argparse.SUPPRESS)
        return s

    s = cmd("init", cmd_init); s.add_argument("file"); s.add_argument("--force", action="store_true"); s.add_argument("--full", action="store_true")
    s = cmd("look", cmd_look); s.add_argument("--count", type=int, default=12); s.add_argument("--from", dest="a"); s.add_argument("--to", dest="b"); s.add_argument("--times"); s.add_argument("--out")
    s = cmd("add", cmd_add); s.add_argument("json")
    s = cmd("set", cmd_change); s.add_argument("id"); s.add_argument("json")
    s = cmd("move", cmd_change); s.add_argument("id"); s.add_argument("dx", type=float); s.add_argument("dy", type=float)
    s = cmd("remove", cmd_remove); s.add_argument("id")
    cmd("undo", cmd_undo); cmd("redo", cmd_undo); cmd("list", cmd_list)
    s = cmd("preview", cmd_preview); s.add_argument("--at", default="0"); s.add_argument("--out"); s.add_argument("--grid", action="store_true")
    s = cmd("render", cmd_render); s.add_argument("--out", required=True); s.add_argument("--budget", type=float, default=150); s.add_argument("--seconds", type=float, default=5)
    s = cmd("check", cmd_check); s.add_argument("file")
    s = cmd("drawpad", cmd_drawpad); s.add_argument("--at", default="0"); s.add_argument("--out")
    s = cmd("paste", cmd_paste); s.add_argument("code"); s.add_argument("--no-freeze", action="store_true"); s.add_argument("--follow", action="store_true"); s.add_argument("--dur", type=float)
    args = ap.parse_args()
    try:
        args.fn(args)
    except CutlyError as e:
        sys.exit(f"ERROR: {e}")


if __name__ == "__main__":
    main()
