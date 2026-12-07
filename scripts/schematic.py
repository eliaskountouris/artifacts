"""Detailed hardware schematics: registers, muxes, operators, memories, FSMs, instances, wired with bit widths.

One format, two sources:
  * `artifacts rtl` extracts it from slang-elaborated SystemVerilog (scripts/rtl.py), one schematic per module;
  * a model can declare it (no RTL yet), so its diagram shows real structure instead of vague boxes:

    from schematic import Schematic
    def schematic(self):                       # method on an artsim Model; parameters are available
        s = Schematic("mac_pipe")
        s.port("s_act", "in", 32); s.port("m_tdata", "out", 8, signed=True)
        s.reg("in_act", 32, en="advance")      # flop: D in, Q out (named like the RTL signal / probe)
        for i in range(self.lanes):
            s.slice(f"a{i}", f"[{i*8+7}:{i*8}]", 8)
            s.op(f"mul{i}", "*", 16, signed=True)
            s.reg(f"prod{i}", 16, en="advance")
        s.op("sum", "+", 18)
        s.mux("sat", 8, inputs=["127", "-128", "r[7:0]"], sel="r>127 / r<-128")
        s.wire("s_act", "in_act")              # src -> dst (dst pin defaults to the first free input)
        s.wire("in_act", "a0"); s.wire("a0", "mul0", pin="a") ...
        return s

Node kinds: port (dir in/out), reg (flop; en / rst annotations), mux (inputs + sel), op (symbol: + - * & | ^ << >>
>>> == != < <= > >= && || ! ~ ...), const, slice, concat, mem (depth x width), fsm (states), inst (submodule with
pins), logic (a block summarised by its code, e.g. a for loop), split.
Wires carry the name of the net they implement. Probes in the trace with the same name (or the same hierarchical
path) put live values on the wires, and probe(..., token=id) animates beats moving along the datapath.
"""
from __future__ import annotations

import json
import re

KINDS = {"port", "reg", "mux", "op", "const", "slice", "concat", "mem", "fsm", "inst", "logic", "split"}


