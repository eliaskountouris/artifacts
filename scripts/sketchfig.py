"""Drawings on a handwritten page -> real figures in its LaTeX.

The page prompt asks the model to mark each drawing with one line
    %%FIGURE page=<n> box=<x0>,<y0>,<x1>,<y1> caption=<short description>
(box = fractions of that page's width / height). Here each mark becomes a picture of the actual ink: the box
is snapped to the strokes it covers (models are only roughly right about coordinates), those strokes are
rendered on white (no grid) to tex/<key>-fig<k>.png, and the line is replaced by an \\includegraphics at the
drawing's handwritten size. Without PIL, or when no strokes are found, it falls back to a captioned box.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

PAGE_W, PAGE_H, TEXT_W = 816, 1056, 624          # letter at 96 px/in; text width with 1 in margins
MARK = re.compile(r"^[ \t]*%%FIGURE\s+page=(\d+)\s+box=([\d.]+),([\d.]+),([\d.]+),([\d.]+)(?:\s+caption=(.*))?$", re.M)


def stroke_box(s: dict):
    if s.get("points"):
        xs = [p[0] for p in s["points"]]
        ys = [p[1] for p in s["points"]]
        pad = s.get("width", 2) / 2
        return min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad
    if s.get("from"):
        (a, b), (c, d) = s["from"], s["to"]
        return min(a, c), min(b, d), max(a, c), max(b, d)
    if s.get("tool") == "text":
        lines = str(s.get("text", "")).split("\n")
        size = s.get("size", 20)
        return s["x"], s["y"], s["x"] + size * 0.6 * max(len(x) for x in lines), s["y"] + size * 1.25 * len(lines)
    if "w" in s:
        x, y, w, h = s["x"], s["y"], s["w"], s["h"]
        return min(x, x + w), min(y, y + h), max(x, x + w), max(y, y + h)
    return None


def pick(strokes, box):
    """Strokes mostly inside the (slightly grown) model box."""
    x0, y0, x1, y1 = box
    gx, gy = (x1 - x0) * 0.08 + 8, (y1 - y0) * 0.08 + 8
    x0, y0, x1, y1 = x0 - gx, y0 - gy, x1 + gx, y1 + gy
    out = []
    for s in strokes:
        b = stroke_box(s)
        if not b:
            continue
        ix = max(0.0, min(b[2], x1) - max(b[0], x0))
        iy = max(0.0, min(b[3], y1) - max(b[1], y0))
        area = max(1.0, (b[2] - b[0]) * (b[3] - b[1]))
        thin = (b[2] - b[0]) < 3 or (b[3] - b[1]) < 3                # straight lines have ~zero area
        inside = (ix > 0 and iy >= 0 or iy > 0 and ix >= 0) if thin else ix * iy / area > 0.5
        if inside:
            out.append(s)
    return out


def render(strokes, box, path: Path, scale=3):
    from PIL import Image, ImageDraw
    x0, y0, x1, y1 = box
    W, H = max(1, int((x1 - x0) * scale)), max(1, int((y1 - y0) * scale))
    img = Image.new("RGB", (W, H), "white")
    dr = ImageDraw.Draw(img)
    T = lambda x, y: ((x - x0) * scale, (y - y0) * scale)   # noqa: E731
    for s in strokes:
        col = s.get("color", "#111827")
        if col.lower() in ("#ffffff", "#fff", "white"):
            continue
        w = max(1, int(s.get("width", 2) * scale))
        tool = s.get("tool")
        if s.get("points"):
            pts = [T(p[0], p[1]) for p in s["points"]]
            if tool == "highlighter":
                continue                                            # highlights are emphasis, not drawing
            if len(pts) == 1:
                r = w / 2
                dr.ellipse([pts[0][0] - r, pts[0][1] - r, pts[0][0] + r, pts[0][1] + r], fill=col)
            else:
                dr.line(pts, fill=col, width=w, joint="curve")
                for p in (pts[0], pts[-1]):
                    dr.ellipse([p[0] - w / 2, p[1] - w / 2, p[0] + w / 2, p[1] + w / 2], fill=col)
        elif s.get("from"):
            a, b = T(*s["from"]), T(*s["to"])
            dr.line([a, b], fill=col, width=w)
            if tool == "arrow":
                ang, L = math.atan2(b[1] - a[1], b[0] - a[0]), 6 * w + 8
                for d in (2.6, -2.6):
                    dr.line([b, (b[0] + L * math.cos(ang + d), b[1] + L * math.sin(ang + d))], fill=col, width=w)
        elif tool in ("rect", "ellipse"):
            bx = stroke_box(s)
            r = [*T(bx[0], bx[1]), *T(bx[2], bx[3])]
            (dr.rectangle if tool == "rect" else dr.ellipse)(r, outline=col, width=w)
        elif tool == "text":
            dr.text(T(s["x"], s["y"]), str(s.get("text", "")), fill=col, font_size=int(s.get("size", 20) * scale))
    img.save(path)


def apply(tex: str, strokes: list[dict], outdir: Path, key: str) -> tuple[str, int]:
    """Replace %%FIGURE marks with figures. Returns (tex, figures made)."""
    try:
        import PIL  # noqa: F401
        have_pil = True
    except ImportError:
        have_pil = False
    for old in outdir.glob(f"{key}-fig*.png"):                      # our own output from an earlier run
        old.unlink()
    n = 0

    def repl(m):
        nonlocal n
        page = int(m.group(1))
        fx0, fy0, fx1, fy1 = (float(m.group(i)) for i in range(2, 6))
        caption = (m.group(6) or "").strip()
        oy = (page - 1) * PAGE_H
        box = (min(fx0, fx1) * PAGE_W, oy + min(fy0, fy1) * PAGE_H, max(fx0, fx1) * PAGE_W, oy + max(fy0, fy1) * PAGE_H)
        chosen = pick(strokes, box) if have_pil else []
        if not chosen:
            return ("\\noindent\\fbox{\\parbox{\\linewidth}{\\textit{Sketch: " + (caption or "drawing") + "}}}")
        bs = [stroke_box(s) for s in chosen]
        pad = 12
        ub = (min(b[0] for b in bs) - pad, min(b[1] for b in bs) - pad, max(b[2] for b in bs) + pad, max(b[3] for b in bs) + pad)
        n += 1
        name = f"{key}-fig{n}.png"
        render(chosen, ub, outdir / name)
        frac = min(1.0, max(0.15, (ub[2] - ub[0]) / TEXT_W))
        cap = f"\\\\[2pt]{{\\small\\textit{{{caption}}}}}" if caption else ""
        return f"\\begin{{center}}\n\\includegraphics[width={frac:.2f}\\linewidth]{{{name}}}{cap}\n\\end{{center}}"

    tex = MARK.sub(repl, tex)
    if n and "graphicx" not in tex:
        tex = re.sub(r"(\\documentclass[^\n]*\n)", r"\1\\usepackage{graphicx}\n", tex, count=1)
    return tex, n
