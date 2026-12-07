#!/usr/bin/env python3
"""Handwriting (PNG) -> LaTeX.

Backends, tried in order (override with --backend or ARTIFACTS_HW_BACKENDS="claude,claude-code,pix2tex"):

  claude       Anthropic API, vision. Needs `pip install anthropic` and credentials
           (ANTHROPIC_API_KEY or `ant auth login`). Model: ARTIFACTS_HW_MODEL (default claude-opus-5-5).
  claude-code  The Claude Code CLI you are logged into (`claude -p`, Read tool only, no MCP / skills / session
               saved). No API key needed. Model: ARTIFACTS_HW_CC_MODEL (default sonnet). ~10-20 s per capture.
  pix2tex  Local LaTeX-OCR model (`pip install "pix2tex[gui]"`, pulls torch). Good on clean single
           expressions, weak on multi-line derivations.
  agent    No conversion here: the ink stays PENDING and a coding agent (see `artifacts guide latex`)
           reads the PNG and writes the .tex itself. Always available; no API key needed.

Usage:
  hw2latex.py image.png                 # print LaTeX
  hw2latex.py image.png -o out.tex
  hw2latex.py --list                    # show which backends are usable
"""
from __future__ import annotations

import argparse
import base64
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

PROMPT = (
    "Transcribe the handwritten content in this image to LaTeX.\n"
    "- Output ONLY the LaTeX source: no $ or \\[ delimiters, no code fences, no commentary.\n"
    "- Multiple lines/equations: wrap them in \\begin{aligned} ... \\end{aligned}, aligning on = where natural.\n"
    "- Prose words go in \\text{...}. Keep the author's notation (subscripts, hats, vectors) exactly.\n"
    "- If a symbol is ambiguous, choose the reading that makes the math consistent."
)


PAGE_PROMPT = (
    "This image is one handwritten page of notes (US Letter). Transcribe it into a complete, compilable LaTeX document.\n"
    "- Output ONLY the LaTeX source, starting with \\documentclass[11pt]{article} and ending with \\end{document}.\n"
    "  No code fences, no commentary. Preamble: \\usepackage[margin=1in]{geometry}, amsmath, amssymb, and nothing exotic.\n"
    "- Keep the page's structure and reading order: a heading becomes \\section*{...} or \\subsection*{...}, bullets\n"
    "  become itemize / enumerate, prose stays prose. A title at the top may use \\section*.\n"
    "- Math: inline $...$; displayed equations in equation* or align* (align on = for derivations). Keep the author's\n"
    "  notation (subscripts, hats, vectors, units) exactly; if a symbol is ambiguous pick the reading that makes the math\n"
    "  consistent.\n"
    "- Crossed-out writing is omitted.\n"
    "- A drawing, block diagram, plot or table drawn by hand: do NOT redraw or describe it in LaTeX. Put exactly one\n"
    "  line where it belongs in the reading order:\n"
    "  %%FIGURE page=<page number, 1 = first image> box=<x0>,<y0>,<x1>,<y1> caption=<short description>\n"
    "  box = the drawing's bounding box as fractions of that page image's width and height (0..1, origin top-left),\n"
    "  covering all of the drawing and none of the surrounding text. It is replaced by a picture of the real ink.\n"
    "  Handwritten labels inside the drawing belong to the drawing.\n"
    "- Do not add content that isn't on the page."
)


PAGES_PROMPT = PAGE_PROMPT.replace(
    "This image is one handwritten page of notes (US Letter).",
    "These {n} images are consecutive handwritten pages of one set of notes (US Letter), in order: page 1 first.\n"
    "Text and equations may continue across a page break; join them. Insert \\newpage only where the author clearly\n"
    "started a new page on purpose (e.g. a new section at the top of a page).").replace(
    "Transcribe it into a complete", "Transcribe them into ONE complete").replace(
    "Do not add content that isn't on the page.", "Do not add content that isn't on the pages.")


def as_list(png) -> list[Path]:
    return [Path(p) for p in png] if isinstance(png, (list, tuple)) else [Path(png)]


class Unavailable(Exception):
    pass


def clean(tex: str) -> str:
    tex = tex.strip()
    tex = re.sub(r"^```(?:latex|tex)?\s*|\s*```$", "", tex)
    for a, b in (("$$", "$$"), ("\\[", "\\]"), ("$", "$")):
        if tex.startswith(a) and tex.endswith(b) and len(tex) > len(a) + len(b):
            tex = tex[len(a):-len(b)]
            break
    return tex.strip()


