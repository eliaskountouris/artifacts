# AGENTS.md: artifacts

`artifacts` is a local viewer for agent-made artifacts (HTML pages, draw.io diagrams, WaveDrom timing, animated
Python hardware models with RTL schematics, drawing pages) plus a drawing layer. The user looks at what you
make, uses it, draws on it, and you read their drawings back. This file is the whole contract for any coding
agent. Part 1 is for using artifacts from any project; part 2 is for changing this repo.

From another repo, print one section with `artifacts guide TOPIC` (e.g. `artifacts guide models`), or all of it
with `artifacts guide`. The CLI is `artifacts` (if it isn't on PATH: `~/Desktop/projects/artifacts/artifacts`);
`artifacts` alone lists every command, `artifacts help CMD` shows one with examples (see [CLI](#cli)).

---------------------------------------------------------------------------------------------------------------

# Part 1: using artifacts

## Quick start

| The user says | Do |
|---|---|
| "make a diagram / page / explainer / comparison", "put it in artifacts" | [Workflow](#workflow), pick a [view type](#view-types) |
| "model / simulate / animate this block", "golden model", "test vectors" | [Hardware models](#hardware-models) |
| "timing diagram", "waveform" | [Waveforms](#waveforms): generated from a model, never hand-written |
| "show me the structure of this RTL", detailed hardware diagram | [RTL and schematics](#rtl-and-schematics) |
| "look at what I drew", "I annotated it", "I changed the diagram", "I ran the model" | [Reading the user's feedback](#reading-the-users-feedback) |
| "convert my handwriting", "fix the LaTeX of my notes" | [Handwriting and LaTeX](#handwriting-and-latex) |

Viewer: http://127.0.0.1:8765 (`artifacts serve`). You never need the server to write or read files; it only
renders (and `snapshot` starts it when needed). Everything you write into an artifact directory shows up live.

The whole loop, end to end:

```sh
id=$(artifacts new "Cache sizing" -d "L1 hit rate vs size" --project myrepo | head -1)
dir=$(artifacts path "$id")
# write $dir/sizing.html (see HTML pages) and $dir/README.md (finding + keywords)
artifacts snapshot "$id" sizing.html -o /tmp/sizing.png   # then open /tmp/sizing.png and check it
artifacts url "$id"                                        # give this link to the user
```

## Workflow

1. **Continue before creating**: `artifacts search WORDS` or `artifacts ls --project P`.
2. `artifacts new "Title" -d "purpose" [--tag T]` prints the id and directory. The project defaults to a project
   *named after* the git repo you're in (else `scratch`); override with `--project P`. The files still live in
   the local workspace, not in that repo. One project per piece of work; several small
   artifacts beat one giant one. Ids are unique across projects, so other commands take just the id.
   Versioned with a repo: `artifacts project new P --link <repo>/artifacts`. Move one: `artifacts mv ID P`.
3. Write view files **directly into the directory `new` / `artifacts path ID` prints** (it may be a symlink into a
   repo). Each file is a tab in the viewer: give it a clear name. Data, generators and specs go in `src/`.
4. Write `README.md` there: what it explores, the decision or finding, and **keywords** the user will search for
   (part numbers, block and signal names, protocols, clocks). Search (browser and `artifacts search`) matches
   it with the title, description, tags, page names and notes. Keep it current.
5. `artifacts main ID VIEW` sets the tab that opens first.
6. **Look before you report**: `artifacts snapshot ID [VIEW] -o /tmp/x.png [--tab T] [--frame N]` (VIEW defaults
   to the main view; the viewer is started if needed), open the PNG, fix collisions, clipped labels and empty space.
7. Give the user `artifacts url ID`. To share: `artifacts link ID [VIEW]` prints a read-only viewer link (others
   can open it only while the server runs with `serve --lan`); `--editor` gives the editing link.

## CLI

- `artifacts` alone: every command, grouped by task. `artifacts help CMD` / `CMD -h`: options and examples.
  `artifacts status`: is the viewer running, which optional tools (firefox, rsvg-convert, pyslang, PIL,
  handwriting backends) work.
- `--json` (anywhere on the line) makes any command print JSON on stdout: `new` gives `{id, dir, url}`, `ls`,
  `show`, `look`, `run` (`{cycles, checks, failures, failed: [...]}`), `snapshot` (`{image}`) and the rest give
  what they print. Errors become `{"ok": false, "error", "hint", "exit"}`.
- Exit codes: 0 ok; 1 model checks failed (`run --check`, `wave --check`, `link-model`); 2 any error. Errors are
  one line on stderr starting `error:`, usually followed by `hint:` with the next command to try. Advice such
  as `next: ...` also goes to stderr, so stdout stays clean for `$(...)`.
- Ids: any unique prefix works (`artifacts show serv` resolves to `serv-cpu-architecture`; a typo suggests close
  matches). Views: the name with or without its extension (`datapath` = `datapath.drawio`); commands that take
  a view default to the main view (or to the only model / draw.io view for `run`, `wave`, `dump`).
- Content from stdin: `... | artifacts add ID - --as page.html`, `... | artifacts set-latex ID INK -`.
- `add` refuses to replace a view the user drew on and tells you the `-v2` name to use instead.

Layout: `~/Desktop/projects/artifacts/workspace/projects/<project>/<id>/`, with `artifact.json` (title,
description, tags, main view), the views, `README.md`, and the user's layers: `sketch/` (drawings), `sim/`
(model runs), `tex/` (LaTeX of drawing pages), `pastes/`, `ink/`, `comments.md`, `FEEDBACK.md`.

**Artifacts are local and never go to git.** `workspace/` is gitignored on purpose (only its README is tracked):
writing a file there *is* saving it. Don't `git add`, commit or push artifacts (not to this repo, not to the repo
you're working in), and don't copy them into a repo to keep them. Only if the user asks to version a project with
their code: `artifacts project new P --link <their-repo>/artifacts`; committing there stays their decision.

Never delete anything there; the user's drawings are their data. Only when the user explicitly asks: `artifacts rm ID [VIEW]`
/ `artifacts project rm NAME` move things to `workspace/.trash` (`artifacts trash`, `artifacts restore ENTRY`).

## View types

| Need | File | Notes |
|---|---|---|
| Exploration, review, explainer, calculator, dashboard, comparison | `name.html` | **The default.** See [HTML pages](#html-pages) |
| Block, SoC, bus or pipeline diagram the user may rearrange | `name.drawio` | Edited in place in the viewer. See [Diagrams](#diagrams) |
| Pipeline stages, cycles and registers | `src/x.pipe.yaml` → `name.drawio` | `python3 scripts/pipeline2drawio.py src/x.pipe.yaml -o name.drawio` |
| Animated cycle model, test basis | `name.sim.py` (a shim) | See [Hardware models](#hardware-models) |
| Timing and handshakes | `name.wave.json` | Generated by `artifacts wave` when a model exists. See [Waveforms](#waveforms) |
| RTL structure | `rtl/*.sv` + `artifacts rtl` | Shown inside the model player. See [RTL and schematics](#rtl-and-schematics) |
| A page for the user to draw / write on | (the user adds it with **+**) | Grid letter pages; see [Handwriting and LaTeX](#handwriting-and-latex) |
| Notes for the user to read | `name.md` / `name.tex` | Rendered with KaTeX |
| Plots, figures | `name.png` / `name.svg` | |

No Mermaid or Graphviz: the user prefers draw.io. Diagrams inside an HTML page are hand-drawn inline SVG.

## HTML pages

Pages follow the claude.ai artifact rules, so one can be published there unchanged (claude-artifacts MCP
`publish_files`) and a claude.ai artifact can be pulled in (`read_artifact`, save as `name.html`). If that MCP is
available, `guide(topic="design")` / `guide(topic="diagrams")` hold the full rules. The essentials:

- **One self-contained document**: `<!DOCTYPE html>`, a two-to-four-word `<title>`, a `width=device-width`
  viewport meta, inline CSS/JS/data. Libraries only from cdnjs.cloudflare.com, cdn.jsdelivr.net/npm, unpkg.com,
  cdn.plot.ly; fonts only from Google Fonts. It may fetch sibling files (`src/data.csv`) by relative path.
- **Sandbox**: no alert/confirm/prompt, no downloads (offer a Copy button), handle forms in script.
- **Tabs route on `#name`** (shown on load and on `hashchange`). The viewer keeps a separate drawing layer per
  hash, and snapshots can reproduce hash tabs. Use this for every page with more than one view.
- **Theme**: the viewer sets `data-theme="light"` on `<html>`. Support light, dark and unset with `light-dark()`
  colour variables and an explicit body background.
- **Layout**: shown 1280px wide (`<meta name="artifacts:width" content="1600">` to change). Height is measured
  from `body`, so let content set it. Still work at 400px: `minmax(0,1fr)`, `min-width:0`, wide things in
  `overflow-x:auto`.
- **Snapshots render at load**: draw what's visible at load synchronously or from inline data, never after a
  `setTimeout` or fetch.
- **Design**: a great newspaper's graphics desk. The finding is the title ("64 lanes hit the bandwidth roof at
  13 GOPS"), key figures with units in one ruled row, the main chart complete in the first screen, then the
  controls that drive every graphic. Charts at real pixel size (SVG redrawn from `clientWidth` in a
  ResizeObserver; HTML rows for bars), marks labelled directly, one accent colour on what matters. Hardware look:
  Sofia Sans Condensed 800 + Instrument Sans, white/black with vermilion `#ff4a1c` as the one chart mass (dark:
  vermilion on `#120d0b`).
- **Substance**: real units and part numbers (DSP48E1, RAMB36E1, HP ports, MHz), derived figures, presets and
  reset. Mark example numbers once. Never invent measurements.
- **Leave out**: tracked-capital eyebrows, 01/02/03, accent bars on cards, purple gradients, emoji icons,
  slogans, theme switches, filler.
- **Code**: script wrapped in `{ }`, last in `<body>`, declare before use, escape loaded text; ~240-320 lines.

`examples/lane-sizing.html` is a worked example (a roofline explorer with hash tabs).

## Diagrams

**Inside HTML**: hand-author inline `<svg viewBox>`. Draw the mechanism, not its name: the path a transfer takes
and the boundary it crosses; when comparing options, draw the difference. **Label every arrow** ("AXIS 64b",
"IRQ"), arrowheads as `<marker>`s, 11-13px text, sentences in the `<figcaption>`, aligned to a grid,
`currentColor` ink plus one hue for the element under discussion.

**draw.io** (`scripts/drawio.py`, importable as `drawio` after `install.sh`):

```python
from drawio import Diagram                     # or sys.path.insert(0, "~/Desktop/projects/artifacts/scripts")
d = Diagram("SoC")
ps = d.group("ps", "PS · Cortex-A9", 0, 40, 300, 300)
d.box("cpu", "Cortex-A9 ×2", 20, 50, 150, 60, kind="ctrl", parent=ps)   # coords inside a group are relative
d.box("dma", "AXI DMA", 400, 90, 160, 60, kind="bus")
d.edge("cpu", "dma", "AXI-Lite", kind="ctrl", exit=(1, .5), entry=(0, .5))
d.save(f"{artifact_dir}/soc.drawio")
```

Box kinds `logic dsp mem ctrl fifo io bus reg ext note mux op clock`; edge kinds `data ctrl feedback bus clock`.
Rows and columns so edges run straight, explicit `exit`/`entry`, feedback routed below with `points=[...]`
(`examples/soc_drawio.py`). Uncompressed XML with stable cell ids. The user edits `.drawio` views in place:
read the current file with `artifacts dump ID VIEW` before changing it and keep their layout.

## Hardware models

A model is a Python class on `artsim` (`scripts/artsim.py`, one stdlib-only file; importable after
`install.sh`). The same class animates in the viewer (sliders for every param, play/step/scrub, pipeline lanes,
occupancy chart, Signals, memories, events, failed-check jumps, a detailed schematic) and is the test basis
(pytest imports it, `--check` exits non-zero on failure, `--vectors DIR` writes `$readmemh` files, cocotb can
use it as a scoreboard).

**Where it lives**: the model and its tests belong in the user's repo next to the RTL
(`<repo>/model/fifo_model.py`, `<repo>/model/test_fifo_model.py`). The artifact holds only a shim:
`artifacts new "FIFO model"` (from the repo), then `artifacts link-model ID <repo>/model/fifo_model.py FifoModel`
(writes `fifo_model.sim.py`, runs it once, prints the check summary).

```python
from artsim import Model, Param, run_cli

class SkidFifo(Model):
    name = "AXIS skid FIFO"
    doc = "depth-N FIFO with registered tready"
    stages = ["IN", "MEM", "OUT"]                  # optional: pipeline lanes + occupancy chart
    max_cycles = 300                               # keep it <= 1000 so the viewer stays snappy
    rtl_top = "skid_fifo"                          # optional: RTL schematic from `artifacts rtl`
    rtl = {"s.tvalid": "s_tvalid"}                 # optional: probe name -> RTL net, when they differ
    params = {"depth": Param(4, 1, 32, doc="entries"),
              "p_valid": Param(0.7, 0.0, 1.0, step=0.05, doc="P(s_tvalid)"),
              "p_ready": Param(0.6, 0.0, 1.0, step=0.05, doc="P(m_tready)"),
              "seed": Param(1, doc="stimulus seed")}         # a *seed* param gets a Randomize button

    def reset(self):                               # params are attributes; self.rng is seeded from `seed`
        self.mem, self.sent, self.recv = [], 0, 0

    def step(self, c):                             # ONE clock: record this edge, then compute next state
        v = self.rng.random() < self.p_valid
        r = self.rng.random() < self.p_ready
        self.probe("s.tvalid", v, width=1); self.probe("m.tready", r, width=1)
        self.probe("count", len(self.mem), width=6, fmt="dec")
        self.probe("m.tdata", self.mem[0] if self.mem else None, width=8, token=self.mem[0] if self.mem else None)
        self.array("mem", self.mem + [None] * (self.depth - len(self.mem)))
        self.occupy("MEM", self.mem[0] if self.mem else None, f"d{self.mem[0]}" if self.mem else None)
        if r and self.mem:
            x = self.mem.pop(0)
            self.check(x == self.recv, f"order: got d{x}, want d{self.recv}")
            self.vector_out(data=x); self.recv += 1
        if v and len(self.mem) < self.depth:
            self.mem.append(self.sent); self.vector_in(data=self.sent); self.sent += 1

    def done(self):
        return self.recv >= 64

if __name__ == "__main__":
    run_cli(SkidFifo)
```

Rules that make it both a good animation and a good reference:

- **Cycle discipline**: in `step`, first `probe` / `occupy` / `array` the values *at* this edge, then compute
  next state from current state only (build `new_*`, then assign all), like non-blocking assignments.
- **Name probes after the RTL** (`s_axis.tvalid`, `acc`, `u_add.sum` for a net inside instance `u_add`), or map
  them with `rtl = {...}`: that is how values land on the schematic's wires.
- **Beats**: `occupy(stage, id, label)` with one stable id per transaction; `probe(..., token=id)` on every
  datapath value (tdata, products, sums, outputs) with the same id. Tokens colour Signals and animate along the
  schematic from register to register. `None` is a bubble.
- **Self-checks** against a separate pure reference function, with actual/expected in the message. An
  `inject_bug` param proves the checks work.
- **All randomness from `self.rng`**, so a seed reproduces a failure in the viewer, pytest and RTL sim.
- **Vectors**: `vector_in` / `vector_out` once per handshake, in RTL bit packing.
- `probe` widths: `width=1` draws a bit, wider draws bus boxes; `fmt` is `hex` (default), `dec`, `signed`,
  `bin`, `enum` (strings such as FSM states).
- Optional `diagram = "x.svg"`: an SVG next to the model bound with `data-fill/-stroke/-text/-show/-class/
  -opacity/-transform` expressions (`v('sig')`, `s('STAGE')`, `a('arr')`, `c`, `hex(x)`, `color(token)`), for a
  conceptual picture **on top of** the schematic, never instead of it (`examples/models/mac_pipe.svg`).

Tests on the same class:

```python
@pytest.mark.parametrize("seed", range(20))
def test_against_reference(seed):
    m = SkidFifo(seed=seed); m.run(cycles=5000)
    assert not m.failures, m.failures[:3]
```

`python model.py --vectors build/vec -p seed=3` writes `in_<field>.hex` / `out_<field>.hex` + `vectors.json`.
`artifacts run ID VIEW -p seed=3 --check` re-runs it from the artifact. When the user reports a failure from the
viewer, their params are in `sim/<view>.last.json`: reproduce with exactly those. Reference example:
`examples/models/` (mac_pipe.py, test_mac_pipe.py, mac_pipe.svg) with `examples/rtl/mac_pipe.sv`.

## Waveforms

Waveforms of modelled behaviour are **generated, never written by hand**, so they match the model 1:1.

- The player's Signals section is WaveDrom lanes made by `scripts/trace2wave.py` from the run itself
  (`trace["wave"]`, deterministic), with a **Copy WaveDrom JSON** button.
- A timing diagram as its own view (for a doc, review or spec figure):
  `artifacts wave ID [VIEW] -p seed=3 --from 10 --to 40 [--signals in.tvalid,acc] [-o handshake]`.
  The file records model, params, cycle range and a digest of the model sources. The viewer shows it
  read-only and flags it **stale** (model changed) or **hand-edited**.
- `artifacts wave ID --check` regenerates every generated waveform and exits 1 if any no longer matches.
- To change a figure, change the model or its probes and regenerate. Probe exactly the signals you want shown.
- Hand-written WaveDrom (`name.wave.json`) only for protocols nothing models yet: standard WaveDrom JSON,
  `"head": {"text": "...", "tick": 0}` for cycle numbers, `node`/`edge` for labelled arrows, `["group", ...]`
  for buses. The user edits hand-written ones too: edit in place, never revert their changes.

## RTL and schematics

Hardware diagrams must be **detailed**: every register (with enable and reset), every mux with its select,
every operator with its width, memories with their ports, FSMs, instances, bus widths on wires. A box
labelled "MAC" is not a schematic. The model player's **Structure** section draws this, with live values from
the probes and beats animating along the datapath; click an instance to open it.

**From RTL, through slang** (preferred whenever RTL exists, even partial):

1. Put the sources in `<artifact>/rtl/` (or pass paths), then
   `artifacts rtl ID --top TOP [--drawio] [--scaffold] [-- -G LANES=8 -I inc -D SYNTH -f files.f]`.
   This elaborates with pyslang (in `artifacts/.rtl-venv`; set up with
   `python3 -m venv .rtl-venv && .rtl-venv/bin/pip install -r requirements-rtl.txt`) and writes:
   - `rtl/TOP.md`: hierarchy, ports, parameters, registers, FSMs with transitions, dataflow order and latency.
     **Read it before writing the model.**
   - `rtl/TOP.json`: the same plus one schematic per module (procedural code symbolically executed into mux
     trees, loops with constant bounds unrolled, memories detected; anything else shown as an honest code block).
   - `rtl/MODULE.schematic.drawio` per module; `--drawio` adds the top schematic as a view; `--scaffold` writes
     an artsim skeleton.
2. Fix every `error:` slang prints and report its warnings to the user (sign / width mismatches are often bugs).
3. Link the model: `rtl_top = "TOP"`, probes named after nets or mapped with `rtl = {...}`. Ports of submodules
   pick up values through their parent's connection automatically. The RTL files also appear in the Code tab.

**Without RTL**: give the model a `schematic(self)` returning `scripts/schematic.py`'s `Schematic`, drawn at
the real micro-architecture level, with probe names as `net=` so values and beats show:

```python
from schematic import Schematic
def schematic(self):
    s = Schematic("mac_pipe")
    s.port("s_act", "in", 32); s.port("m_tdata", "out", 8, signed=True)
    for i in range(self.lanes):
        s.slice(f"a{i}", f"[{8*i+7}:{8*i}]", 8); s.wire("s_act", f"a{i}", net="in.tdata")
        s.op(f"mul{i}", "×", 16, signed=True); s.wire(f"a{i}", f"mul{i}", pin="a")
        s.reg(f"prod{i}", 16, en="advance"); s.wire(f"mul{i}", f"prod{i}", pin="d")
    s.mux("sat", 8, inputs=["127", "-128", "r[7:0]"], sel="r>127 / r<-128")
    return s
```

Node kinds: `port reg mux op const slice concat mem fsm inst logic`; `wire(src, dst, pin=, out=, net=, width=)`.

## Reading the user's feedback

Everything the user does lands as files next to the artifact; the server needn't run.

1. **`artifacts look`** prints the user's latest drawings (newest first; `--all`, or `artifacts look ID [VIEW]`)
   as absolute image paths. **Open every listed image before answering**: each is the view exactly as the user
   saw it (HTML tab, model frame, waveform, diagram, page) with their ink flattened on top. The drawings are the
   instructions. If a composite is stale or missing, wait a few seconds and run it again.
2. `artifacts inbox [--project P] [--artifact ID] [--since ISO]`: what changed (drawing saves with view and
   tab, pastes, comments, draw.io `edit`s, model `sim-run`s with params and failures, LaTeX conversions).
3. `artifacts feedback ID` prints `FEEDBACK.md`: comments, every drawing layer (stroke summary, text notes with
   coordinates, the model frame drawn on), model runs, pastes, LaTeX pages.
4. Images: `sketch/<view>[#tab].composite.png` (view + ink), `sketch/<layer>.png` (ink only),
   `pastes/*.png` (screenshots the user pasted: datasheet tables, waveforms, figures).
5. **draw.io edits**: `artifacts dump ID VIEW` and compare with what you generated; keep their layout.
   **Hand-written WaveDrom edits**: build on the file as it is now.
6. **Model runs**: `sim/<view>.last.json` has the params and trace; reproduce with
   `artifacts run ID VIEW -p ... --check` before changing the model or RTL.
7. **Interpret** in hardware-review terms: crossed out = remove; circled = question or problem; arrow A→B =
   connect, move or reroute; text = instruction; highlighter = critical path or emphasis. If ambiguous, say
   what you think it means and ask before a large change.
8. **Respond with a new version** (see [Revising](#revising)) and go through the annotations one by one.

Stroke vectors: `sketch/<layer>.json`, in view pixel coordinates (origin top-left; outside 0..width/height is
the margin). Tools: `pen`/`highlighter` (`points [x, y, pressure]`), `line`/`arrow` (`from`, `to`),
`rect`/`ellipse` (`x, y, w, h`), `text` (`x, y, text, size`).

## Handwriting and LaTeX

Drawing pages are US-letter grids (816 x 1056 px per page). Writing past the bottom edge adds a page (page k
spans y = (k-1)*1056 .. k*1056). The viewer's **Handwriting | LaTeX** switch converts the whole page:

- Output `tex/<page>.tex` (one compilable article for all pages); images it read `tex/<page>.png`,
  `tex/<page>-p2.png`, ...; status `tex/<page>.json`; event `latex-page`. Backends: Anthropic API if configured,
  else the local Claude Code CLI (`scripts/hw2latex.py --list` shows which work).
- Drawings become figures of the real ink: the converter marks each with
  `%%FIGURE page=<n> box=<x0>,<y0>,<x1>,<y1> caption=<...>` (fractions of that page image) and
  `scripts/sketchfig.py` snaps it to the strokes, renders `tex/<page>-fig<k>.png` and inserts `\includegraphics`.
- Asked to fix or extend a page's LaTeX: edit `tex/<page>.tex` directly (keep it compilable and keep the figures;
  never redraw a sketch as text). The viewer picks it up live. If a conversion failed, read the page images in
  order and write the `.tex` yourself (join text across page breaks; `\newpage` only where a page clearly
  starts something new).
- Older region captures: `artifacts ink --pending` lists them; read each PNG and save with
  `artifacts set-latex ID ink-NNN '\frac{a}{b}'` (LaTeX only, no delimiters; `aligned` for several lines).

## Revising

- **Never overwrite a view the user has drawn on** (`artifacts show ID` lists drawings): their strokes are in
  pixel coordinates of the old render. Write `name-v2.html` / `.drawio`, make it main, keep the old one.
- Hand-written `.wave.json` and `tex/*.tex` are shared sources: edit in place. Generated waveforms: regenerate.
- Views without drawings can be edited in place; the viewer reloads them live and keeps camera and tab.

---------------------------------------------------------------------------------------------------------------

# Part 2: developing this repo

- `server.py`: stdlib HTTP server; routes in `H.route` / `H.dispatch`. `/view/<id>/<file>` serves iframe views
  (HTML with `static/bridge.js` injected, the draw.io page, the model player, the WaveDrom editor). Composites
  for iframe views come from a background Firefox screenshot (`artlib.make_frame_composite`).
- `scripts/artlib.py`: all workspace and file-layout logic, shared by server and CLI. Change the layout only
  here. Ids are unique across projects and `art_dir(id)` finds the project. Project dirs may be symlinks into
  repos; `ensure_layout()` migrates old layouts by moving, never deleting.
- `artifacts`: the CLI (`artifacts guide` prints this file's sections).
- Models: `scripts/artsim.py` (stdlib only; projects import it). `scripts/trace2wave.py` is the only waveform
  generator (trace → WaveDrom, deterministic: no `hash()`, no time). artsim embeds its output as
  `trace["wave"]`; the player (`static/wavelane.js`) and `artifacts wave` both use it, so they cannot disagree.
- RTL: `scripts/rtl.py` + `scripts/rtl_schematic.py` run under pyslang in `.rtl-venv/` (gitignored), started by
  `artifacts rtl`. `scripts/schematic.py` (stdlib) is the schematic format and layout, also used by models'
  `schematic()`; `static/schematic.js` draws it in the player.
- Diagrams and LaTeX: `scripts/drawio.py`, `scripts/pipeline2drawio.py`, `scripts/hw2latex.py`,
  `scripts/sketchfig.py`.
- Front end (vanilla JS, no build): `static/app.js` (viewer), `static/player.html|js` (model player),
  `static/wave.html|js`, `static/drawio.html` + `drawio-edit.js`, `static/doc.html` (Markdown/LaTeX screenshots).
  Libraries from `/vendor/*` (`vendor.sh`, else a CDN redirect).
- **Access**: the editor (whole app, all writes) only for this machine (loopback client + Host) or an editor-key
  cookie (`/key/<key>`, key in `workspace/.editor-key`). Per-artifact URLs `/e/<token>/?s=<state>#view/tab`
  (editor) and `/v/<token>/...` (viewer) are identical but for the letter; tokens (`workspace/shares.json`)
  name the artifact and never grant editing. `H.route_viewer` serves one artifact read-only, never `sketch/`,
  `ink/`, `sim/`, comments or paths; model runs there are not saved. New editor routes are protected
  automatically; anything a viewer should reach must be added to `route_viewer` explicitly.
- **Security invariants**: writes need the `X-Artifacts: 1` header; uploads can never create `.py` files
  (`artlib.UPLOAD_KINDS`); agent HTML runs sandboxed without same-origin. JSON the server may read concurrently
  is written through `artlib.atomic_write`.
- `workspace/` is user data (gitignored except `workspace/README.md`): never commit, push or delete artifacts or
  drawings. Test with a scratch workspace:
  `ARTIFACTS_WORKSPACE=<scratch dir> python3 server.py --port 8799`.
- **This file is the agent contract.** If you change the file layout, CLI, artsim API or a viewer behaviour
  agents rely on, update Part 1 in the same change. `.claude/skills/artifacts/SKILL.md` only points here.
