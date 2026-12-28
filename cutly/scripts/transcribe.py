#!/usr/bin/env python3
"""Speech to words with faster-whisper (free, runs locally). Never guesses words if it can't run.

  python3 transcribe.py video.mp4 --out words.json [--model base] [--language en] [--budget 150]
"""
import argparse, json, os, subprocess, sys, tempfile, time
from media import CutlyError, probe, run
from captions import speech_intervals

HELP = """
SPEECH-TO-TEXT IS NOT AVAILABLE HERE. Do not make up words. Tell the user to either:
  A) send the words (plain text) or an .srt file, or
  B) turn on Settings > Capabilities > Allow network egress (Team/Enterprise: an organization
     owner does this) and allow these sites, then ask again:
     {sites}
"""


def fail(reason, sites):
    print("Reason:", reason)
    print(HELP.format(sites=sites))
    sys.exit(2)


def load(model):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        try:
            p = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--retries", "1", "--timeout", "10",
                                "--break-system-packages", "faster-whisper"], capture_output=True, text=True, timeout=120)
            ok = p.returncode == 0
        except subprocess.TimeoutExpired:
            ok = False
        if not ok:
            fail("faster-whisper could not be installed.",
                 "pypi.org, files.pythonhosted.org, huggingface.co, *.hf.co")
        from faster_whisper import WhisperModel
    try:
        return WhisperModel(model, device="cpu", compute_type="int8")
    except Exception as e:
        fail(f"the speech model could not be loaded ({type(e).__name__}).", "huggingface.co, *.hf.co")


def cut_points(path, duration, size=45.0):
    """Split long audio in pauses, so words aren't cut in half."""
    speech = speech_intervals(path)
    gaps = [(a[1] + b[0]) / 2 for a, b in zip(speech, speech[1:])]
    points = [0.0]
    while duration - points[-1] > size * 1.3:
        want = points[-1] + size
        near = [g for g in gaps if abs(g - want) < 12]
        points.append(min(near, key=lambda g: abs(g - want)) if near else want)
    return points + [duration]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--out", default="words.json")
    ap.add_argument("--model", default="base", help="name (tiny, base, small) or a local model folder")
    ap.add_argument("--language")
    ap.add_argument("--budget", type=float, default=150)
    a = ap.parse_args()
    info = probe(a.file)
    if not info["audio"]:
        raise CutlyError("This file has no sound, so there is nothing to transcribe.")
    start = time.time()
    model = load(a.model)
    cache = a.out + ".parts.json"
    stamp = [os.path.abspath(a.file), os.path.getmtime(a.file), a.model, a.language]
    state = {"stamp": stamp, "parts": {}}
    if os.path.exists(cache):
        with open(cache) as f:
            old = json.load(f)
        if old.get("stamp") == stamp:
            state = old
    pts = cut_points(a.file, info["duration"])
    slowest = 0.0
    for n, (s, e) in enumerate(zip(pts, pts[1:])):
        if str(n) in state["parts"]:
            continue
        if slowest and time.time() - start + slowest * 1.2 > a.budget:
            print(f"NOT FINISHED: {len(state['parts'])}/{len(pts) - 1} parts. Run the same command again.")
            sys.exit(3)
        t = time.time()
        with tempfile.TemporaryDirectory() as tmp:
            wav = os.path.join(tmp, "a.wav")
            run(["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{s}", "-t", f"{e - s}", "-i", a.file,
                 "-vn", "-ac", "1", "-ar", "16000", wav])
            segments, _ = model.transcribe(wav, language=a.language, word_timestamps=True, vad_filter=True)
            words = []
            for seg in segments:
                for w in seg.words or []:
                    text = w.word.strip()
                    if text:
                        words.append({"w": text, "a": round(s + w.start, 3), "b": round(s + w.end, 3)})
        state["parts"][str(n)] = words
        with open(cache, "w") as f:
            json.dump(state, f)
        slowest = max(slowest, time.time() - t)
    words = [w for n in range(len(pts) - 1) for w in state["parts"][str(n)]]
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump({"words": words}, f, ensure_ascii=False)
    os.remove(cache)
    if not words:
        print("No speech was found. Do not invent captions.")
    else:
        print(f"{len(words)} words written to {a.out}. Read them and fix obvious mistakes with the user:")
        print(" ".join(w["w"] for w in words)[:1500])


if __name__ == "__main__":
    try:
        main()
    except CutlyError as e:
        sys.exit(f"ERROR: {e}")