def backend_claude(png: Path, prompt: str = PROMPT) -> str:
    try:
        import anthropic
    except ImportError as e:
        raise Unavailable("pip install anthropic") from e
    client = anthropic.Anthropic()
    model = os.environ.get("ARTIFACTS_HW_MODEL", "claude-opus-5-5")
    content = []
    pngs = as_list(png)
    for k, f in enumerate(pngs):
        if len(pngs) > 1:
            content.append({"type": "text", "text": f"Page {k + 1}:"})
        data = base64.standard_b64encode(f.read_bytes()).decode()
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": data}})
    content.append({"type": "text", "text": prompt})
    try:
        # Server-side refusal fallback (routes a declined request to another model in the same call).
        resp = client.beta.messages.create(
            model=model, max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.AuthenticationError as e:
        raise Unavailable(f"no Anthropic credentials: {e}") from e
    if resp.stop_reason == "refusal":
        raise RuntimeError("model declined the request")
    text = "".join(b.text for b in resp.content if b.type == "text")
    if not text.strip():
        raise RuntimeError(f"empty response (stop_reason={resp.stop_reason})")
    return clean(text)


def claude_cli() -> str | None:
    return shutil.which("claude") or next((str(p) for p in (Path.home() / ".local/bin/claude", Path("/usr/local/bin/claude"))
                                           if p.exists()), None)


def backend_claude_code(png: Path, prompt: str = PROMPT) -> str:
    exe = claude_cli()
    if not exe:
        raise Unavailable("Claude Code CLI not found")
    pngs = [p.resolve() for p in as_list(png)]
    png = pngs[0]
    if len(pngs) == 1:
        look = f"Use the Read tool to look at the image {png.name} in the current directory (full path: {png}). It is a handwriting capture.\n"
    else:
        look = ("Use the Read tool to look at each of these images, in this order (one per page): " +
                ", ".join(str(p) for p in pngs) + ". They are handwriting captures.\n")
    prompt = look + prompt + "\nReply with the LaTeX only, nothing else."
    cmd = [exe, "-p", prompt, "--tools", "Read", "--allowedTools", "Read", "--strict-mcp-config",
           "--disable-slash-commands", "--no-session-persistence", "--output-format", "text",
           "--model", os.environ.get("ARTIFACTS_HW_CC_MODEL", "sonnet")]
    try:
        r = subprocess.run(cmd, cwd=png.parent, capture_output=True, text=True, timeout=240, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as e:
        raise RuntimeError("Claude Code timed out") from e
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError("claude -p failed: " + (msg[-1] if msg else f"exit {r.returncode}"))
    tex = clean(r.stdout)
    if not tex:
        raise RuntimeError("Claude Code returned nothing")
    return tex


_PIX2TEX = None


def backend_pix2tex(png: Path, prompt: str = PROMPT) -> str:
    if prompt is not PROMPT or isinstance(png, (list, tuple)):
        raise Unavailable("pix2tex only reads single expressions, not whole pages")
    global _PIX2TEX
    try:
        from PIL import Image
        from pix2tex.cli import LatexOCR
    except ImportError as e:
        raise Unavailable('pip install "pix2tex[gui]"') from e
    if _PIX2TEX is None:
        _PIX2TEX = LatexOCR()
    return clean(_PIX2TEX(Image.open(png).convert("RGB")))


def backend_agent(png: Path, prompt: str = PROMPT) -> str:
    raise Unavailable("left for the agent: see `artifacts guide latex`")


BACKENDS = {"claude": backend_claude, "claude-code": backend_claude_code, "pix2tex": backend_pix2tex, "agent": backend_agent}


def default_order() -> list[str]:
    return [b.strip() for b in os.environ.get("ARTIFACTS_HW_BACKENDS", "claude,claude-code,pix2tex").split(",") if b.strip()]


def convert(png: str | Path, backends: list[str] | None = None, prompt: str = PROMPT) -> tuple[str | None, str, list[str]]:
    """Returns (latex or None, backend used or 'pending', list of skip reasons)."""
    png = [Path(p) for p in png] if isinstance(png, (list, tuple)) else Path(png)
    notes = []
    for name in backends or default_order():
        fn = BACKENDS.get(name)
        if fn is None:
            notes.append(f"{name}: unknown backend")
            continue
        try:
            return fn(png, prompt), name, notes
        except Unavailable as e:
            notes.append(f"{name}: {e}")
        except Exception as e:  # noqa: BLE001 - report and try the next backend
            notes.append(f"{name}: error: {e}")
    return None, "pending", notes


def convert_page(png: str | Path, backends: list[str] | None = None) -> tuple[str | None, str, list[str]]:
    """A whole handwritten page (or a list of page images, in order) -> one complete LaTeX document."""
    multi = isinstance(png, (list, tuple)) and len(png) > 1
    tex, used, notes = convert(png, backends, PAGES_PROMPT.replace("{n}", str(len(png))) if multi else PAGE_PROMPT)
    if tex and "\\begin{document}" not in tex:      # a model that answered with just the body: wrap it
        tex = ("\\documentclass[11pt]{article}\n\\usepackage[margin=1in]{geometry}\n\\usepackage{amsmath,amssymb}\n"
               "\\begin{document}\n" + tex + "\n\\end{document}")
    return tex, used, notes


def available() -> dict[str, str]:
    out = {}
    try:
        import anthropic  # noqa: F401
        out["claude"] = "sdk installed (credentials checked at call time)"
    except ImportError:
        out["claude"] = "missing: pip install anthropic"
    out["claude-code"] = f"found: {claude_cli()}" if claude_cli() else "missing: install Claude Code"
    try:
        import pix2tex  # noqa: F401
        out["pix2tex"] = "installed"
    except ImportError:
        out["pix2tex"] = 'missing: pip install "pix2tex[gui]"'
    out["agent"] = "always (an agent, see `artifacts guide latex`)"
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("png", nargs="?")
    ap.add_argument("-o", "--out")
    ap.add_argument("--backend", action="append", help="repeatable; overrides the default order")
    ap.add_argument("--list", action="store_true")
    a = ap.parse_args(argv)
    if a.list or not a.png:
        for k, v in available().items():
            print(f"{k:8s} {v}")
        return
    tex, used, notes = convert(a.png, a.backend)
    for n in notes:
        print(f"[skip] {n}", file=sys.stderr)
    if tex is None:
        sys.exit("no backend could convert this image (see above)")
    print(f"[{used}]", file=sys.stderr)
    if a.out:
        Path(a.out).write_text(tex + "\n")
    print(tex)


if __name__ == "__main__":
    main()
