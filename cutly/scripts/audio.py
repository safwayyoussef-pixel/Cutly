"""Builds the whole soundtrack in one quick audio-only pass."""
import os
from media import probe, run

FMT = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


def _tempo(speed):
    out = []
    while speed < 0.5:
        out.append("atempo=0.5")
        speed /= 0.5
    while speed > 2.0:
        out.append("atempo=2.0")
        speed /= 2.0
    if abs(speed - 1) > 1e-3:
        out.append(f"atempo={speed:.5f}")
    return out


def needs_audio(comp):
    return any(o["type"] == "music" for o in comp.ops) or any(
        probe(comp.sources[s.src]["path"])["audio"] for s in comp.tl.segs)


def build(comp, out_wav):
    tl, fps = comp.tl, comp.fps
    inputs, index, graph, labels = [], {}, [], []
    for n, s in enumerate(tl.segs):
        path = comp.sources[s.src]["path"]
        d = s.frames / fps
        if s.hold or not probe(path)["audio"]:
            graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={d:.5f}[a{n}]")
        else:
            if path not in index:
                index[path] = len(inputs)
                inputs.append(["-i", path])
            chain = [f"atrim=start={s.a:.5f}:end={s.b:.5f}", "asetpts=PTS-STARTPTS"] + _tempo(s.speed) + [
                FMT, "apad", f"atrim=duration={d:.5f}"]
            f = min(0.03, d / 4)  # tiny fades stop clicks at cuts
            chain += [f"afade=t=in:d={f:.3f}", f"afade=t=out:st={d - f:.5f}:d={f:.3f}"]
            graph.append(f"[{index[path]}:a]{','.join(chain)}[a{n}]")
        labels.append(f"[a{n}]")

    if any(s.trans and s.trans[0] != "black" for s in tl.segs):
        cur = labels[0]
        for n in range(1, len(labels)):
            s = tl.segs[n]
            if s.trans and s.trans[0] != "black":
                graph.append(f"{cur}{labels[n]}acrossfade=d={s.trans[1] / fps:.5f}[j{n}]")
            else:
                graph.append(f"{cur}{labels[n]}concat=n=2:v=0:a=1[j{n}]")
            cur = f"[j{n}]"
    else:
        graph.append(f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1[joined]")
        cur = "[joined]"

    total = tl.duration
    for n, op in enumerate(o for o in comp.ops if o["type"] == "volume"):
        iv = comp.intervals[op["id"]]
        if iv:
            when = "+".join(f"between(t,{a / fps:.3f},{b / fps:.3f})" for a, b in iv)
            graph.append(f"{cur}volume=volume={op['factor']}:enable='{when}'[v{n}]")
            cur = f"[v{n}]"

    music = next((o for o in reversed(comp.ops) if o["type"] == "music"), None)
    if music:
        k = len(inputs)
        inputs.append(["-stream_loop", "-1", "-i", music["file"]])
        start = min(music.get("start_s", 0.0), max(0.0, total - 0.5))
        length = total - start
        fade = min(2.0, length / 3)
        graph.append(f"[{k}:a]{FMT},atrim=duration={length:.4f},volume={music.get('volume', 0.3)},"
                     f"afade=t=in:d={min(0.5, fade):.3f},afade=t=out:st={length - fade:.3f}:d={fade:.3f},"
                     f"adelay={int(start * 1000)}:all=1,apad,atrim=duration={total:.5f}[mus]")
        if music.get("duck", True):
            graph.append(f"{cur}asplit=2[voice][key]")
            graph.append("[key]highpass=f=200,lowpass=f=3500[keyf]")  # react mostly to speech range
            graph.append("[mus][keyf]sidechaincompress=threshold=0.02:ratio=10:attack=20:release=450[duck]")
            graph.append("[voice][duck]amix=inputs=2:duration=first:normalize=0[mix]")
        else:
            graph.append(f"{cur}[mus]amix=inputs=2:duration=first:normalize=0[mix]")
        cur = "[mix]"

    fade = next((o for o in reversed(comp.ops) if o["type"] == "fade"), None)
    tail = []
    if fade and fade.get("in"):
        tail.append(f"afade=t=in:d={fade['in']}")
    if fade and fade.get("out"):
        tail.append(f"afade=t=out:st={max(0, total - fade['out']):.3f}:d={fade['out']}")
    tail += ["alimiter=limit=0.95:level=false", "apad", f"atrim=duration={total:.5f}"]
    graph.append(f"{cur}{','.join(tail)}[aout]")

    script = out_wav + ".filter"
    with open(script, "w") as f:
        f.write(";\n".join(graph))
    cmd = ["ffmpeg", "-y", "-v", "error", "-nostdin"]
    for i in inputs:
        cmd += i
    cmd += ["-filter_complex_script", script, "-map", "[aout]", "-ar", "48000", out_wav]
    run(cmd)
