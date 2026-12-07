"""artsim trace -> WaveDrom JSON. Deterministic: the same trace always gives byte-identical output.

This is the ONLY way timing diagrams of modelled behaviour are made. The model player draws its Signals section
from this output (embedded in every trace as trace["wave"]), and `artifacts wave` writes the same object to a
.wave.json view, so the player, the file and the model agree by construction. Never hand-write a waveform for
behaviour a model covers.

Lanes: a clock row, then every probed signal in probe order (1-bit as 0/1, buses as data boxes formatted like the
player), signals named `sub.net` grouped under `sub`, and a `pipeline` group with one row per stage showing which
beat occupies it. Values probed with token= are coloured by beat (WaveDrom colours 3-9, stable per token).

    python3 trace2wave.py trace.json [--from N] [--to M] [--signals a,b,c] [--no-stages] > out.wave.json
"""
from __future__ import annotations

import hashlib
import json
import sys

GENERATOR = "trace2wave/1"


def fmt(value, width: int, kind: str) -> str:
    """Same formatting as the player's fmt()."""
    if value is None:
        return "–"
    if isinstance(value, bool):
        return str(int(value))
    if not isinstance(value, int):
        return str(value)
    w = width or 32
    if kind == "dec":
        return str(value)
    if kind == "signed":
        m = 1 << w
        return str(value - m if value >= m // 2 else value)
    if kind == "bin":
        return str(value) if w == 1 else format(value & ((1 << w) - 1), f"0{w}b")
    if kind == "enum":
        return str(value)
    return hex(value)


def token_colour(tok) -> str:
    """Stable WaveDrom data colour '3'..'9' for a beat id (never Python's randomised hash())."""
    if isinstance(tok, bool):
        tok = int(tok)
    if isinstance(tok, int):
        return str(3 + tok % 7)
    h = int(hashlib.sha1(str(tok).encode()).hexdigest()[:8], 16)
    return str(3 + h % 7)


def bit_lane(vals) -> str:
    out, prev = [], object()
    for v in vals:
        c = "x" if v is None else ("1" if v else "0")
        out.append("." if c == prev else c)
        prev = c
    return "".join(out)


def bus_lane(vals, toks, width, kind):
    wave, data, prev = [], [], object()
    for v, t in zip(vals, toks):
        key = (repr(v), repr(t))
        if key == prev:
            wave.append(".")
            continue
        prev = key
        if v is None:
            wave.append("x")
        else:
            wave.append(token_colour(t) if t is not None else "=")
            data.append(fmt(v, width, kind))
    return "".join(wave), data


def wavedrom(trace: dict, start: int = 0, end: int | None = None, signals=None, stages: bool = True,
             source: dict | None = None) -> dict:
    frames = trace.get("frames", [])
    end = len(frames) if end is None else min(end, len(frames))
    start = max(0, min(start, end))
    fr = frames[start:end]
    # values hold from their last probe (as in the player)
    last: dict = {}
    for f in frames[:start]:
        last.update(f.get("v", {}))
    sigs = [s for s in trace.get("signals", []) if signals is None or s["name"] in signals]
    held = []
    for f in fr:
        last.update(f.get("v", {}))
        held.append(dict(last))
    groups: dict[str, list] = {}
    top: list = []
    for s in sigs:
        name, w, kind = s["name"], s.get("width") or 1, s.get("fmt") or "hex"
        vals = [h.get(name) for h in held]
        if w == 1 and all(v is None or isinstance(v, (bool, int)) and v in (0, 1) for v in vals):
            lane = {"name": name.split(".")[-1], "wave": bit_lane(vals)}
        else:
            toks = [f.get("t", {}).get(name) for f in fr]
            wv, data = bus_lane(vals, toks, w, kind)
            lane = {"name": name.split(".")[-1], "wave": wv, "data": data}
        if "." in name:
            groups.setdefault(name.rsplit(".", 1)[0], []).append(lane)
        else:
            top.append(lane)
    signal: list = [{"name": "clk", "wave": "p" + "." * (len(fr) - 1) if fr else ""}]
    signal += top
    for g, lanes in groups.items():
        signal.append([g, *lanes])
    if stages and trace.get("stages"):
        rows = ["pipeline"]
        for st in trace["stages"]:
            occ = [f.get("s", {}).get(st) for f in fr]
            wv, data, prev = [], [], object()
            for o in occ:
                key = repr(o)
                if key == prev:
                    wv.append(".")
                    continue
                prev = key
                if o is None:
                    wv.append("z")
                else:
                    wv.append(token_colour(o["id"]))
                    data.append(str(o.get("label", o["id"])))
            rows.append({"name": st, "wave": "".join(wv), "data": data})
        signal.append(rows)
    meta = trace.get("meta", {})
    params = meta.get("params", {})
    prov = {"generator": GENERATOR, "model": meta.get("name"), "params": params, "cycles": [start, end],
            "trace_cycles": len(frames)}
    if source:
        prov.update(source)
    return {
        "signal": signal,
        "head": {"text": f"{meta.get('name', 'model')}: cycles {start}–{end - 1}", "tick": start},
        "foot": {"text": "generated from the model by trace2wave; " +
                 ", ".join(f"{k}={v}" for k, v in sorted(params.items()))[:160]},
        "config": {"hscale": 1 if len(fr) > 40 else 2},
        "artsim": prov,
    }


def dumps(w: dict) -> str:
    """Canonical text (sorted keys inside artsim only would change WaveDrom key order; keep insertion order)."""
    return json.dumps(w, indent=1, ensure_ascii=False) + "\n"


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("trace")
    ap.add_argument("--from", dest="start", type=int, default=0)
    ap.add_argument("--to", dest="end", type=int)
    ap.add_argument("--signals")
    ap.add_argument("--no-stages", action="store_true")
    a = ap.parse_args(argv)
    t = json.load(open(a.trace))
    t = t.get("trace", t)
    sys.stdout.write(dumps(wavedrom(t, a.start, a.end, a.signals.split(",") if a.signals else None, not a.no_stages)))


if __name__ == "__main__":
    main()
