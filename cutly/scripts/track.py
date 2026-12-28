"""Follow an object from a starting box (OpenCV CSRT), with a lost-object check."""
import hashlib, json, os
import numpy as np
import cv2
from media import probe, FrameReader

TRACK_W = 640


def _patch(gray, box):
    x, y, w, h = [int(round(v)) for v in box]
    H, W = gray.shape
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    return cv2.resize(gray[y0:y1, x0:x1], (48, 48)).astype(np.float32)


def _score(a, b):
    if a is None or b is None:
        return 0.0
    if a.std() < 3 or b.std() < 3:  # flat patches: compare brightness instead
        return 1.0 - float(np.abs(a - b).mean()) / 64.0
    return float(cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0])


def _follow(frames, box):
    """frames: iterable of BGR images; the first one contains `box`."""
    it = iter(frames)
    first = next(it)
    tracker = cv2.TrackerCSRT_create()
    tracker.init(first, tuple(int(round(v)) for v in box))
    g0 = cv2.cvtColor(first, cv2.COLOR_BGR2GRAY)
    ref = _patch(g0, box)
    x, y, w, h = [int(round(v)) for v in box]
    template = g0[max(0, y):y + h, max(0, x):x + w]
    recent, last, bad = ref, list(box), 0
    out, lost = [list(box)], [False]
    for img in it:
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        ok, b = tracker.update(img)
        cur = _patch(gray, b) if ok else None
        good = ok and max(_score(cur, recent), _score(cur, ref)) > 0.25
        if not good and template.size and template.shape[0] < gray.shape[0] and template.shape[1] < gray.shape[1]:
            res = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
            _, best, _, loc = cv2.minMaxLoc(res)
            if best > 0.7:  # found it again
                b = (loc[0], loc[1], template.shape[1], template.shape[0])
                tracker = cv2.TrackerCSRT_create()
                tracker.init(img, b)
                cur, good = _patch(gray, b), True
        if good:
            last, recent, bad = [float(v) for v in b], cur, 0
        else:
            bad += 1
        out.append(list(last))
        lost.append(bad > 2)
    return out, lost


def track(path, box, t0, a, b, cache_dir):
    """box = [x,y,w,h] in 0..1 at source time t0. Returns {times, boxes, lost} over [a, b]."""
    info = probe(path)
    if info["kind"] == "image":
        return {"times": [t0], "boxes": [box], "lost": [False]}
    key = hashlib.sha1(json.dumps([path, os.path.getmtime(path), box, t0, a, b]).encode()).hexdigest()[:16]
    cache = os.path.join(cache_dir, f"track_{key}.json")
    if os.path.exists(cache):
        with open(cache) as f:
            return json.load(f)
    W = min(TRACK_W, info["w"]) // 2 * 2
    H = int(round(info["h"] * W / info["w"] / 2)) * 2
    fps = min(info["fps"], 24.0)
    px = [box[0] * W, box[1] * H, box[2] * W, box[3] * H]

    def frames(start, n):
        r = FrameReader(path, start, 1.0, fps, (W, H))
        for i in range(n):
            yield cv2.cvtColor(r.frame(i), cv2.COLOR_RGB2BGR)
        r.close()

    times, boxes, lost = [], [], []
    b = min(b, info["duration"])
    if t0 - a > 0.5 / fps:  # backwards from the start point
        n = int((t0 - a) * fps) + 1
        stack = list(frames(t0 - (n - 1) / fps, n))[::-1]
        bx, lo = _follow(stack, px)
        times = [t0 - i / fps for i in range(n)][1:][::-1]
        boxes, lost = bx[1:][::-1], lo[1:][::-1]
    n = max(1, int((b - t0) * fps) + 1)
    bx, lo = _follow(frames(t0, n), px)
    times += [t0 + i / fps for i in range(n)]
    boxes += bx
    lost += lo
    res = {"times": [round(t, 4) for t in times],
           "boxes": [[round(v / s, 5) for v, s in zip(q, (W, H, W, H))] for q in boxes],
           "lost": lost}
    os.makedirs(cache_dir, exist_ok=True)
    with open(cache, "w") as f:
        json.dump(res, f)
    return res


def box_at(tr, t):
    """Smoothed, interpolated box at source time t."""
    times = np.array(tr["times"])
    boxes = np.array(tr["boxes"])
    step = times[1] - times[0] if len(times) > 1 else 0.04
    samples = [[np.interp(t + k * step, times, boxes[:, i]) for i in range(4)] for k in (-1, 0, 1)]
    return (np.array(samples) * np.array([[0.25], [0.5], [0.25]])).sum(0).tolist()


def lost_ranges(tr):
    out = []
    for t, l in zip(tr["times"], tr["lost"]):
        if l:
            if out and t - out[-1][1] < 0.3:
                out[-1][1] = t
            else:
                out.append([t, t])
    return out


def is_lost(tr, t):
    i = int(np.argmin(np.abs(np.array(tr["times"]) - t)))
    return bool(tr["lost"][i])


def cover_box(tr, t, margin=0.25):
    """For privacy blurs: if t is in (or just after) a lost stretch, a box spanning where the object
    vanished and where it turned up again. Returns None when tracking is fine."""
    times, boxes = tr["times"], tr["boxes"]
    step = times[1] - times[0] if len(times) > 1 else 0.04
    for a, b in lost_ranges(tr):
        if not (a - margin <= t <= b + margin):
            continue
        before = box_at(tr, max(times[0], a - 0.2))
        found = b + step < times[-1]
        after = box_at(tr, min(times[-1], b + margin)) if found else before
        now = box_at(tr, t)
        group = [before, after, now]
        x0, y0 = min(q[0] for q in group), min(q[1] for q in group)
        x1, y1 = max(q[0] + q[2] for q in group), max(q[1] + q[3] for q in group)
        return [x0, y0, x1 - x0, y1 - y0]
    return None
