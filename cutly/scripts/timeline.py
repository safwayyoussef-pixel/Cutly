"""Turns the edit list into segments, and converts between edit time and source time.

All stored times are SOURCE times, so removing or undoing one edit never shifts the others.
"""
from media import probe


class Segment:
    def __init__(self, src, a, b, speed=1.0, hold=False, frames=None):
        self.src, self.a, self.b, self.speed, self.hold = src, a, b, speed, hold
        self.frames = frames
        self.f0 = 0
        self.trans = None  # (style, n_frames): how this segment enters

    def copy(self, a=None, b=None, speed=None):
        return Segment(self.src, self.a if a is None else a, self.b if b is None else b,
                       self.speed if speed is None else speed)


def _apply_spans(segs, spans, fn):
    """Split segments at span borders; fn(piece, inside) returns a piece or None."""
    out = []
    for s in segs:
        marks = {s.a, s.b}
        for sp in spans:
            if sp["src"] == s.src:
                marks.update(t for t in (sp["a"], sp["b"]) if s.a < t < s.b)
        marks = sorted(marks)
        for a, b in zip(marks, marks[1:]):
            mid = (a + b) / 2
            inside = any(sp["src"] == s.src and sp["a"] <= mid < sp["b"] for sp in spans)
            piece = fn(s.copy(a, b), inside)
            if piece is not None:
                out.append(piece)
    return out


def _split_at(segs, src, t):
    """Index where an insert at source time t belongs (splitting a segment if needed)."""
    for i, s in enumerate(segs):
        if s.src != src or s.hold:
            continue
        if abs(t - s.a) < 0.02:
            return i
        if s.a < t < s.b - 0.02:
            segs[i:i + 1] = [s.copy(s.a, t), s.copy(t, s.b)]
            return i + 1
        if abs(t - s.b) <= 0.02 or (i == len(segs) - 1 and t >= s.b):
            return i + 1
    return len(segs)


