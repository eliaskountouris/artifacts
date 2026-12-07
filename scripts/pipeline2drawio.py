#!/usr/bin/env python3
"""Hardware pipeline spec (YAML/JSON) -> editable draw.io diagram.

    pipeline2drawio.py spec.pipe.yaml -o pipeline.drawio

Spec:
    title: INT8 MAC engine
    subtitle: 4 lanes · 150 MHz            # optional
    regs: true                             # pipeline-register bars between stages
    stages:
      - name: FETCH
        latency: 2                         # optional; default = max block latency (min 1)
        blocks:
          - {id: wbram, name: "weight BRAM", kind: mem, latency: 2, note: "RAMB36 x2"}
    signals:
      - {from: wbram, to: dsp, label: wgt, width: 32}
      - {from: acc, to: dsp, kind: feedback, label: psum}   # backwards edges are routed under the stages

Block kinds are the draw.io builder kinds (logic dsp mem ctrl fifo io bus reg ext mux op).
Signals reference blocks by id or name. Same-stage signals are short vertical arrows.
The result opens in the draw.io editor inside sketch, so you can drag things around afterwards.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from drawio import Diagram  # noqa: E402

STAGE_W, BLOCK_W, BLOCK_H, GAP, BLOCK_GAP, HEADER = 200, 150, 56, 70, 28, 52


def load(path):
    text = Path(path).read_text()
    if str(path).endswith(".json"):
        return json.loads(text)
    import yaml
    return yaml.safe_load(text)


def build(spec: dict) -> Diagram:
    stages = spec["stages"]
    d = Diagram(spec.get("title", "pipeline"))
    top = 0
    if spec.get("title"):
        d.text("title", f"<b style='font-size:20px'>{spec['title']}</b>", 0, 0, 900, 30)
        top = 34
        if spec.get("subtitle"):
            d.text("subtitle", spec["subtitle"], 0, 30, 900, 22, style="fontColor=#555555;")
            top = 58
    nmax = max(len(s.get("blocks") or []) for s in stages) or 1
    body_h = nmax * BLOCK_H + (nmax - 1) * BLOCK_GAP
    stage_h = HEADER + body_h + 40
    blocks, cycle = {}, 0
    for si, st in enumerate(stages):
        x = si * (STAGE_W + GAP)
        bl = st.get("blocks") or []
        lat = st.get("latency")
        lat = max([int(b.get("latency", 1)) for b in bl] or [1]) if lat is None else int(lat)
        c0, c1 = cycle, cycle + max(lat, 1) - 1
        cycle += lat
        cyc = "comb." if lat == 0 else (f"cycle {c0}" if c0 == c1 else f"cycles {c0}–{c1}")
        gid = f"stage{si}"
        label = f"{st.get('name', f'S{si}')}<br><span style='font-weight:normal;font-size:11px;color:#64748b'>{cyc}</span>"
        d.group(gid, label, x, top, STAGE_W, stage_h, style="startSize=44;")
        n = len(bl)
        y0 = HEADER + (body_h - (n * BLOCK_H + max(n - 1, 0) * BLOCK_GAP)) / 2
        for bi, b in enumerate(bl):
            bid = str(b.get("id") or b["name"])
            ay = top + y0 + bi * (BLOCK_H + BLOCK_GAP)
            sub = " · ".join(x for x in [f"{b['latency']}cyc" if b.get("latency") is not None else "", b.get("note", "")] if x)
            lab = b.get("name", bid) + (f"<br><span style='font-size:10px;color:#555'>{sub}</span>" if sub else "")
            d.box(bid, lab, (STAGE_W - BLOCK_W) / 2, y0 + bi * (BLOCK_H + BLOCK_GAP), BLOCK_W, BLOCK_H,
                  kind=b.get("kind", "logic"), parent=gid)
            blocks[bid] = (si, bid, ay)
            blocks.setdefault(b.get("name"), (si, bid, ay))
        if spec.get("regs", True) and si < len(stages) - 1:
            d.box(f"reg{si}", "", x + STAGE_W + GAP / 2 - 5, top + 12, 10, stage_h - 24, kind="reg",
                  style="fillColor=#cbd5e1;")
    fb_y = top + stage_h + 24
    nfb = 0
    sigs = spec.get("signals") or []
    # spread forward edges along each block's left (in) / right (out) edge, ordered by the far end's height
    fwd = [(k, blocks[str(x["from"])], blocks[str(x["to"])]) for k, x in enumerate(sigs)
           if x.get("kind") != "feedback" and str(x["from"]) in blocks and str(x["to"]) in blocks
           and blocks[str(x["to"])][0] > blocks[str(x["from"])][0]]
    port_in, port_out = {}, {}
    for side, idx, far in ((port_in, 2, 1), (port_out, 1, 2)):
        groups = {}
        for k, a, b in fwd:
            groups.setdefault((a, b)[idx - 1][1], []).append((k, (a, b)[far - 1][2]))
        for bid, lst in groups.items():
            lst.sort(key=lambda t: t[1])
            for j, (k, _) in enumerate(lst):
                side[k] = 0.15 + 0.55 * (j + 1) / (len(lst) + 1)
    for k, s in enumerate(sigs):
        a, b = blocks.get(str(s["from"])), blocks.get(str(s["to"]))
        if not a or not b:
            raise ValueError(f"unknown block in signal {s}")
        label = s.get("label", "")
        if s.get("width"):
            label = f"{label} [{s['width']}]" if label else f"[{s['width']}]"
        if s.get("kind") == "feedback" or b[0] < a[0]:
            y = fb_y + nfb * 22
            nfb += 1
            xa = a[0] * (STAGE_W + GAP) + STAGE_W + 14 + 6 * nfb
            xb = b[0] * (STAGE_W + GAP) - 14 - 6 * nfb
            ya, yb = a[2] + 0.85 * BLOCK_H, b[2] + 0.85 * BLOCK_H
            d.edge(a[1], b[1], label, kind="feedback", exit=(1, 0.85), entry=(0, 0.85),
                   points=[(xa, ya), (xa, y), (xb, y), (xb, yb)], cid=f"sig{k}")
        elif b[0] == a[0]:
            down = b[2] > a[2]   # same stage: straight vertical arrow in the right direction
            d.edge(a[1], b[1], label, kind=s.get("kind", "ctrl"), exit=(0.5, 1 if down else 0),
                   entry=(0.5, 0 if down else 1), cid=f"sig{k}")
        else:
            d.edge(a[1], b[1], label, kind=s.get("kind", "data"), exit=(1, port_out.get(k, 0.5)),
                   entry=(0, port_in.get(k, 0.5)), cid=f"sig{k}",
                   label_pos=0.65)   # near the target: labels of edges sharing a gap don't collide
    d.text("latency", f"<b>total latency: {cycle} cycles</b>", 0, fb_y + nfb * 22 + 16, 300, 24)
    return d


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("spec")
    ap.add_argument("-o", "--out", required=True)
    a = ap.parse_args(argv)
    build(load(a.spec)).save(a.out)
    print(a.out)


if __name__ == "__main__":
    main()
