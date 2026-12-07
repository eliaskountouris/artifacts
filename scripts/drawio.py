#!/usr/bin/env python3
"""Tiny builder + reader for draw.io (.drawio / mxGraph XML) diagrams, with hardware-flavoured styles.

Build (from Python):

    # after install.sh (or: sys.path.insert(0, "<artifacts>/scripts"))
    from drawio import Diagram
    d = Diagram("SoC overview")
    ps = d.group("ps", "PS (Cortex-A9)", 20, 20, 300, 200)            # dashed container
    d.box("cpu", "Cortex-A9 x2", 40, 60, kind="ctrl", parent=ps)       # coords relative to parent
    d.box("dma", "AXI DMA", 400, 60, kind="bus")
    d.edge("cpu", "dma", "AXI-Lite cfg")
    d.edge("dma", "cpu", "IRQ", kind="ctrl")
    d.save("soc.drawio")

Read back (to see what the user changed in the draw.io editor):

    drawio.py dump file.drawio          # cells: id, label, kind/style, geometry; edges src -> dst

Kinds (fill/stroke + shape): logic dsp mem ctrl fifo io bus reg ext note mux op clock.
Edge kinds: data (solid, block arrow), ctrl (thin), feedback (dashed red), bus (thick), clock (dotted).
"""
from __future__ import annotations

import argparse
import base64
import html
import sys
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

FONT = "fontFamily=Helvetica;fontSize=13;"
KIND = {
    "logic": "rounded=1;arcSize=12;fillColor=#d5e8d4;strokeColor=#82b366;",
    "dsp":   "rounded=1;arcSize=12;fillColor=#fff2cc;strokeColor=#d6b656;fontStyle=1;",
    "mem":   "shape=cylinder3;boundedLbl=1;backgroundOutline=1;size=8;fillColor=#dae8fc;strokeColor=#6c8ebf;",
    "ctrl":  "rounded=1;arcSize=12;fillColor=#e1d5e7;strokeColor=#9673a6;",
    "fifo":  "shape=process;size=0.12;backgroundOutline=1;fillColor=#d0f0f5;strokeColor=#0e7490;",
    "io":    "rounded=1;arcSize=40;fillColor=#f8cecc;strokeColor=#b85450;",
    "bus":   "rounded=0;fillColor=#ffe6cc;strokeColor=#d79b00;",
    "reg":   "rounded=0;fillColor=#e6e6e6;strokeColor=#4d4d4d;",
    "ext":   "rounded=1;arcSize=12;fillColor=#f5f5f5;strokeColor=#999999;dashed=1;fontColor=#555555;",
    "note":  "shape=note;size=12;fillColor=#fffbe6;strokeColor=#c9b458;align=left;spacingLeft=8;fontSize=12;",
    "mux":   "shape=trapezoid;perimeter=trapezoidPerimeter;direction=south;size=0.25;fillColor=#f5f5f5;strokeColor=#333333;",
    "op":    "ellipse;fillColor=#ffffff;strokeColor=#333333;fontSize=16;fontStyle=1;",
    "clock": "ellipse;fillColor=#ffffff;strokeColor=#d79b00;dashed=1;",
}
EDGE = {
    "data":     "endArrow=block;endFill=1;strokeWidth=1.8;strokeColor=#333333;",
    "ctrl":     "endArrow=open;endFill=0;strokeWidth=1;strokeColor=#7a5c8f;",
    "feedback": "endArrow=block;endFill=1;strokeWidth=1.6;strokeColor=#be123c;dashed=1;dashPattern=6 4;fontColor=#be123c;",
    "bus":      "endArrow=block;endFill=1;strokeWidth=3.5;strokeColor=#d79b00;",
    "clock":    "endArrow=open;strokeWidth=1;strokeColor=#d79b00;dashed=1;dashPattern=2 3;",
}
EDGE_BASE = "edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;html=1;fontSize=11;labelBackgroundColor=#ffffff;"