class Timeline:
    def __init__(self, sources, ops, fps, seconds_for_photo=5.0):
        self.fps, self.sources = fps, sources
        main = sources["main"]
        info = probe(main["path"])
        if info["kind"] == "image":
            segs = [Segment("main", 0.0, 0.0, hold=True, frames=max(1, round(seconds_for_photo * fps)))]
        else:
            segs = [Segment("main", 0.0, info["duration"])]
        for op in ops:
            t = op["type"]
            if t == "join":
                j = probe(sources[op["source"]]["path"])
                if j["kind"] == "image":
                    new = Segment(op["source"], 0.0, 0.0, hold=True, frames=round(op.get("dur", 3) * fps))
                else:
                    new = Segment(op["source"], 0.0, j["duration"])
                where = op.get("where", "end")
                i = 0 if where == "start" else len(segs) if where == "end" else _split_at(segs, where["src"], where["t"])
                segs.insert(i, new)
            elif t in ("trim", "cut"):
                segs = self._keep_holds(segs, op["spans"], t == "trim")
            elif t == "speed":
                def change(p, inside, f=op["factor"]):
                    if inside:
                        p.speed = f
                    return p
                segs = [y for s in segs for y in ([s] if s.hold else _apply_spans([s], op["spans"], change))]
        # freeze frames (standalone or attached to a drawing)
        for op in ops:
            fr = None
            if op["type"] == "freeze":
                fr = (op["at"], op["dur"])
            elif op.get("freeze"):
                fr = (op["at"], op["freeze"])
            if fr:
                at, dur = fr
                h = Segment(at["src"], at["t"], at["t"], hold=True, frames=max(1, round(dur * fps)))
                h.owner = op["id"]
                i = _split_at(segs, at["src"], at["t"])
                while i < len(segs) and segs[i].hold and segs[i].src == at["src"] and segs[i].a == at["t"]:
                    i += 1
                segs.insert(i, h)
        for s in segs:
            if not s.hold:
                s.frames = max(0, round((s.b - s.a) / s.speed * fps))
        self.segs = [s for s in segs if s.frames > 0]
        if not self.segs:
            from media import CutlyError
            raise CutlyError("These edits would leave nothing in the video.")
        transitions = [o for o in ops if o["type"] == "transition"]
        f, boundary, last_video = 0, 0, None
        for i, s in enumerate(self.segs):
            freeze = hasattr(s, "owner")
            # A "boundary" is a real cut or join. Speed changes and freezes are not.
            if i and not freeze and last_video is not None:
                jumped = s.src != last_video.src or s.hold or abs(s.a - last_video.b) > 0.05
                if jumped:
                    boundary += 1
                    s.real_cut = True
                    prev = self.segs[i - 1]
                    for tr in transitions:  # later ones win, so each cut can have its own style
                        at = tr.get("at", "all")
                        if at == "all" or boundary in at:
                            n = min(round(tr["dur"] * fps), prev.frames // 2, s.frames // 2)
                            if n > 1:
                                s.trans = (tr["style"], n)
                    if s.trans and s.trans[0] != "black":
                        f -= s.trans[1]
            if not freeze:
                last_video = s
            s.f0 = f
            f += s.frames
        self.total = f

    @staticmethod
    def _keep_holds(segs, spans, keep):
        """trim/cut when photo clips are present: photos survive, video pieces are filtered."""
        out = []
        for s in segs:
            if s.hold:
                out.append(s)
            else:
                out += _apply_spans([s], spans, lambda p, inside: p if inside == keep else None)
        return out

    @property
    def duration(self):
        return self.total / self.fps

    def at(self, f):
        """Segments showing at output frame f, oldest first: [(index, segment, local frame)]."""
        f = max(0, min(self.total - 1, f))
        return [(i, s, f - s.f0) for i, s in enumerate(self.segs) if s.f0 <= f < s.f0 + s.frames]

    def src_time(self, seg, local):
        return seg.a if seg.hold else seg.a + local * seg.speed / self.fps

    def out_to_src(self, t):
        i, s, local = self.at(int(round(t * self.fps)))[-1]
        return {"src": s.src, "t": round(self.src_time(s, local), 4)}

    def range_to_spans(self, a, b):
        """Edit-time range -> source spans."""
        fa, fb = a * self.fps, b * self.fps
        spans = []
        for s in self.segs:
            lo, hi = max(fa, s.f0), min(fb, s.f0 + s.frames)
            if hi - lo < 0.5:
                continue
            if s.hold:
                sa, sb = s.a, s.a + 0.001
            else:
                sa = s.a + (lo - s.f0) * s.speed / self.fps
                sb = s.a + (hi - s.f0) * s.speed / self.fps
                if hi >= s.f0 + s.frames - 0.5:
                    sb = s.b
            sa, sb = round(sa, 4), round(sb, 4)
            if spans and spans[-1]["src"] == s.src and abs(spans[-1]["b"] - sa) < 0.05:
                spans[-1]["b"] = sb
            else:
                spans.append({"src": s.src, "a": sa, "b": sb})
        return spans

    def span_intervals(self, spans):
        """Source spans -> merged output frame intervals [(f0, f1)]. None means the whole video."""
        if spans is None:
            return [(0, self.total)]
        found = []
        for s in self.segs:
            for sp in spans:
                if sp["src"] != s.src:
                    continue
                if s.hold:
                    if sp["a"] - 1e-3 <= s.a < sp["b"]:
                        found.append((s.f0, s.f0 + s.frames))
                    continue
                lo, hi = max(sp["a"], s.a), min(sp["b"], s.b)
                if hi - lo > 1e-3:
                    f0 = s.f0 + round((lo - s.a) / s.speed * self.fps)
                    f1 = s.f0 + min(s.frames, round((hi - s.a) / s.speed * self.fps))
                    if f1 > f0:
                        found.append((f0, f1))
        merged = []
        for a, b in sorted(found):
            if merged and a <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        return [tuple(m) for m in merged]

    def intervals(self, op):
        if op.get("freeze"):
            return [(s.f0, s.f0 + s.frames) for s in self.segs if getattr(s, "owner", None) == op["id"]]
        return self.span_intervals(op.get("spans"))