class Schematic:
    def __init__(self, name: str = "top"):
        self.name = name
        self.nodes: dict[str, dict] = {}
        self.edges: list[dict] = []

    # ------------------------------------------------------------------ nodes
    def _add(self, nid, kind, **kw):
        if kind not in KINDS:
            raise ValueError(f"unknown node kind {kind}")
        n = {"id": nid, "kind": kind, "label": kw.pop("label", nid), "width": kw.pop("width", 1), **kw}
        n.setdefault("ins", [])
        n.setdefault("outs", ["q"] if kind == "reg" else ["y"])
        self.nodes[nid] = n
        return nid

    def port(self, name, dir, width=1, signed=False):
        return self._add(name, "port", dir=dir, width=width, signed=signed,
                         ins=["d"] if dir == "out" else [], outs=[] if dir == "out" else ["y"])

    def reg(self, name, width=1, en=None, rst=None, clock=None, signed=False, enum=None, label=None):
        ins = ["d"] + (["en"] if en else [])
        return self._add(name, "reg", width=width, en=en, rst=rst, clock=clock, signed=signed, enum=enum,
                         ins=ins, outs=["q"], label=label or name)

    def mux(self, nid, width=1, inputs=("1", "0"), sel=None, conds=None, label=None):
        ins = [f"i{k}" for k in range(len(inputs))] + ["sel"]
        return self._add(nid, "mux", width=width, ins=ins, conds=list(conds or inputs), sel=sel, label=label or "")

    def op(self, nid, symbol, width=1, signed=False, arity=2, label=None):
        ins = ["a"] if arity == 1 else ["a", "b"] if arity == 2 else [f"i{k}" for k in range(arity)]
        return self._add(nid, "op", op=symbol, width=width, signed=signed, ins=ins, label=label or symbol)

    def const(self, nid, value, width=1):
        return self._add(nid, "const", value=str(value), width=width, label=str(value))

    def slice(self, nid, sel, width=1, label=None):
        return self._add(nid, "slice", sel=sel, width=width, ins=["a"], label=label or sel)

    def concat(self, nid, n, width=1):
        return self._add(nid, "concat", width=width, ins=[f"i{k}" for k in range(n)], label="{ }")

    def mem(self, nid, depth, width, ports=("wdata", "waddr", "we", "raddr"), label=None):
        return self._add(nid, "mem", depth=depth, width=width, ins=list(ports), outs=["rdata"], label=label or nid)

    def fsm(self, nid, states, transitions=(), width=1):
        return self._add(nid, "fsm", states=list(states), transitions=list(transitions), width=width,
                         ins=["next"], outs=["state"], label=nid)

    def inst(self, nid, module, ins=(), outs=(), params=None, path=None, widths=None):
        return self._add(nid, "inst", module=module, ins=list(ins), outs=list(outs), params=params or {},
                         path=path, pin_widths=widths or {}, label=nid)

    def logic(self, nid, code, ins=(), outs=("y",), width=1):
        return self._add(nid, "logic", code=code, ins=list(ins) or ["a"], outs=list(outs), width=width, label=nid)

    # ------------------------------------------------------------------ wires
    def wire(self, src, dst, pin=None, out=None, net=None, width=None):
        """src[.outpin] -> dst[.inpin]. pin defaults to the first unconnected input of dst."""
        if "." in src and src.split(".", 1)[0] in self.nodes and out is None:
            src, out = src.split(".", 1)
        if "." in dst and dst.split(".", 1)[0] in self.nodes and pin is None:
            dst, pin = dst.split(".", 1)
        s, d = self.nodes[src], self.nodes[dst]
        out = out or (s["outs"][0] if s["outs"] else "y")
        if pin is None:
            used = {e["pin"] for e in self.edges if e["to"] == dst}
            free = [p for p in d["ins"] if p not in used and p not in ("sel", "en")] or d["ins"] or ["d"]
            pin = free[0]
        if pin not in d["ins"]:
            d["ins"].append(pin)
        w = width or (s.get("pin_widths", {}).get(out) if s["kind"] == "inst" else None) or s.get("width") or 1
        self.edges.append({"from": src, "out": out, "to": dst, "pin": pin, "width": w,
                           "net": net or (src if s["kind"] in ("port", "reg") else None)})
        return self

    # ------------------------------------------------------------------ layout + export
    def to_json(self, layout=True) -> dict:
        d = {"name": self.name, "nodes": list(self.nodes.values()), "edges": self.edges}
        return place(d) if layout else d

    def save(self, path):
        with open(path, "w") as f:
            json.dump(self.to_json(), f, indent=1)


# ---------------------------------------------------------------------- layout
def size(n: dict) -> tuple[int, int]:
    k = n["kind"]
    pins = max(len(n.get("ins", [])), len(n.get("outs", [])), 1)
    if k == "port":
        return 112, 30
    if k == "reg":
        return 92, max(56, 22 + 18 * pins)
    if k == "mux":
        return 34, max(56, 18 * (len(n["ins"]) - 1) + 22)
    if k == "op":
        return 40, 40
    if k in ("const", "slice"):
        return max(36, 7 * len(str(n.get("label", ""))) + 14), 22
    if k in ("concat", "split"):
        return 14, max(30, 14 * pins + 6)
    if k == "mem":
        return 120, max(80, 20 * pins + 20)
    if k == "fsm":
        return 130, max(70, 16 * len(n.get("states", [])) + 30)
    if k == "inst":
        return 168, max(60, 22 + 17 * pins)
    if k == "logic":
        lines = str(n.get("code", "")).count("\n") + 1
        return 190, max(48, min(10, lines) * 13 + 26, 18 * pins + 10)
    return 100, 40


CTRL_PIN = re.compile(r"^(en|ce|enable|clken|\w*ready|\w*rst\w*|\w*reset\w*|stall|flush|clear|clr)$", re.I)