class Diagram:
    def __init__(self, name: str = "Page-1"):
        self.name = name
        self.cells: list[ET.Element] = []
        self.ids: set[str] = set()

    def _cell(self, cid, **attrs):
        if cid in self.ids:
            raise ValueError(f"duplicate id {cid}")
        self.ids.add(cid)
        c = ET.Element("mxCell", id=cid, **{k: str(v) for k, v in attrs.items()})
        self.cells.append(c)
        return c

    @staticmethod
    def _geom(cell, x, y, w, h):
        ET.SubElement(cell, "mxGeometry", x=f"{x:g}", y=f"{y:g}", width=f"{w:g}", height=f"{h:g}", **{"as": "geometry"})

    def box(self, cid, label, x, y, w=140, h=56, kind="logic", style="", parent="1", tooltip=None):
        st = f"whiteSpace=wrap;html=1;{FONT}{KIND.get(kind, KIND['logic'])}{style}"
        c = self._cell(cid, value=label, style=st, vertex="1", parent=parent)
        if tooltip:
            c.set("tooltip", tooltip)
        self._geom(c, x, y, w, h)
        return cid

    def group(self, cid, label, x, y, w, h, style="", parent="1", header=True):
        """A container (moves with its children). Children use coordinates relative to it."""
        if header:
            st = (f"swimlane;startSize=30;html=1;{FONT}fontStyle=1;rounded=1;arcSize=4;"
                  f"fillColor=#f8fafc;swimlaneFillColor=#f8fafc;strokeColor=#cbd5e1;container=1;collapsible=0;{style}")
        else:
            st = (f"rounded=1;arcSize=4;html=1;{FONT}dashed=1;fillColor=none;strokeColor=#94a3b8;verticalAlign=top;"
                  f"align=left;spacingLeft=8;container=1;collapsible=0;{style}")
        c = self._cell(cid, value=label, style=st, vertex="1", parent=parent)
        self._geom(c, x, y, w, h)
        return cid

    def text(self, cid, label, x, y, w=200, h=24, style="", parent="1"):
        st = f"text;html=1;align=left;verticalAlign=middle;{FONT}{style}"
        c = self._cell(cid, value=label, style=st, vertex="1", parent=parent)
        self._geom(c, x, y, w, h)
        return cid

    def edge(self, src, dst, label="", kind="data", style="", points=None, exit=None, entry=None, parent="1",
             cid=None, label_pos=None):
        """exit/entry: (x, y) fractions on the source/target box, e.g. exit=(1, 0.5) = middle of right side.
        label_pos: -1 (at source) .. 0 (middle, default) .. 1 (at target)."""
        cid = cid or f"e{len(self.cells)}_{src}_{dst}"
        st = EDGE_BASE + EDGE.get(kind, EDGE["data"]) + style
        if exit:
            st += f"exitX={exit[0]:g};exitY={exit[1]:g};exitDx=0;exitDy=0;"
        if entry:
            st += f"entryX={entry[0]:g};entryY={entry[1]:g};entryDx=0;entryDy=0;"
        c = self._cell(cid, value=label, style=st, edge="1", parent=parent, source=src, target=dst)
        g = ET.SubElement(c, "mxGeometry", relative="1", **{"as": "geometry"})
        if label_pos is not None:
            g.set("x", f"{label_pos:g}")
        if points:
            arr = ET.SubElement(g, "Array", **{"as": "points"})
            for (px, py) in points:
                ET.SubElement(arr, "mxPoint", x=f"{px:g}", y=f"{py:g}")
        return cid

    def to_xml(self) -> str:
        mxfile = ET.Element("mxfile", host="artifacts")
        diag = ET.SubElement(mxfile, "diagram", name=self.name, id="d0")
        model = ET.SubElement(diag, "mxGraphModel", dx="1200", dy="800", grid="1", gridSize="10", guides="1",
                              tooltips="1", connect="1", arrows="1", fold="1", page="0", pageScale="1",
                              background="#ffffff", math="0", shadow="0")
        root = ET.SubElement(model, "root")
        ET.SubElement(root, "mxCell", id="0")
        ET.SubElement(root, "mxCell", id="1", parent="0")
        for c in self.cells:
            root.append(c)
        ET.indent(mxfile, space="  ")
        return ET.tostring(mxfile, encoding="unicode") + "\n"

    def save(self, path):
        Path(path).write_text(self.to_xml())
        return path


# ---------------------------------------------------------------- reading
def _decode_diagram(diag: ET.Element) -> ET.Element:
    model = diag.find("mxGraphModel")
    if model is not None:
        return model
    data = (diag.text or "").strip()  # compressed: base64(deflateRaw(urlencode(xml)))
    raw = zlib.decompress(base64.b64decode(data), -15).decode()
    return ET.fromstring(urllib.parse.unquote(raw))


def load_models(path) -> list[tuple[str, ET.Element]]:
    root = ET.parse(path).getroot()
    if root.tag == "mxGraphModel":
        return [("Page-1", root)]
    return [(d.get("name", f"page{i}"), _decode_diagram(d)) for i, d in enumerate(root.findall("diagram"))]


def _fill(style: str) -> str:
    return next((p for p in style.split(";") if p.startswith("fillColor=")), "")


def _plain(label: str) -> str:
    import re
    return re.sub(r"<[^>]+>", " ", html.unescape(label or "")).strip()


def dump(path) -> str:
    out = []
    for name, model in load_models(path):
        cells = {c.get("id"): c for c in model.iter("mxCell")}
        out.append(f"# page: {name}")
        for c in cells.values():
            if c.get("vertex") == "1":
                g = c.find("mxGeometry")
                geo = f"x={g.get('x', '0')} y={g.get('y', '0')} w={g.get('width')} h={g.get('height')}" if g is not None else ""
                par = c.get("parent")
                par = f" in={par}" if par not in ("1", None) else ""
                style = c.get("style", "")
                kind = "group" if "container=1" in style else next(
                    (k for k, v in KIND.items() if _fill(v) and _fill(v) in style), "")
                out.append(f"box  {c.get('id')!r:24} {_plain(c.get('value'))!r:36} {geo}{par} {kind}")
        for c in cells.values():
            if c.get("edge") == "1":
                s, t = c.get("source"), c.get("target")
                ls = _plain(cells[s].get("value")) if s in cells else s
                lt = _plain(cells[t].get("value")) if t in cells else t
                lab = _plain(c.get("value"))
                dashed = " dashed" if "dashed=1" in c.get("style", "") else ""
                out.append(f"edge {ls!r} -> {lt!r}" + (f"  [{lab}]" if lab else "") + dashed)
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("dump", help="print boxes and edges of a .drawio file")
    p.add_argument("file")
    a = ap.parse_args(argv)
    if a.cmd == "dump":
        print(dump(a.file))


if __name__ == "__main__":
    main()