def place(d: dict, gap_x: int = 64, gap_y: int = 22) -> dict:
    """Layered left-to-right layout (longest path from inputs, cycles broken at registers / DFS back edges,
    barycenter ordering). Adds x, y, w, h to nodes and marks feedback edges."""
    nodes = {n["id"]: n for n in d["nodes"]}
    out_e: dict[str, list[dict]] = {k: [] for k in nodes}
    in_e: dict[str, list[dict]] = {k: [] for k in nodes}
    for e in d["edges"]:
        if e["from"] in nodes and e["to"] in nodes:
            out_e[e["from"]].append(e)
            in_e[e["to"]].append(e)
    # break cycles on DATA edges first (DFS from inputs; an edge to a node on the stack is feedback). Control
    # pins (enables, ready, reset, clear) don't shape the layout: a global stall from the output stage back to
    # every enable is drawn as the feedback it is, instead of dragging the datapath out of order.
    ctrl = lambda e: bool(CTRL_PIN.match(str(e.get("pin", ""))))
    color: dict[str, int] = {}
    order = [k for k, n in nodes.items() if n["kind"] == "port" and n.get("dir") == "in"] + \
            [k for k, n in nodes.items() if n["kind"] in ("const",)] + list(nodes)
    for root in order:
        if root in color:
            continue
        stack = [(root, iter([e for e in out_e[root] if not ctrl(e)]))]
        color[root] = 1
        while stack:
            v, it = stack[-1]
            e = next(it, None)
            if e is None:
                color[v] = 2
                stack.pop()
                continue
            w = e["to"]
            if color.get(w) == 1:
                e["feedback"] = True
            elif w not in color:
                color[w] = 1
                stack.append((w, iter([x for x in out_e[w] if not ctrl(x)])))
    # longest-path layering over forward data edges
    layer = {k: 0 for k in nodes}
    for _ in range(len(nodes) + 1):
        changed = False
        for e in d["edges"]:
            if e.get("feedback") or ctrl(e) or e["from"] not in nodes or e["to"] not in nodes:
                continue
            if layer[e["to"]] < layer[e["from"]] + 1:
                layer[e["to"]] = layer[e["from"]] + 1
                changed = True
        if not changed:
            break
    for e in d["edges"]:                              # control edges that run backwards are feedback
        if ctrl(e) and e["from"] in nodes and e["to"] in nodes and layer[e["from"]] >= layer[e["to"]]:
            e["feedback"] = True
    last = max(layer.values(), default=0)
    for k, n in nodes.items():
        if n["kind"] == "port" and n.get("dir") == "out":
            layer[k] = last + 1 if any(not e.get("feedback") for e in in_e[k]) else max(layer[k], 1)
        if n["kind"] == "port" and n.get("dir") == "in":
            layer[k] = 0
        if n["kind"] in ("const",) and out_e[k]:       # constants sit just left of their consumer
            layer[k] = max(0, min(layer[e["to"]] for e in out_e[k]) - 1)
    cols: dict[int, list[str]] = {}
    for k in nodes:
        cols.setdefault(layer[k], []).append(k)
    # barycenter ordering, a few sweeps
    pos = {k: i for c in cols.values() for i, k in enumerate(c)}
    for sweep in range(6):
        rng = sorted(cols) if sweep % 2 == 0 else sorted(cols, reverse=True)
        for c in rng:
            def bc(k):
                nb = [pos[e["from"]] for e in in_e[k] if not e.get("feedback")] if sweep % 2 == 0 else \
                     [pos[e["to"]] for e in out_e[k] if not e.get("feedback")]
                return sum(nb) / len(nb) if nb else pos[k]
            cols[c].sort(key=bc)
            for i, k in enumerate(cols[c]):
                pos[k] = i
    # coordinates
    x = 20
    for c in sorted(cols):
        ws = [size(nodes[k]) for k in cols[c]]
        colw = max(w for w, _ in ws)
        y = 20
        for k, (w, h) in zip(cols[c], ws):
            n = nodes[k]
            n["w"], n["h"] = w, h
            n["x"], n["y"] = x + (colw - w) // 2, y
            y += h + gap_y
        x += colw + gap_x + 8 * min(6, len(cols[c]))
    # vertically centre short columns against the tallest one
    tallest = max((max(nodes[k]["y"] + nodes[k]["h"] for k in c) for c in cols.values()), default=0)
    for c in cols.values():
        bottom = max(nodes[k]["y"] + nodes[k]["h"] for k in c)
        off = (tallest - bottom) // 2
        for k in c:
            nodes[k]["y"] += off
    d["width"] = x + 20
    d["height"] = tallest + 60
    return d


# ---------------------------------------------------------------------- draw.io export
def to_drawio(sch: dict, path, title=None):
    """Write a laid-out schematic as an editable draw.io page (shapes per node kind, width-labelled wires)."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from drawio import Diagram
    d = Diagram(title or sch.get("name", "schematic"))
    style = {
        "port": "shape=hexagon;perimeter=hexagonPerimeter2;size=0.15;fillColor=#f5f5f5;strokeColor=#666666;",
        "reg": "rounded=0;fillColor=#dae8fc;strokeColor=#1e4e8c;strokeWidth=2;fontStyle=1;",
        "mux": "shape=trapezoid;direction=south;perimeter=trapezoidPerimeter;size=0.25;fillColor=#fff2cc;strokeColor=#b38600;",
        "op": "ellipse;fillColor=#ffe6cc;strokeColor=#c05a00;fontStyle=1;fontSize=15;",
        "const": "rounded=1;fillColor=#ffffff;strokeColor=#999999;dashed=1;fontSize=11;",
        "slice": "rounded=1;fillColor=#f0f0f0;strokeColor=#888888;fontSize=11;",
        "concat": "fillColor=#333333;strokeColor=#333333;fontColor=#ffffff;",
        "split": "fillColor=#333333;strokeColor=#333333;fontColor=#ffffff;",
        "mem": "shape=cylinder3;boundedLbl=1;size=8;fillColor=#d0f0f5;strokeColor=#0e7490;",
        "fsm": "rounded=1;arcSize=20;fillColor=#e1d5e7;strokeColor=#9673a6;",
        "inst": "rounded=1;arcSize=6;fillColor=#d5e8d4;strokeColor=#82b366;strokeWidth=2;",
        "logic": "rounded=0;fillColor=#f8f8f8;strokeColor=#999999;align=left;spacingLeft=6;fontFamily=Courier New;fontSize=10;",
    }
    for n in sch["nodes"]:
        lbl = n.get("label", n["id"])
        if n["kind"] == "reg":
            lbl = f"<b>{n['id']}</b><br><font style='font-size:10px'>{n.get('width')}b" + (f" en={n['en']}" if n.get("en") else "") + "</font>"
        elif n["kind"] == "inst":
            lbl = f"<b>{n['id']}</b><br><font style='font-size:10px'>{n.get('module')}</font>"
        elif n["kind"] == "mem":
            lbl = f"<b>{n['id']}</b><br>{n.get('depth')} x {n.get('width')}b"
        elif n["kind"] == "fsm":
            lbl = f"<b>FSM {n['id']}</b><br><font style='font-size:10px'>{' / '.join(n.get('states', []))}</font>"
        elif n["kind"] == "logic":
            lbl = "<pre style='margin:0'>" + str(n.get("code", ""))[:400].replace("&", "&amp;").replace("<", "&lt;") + "</pre>"
        d.box("n_" + re.sub(r"\W", "_", n["id"]), lbl, n["x"], n["y"], w=n["w"], h=n["h"], style=style.get(n["kind"], ""))
    for e in sch["edges"]:
        lbl = (e.get("net") or "") + (f" [{e['width']}]" if (e.get("width") or 1) > 1 else "")
        d.edge("n_" + re.sub(r"\W", "_", e["from"]), "n_" + re.sub(r"\W", "_", e["to"]), lbl,
               kind="feedback" if e.get("feedback") else "bus" if (e.get("width") or 1) > 1 else "ctrl")
    d.save(path)
