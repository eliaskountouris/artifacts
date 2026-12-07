# artifacts

A local viewer for agent-made project artifacts, with a drawing layer on top. Agents write the artifacts and you
use them, draw on them, paste screenshots next to them and handwrite math. Everything lands as plain files that
agents read back.

- **New pages** from the + after the view tabs: blank canvas, draw.io diagram, timing diagram, HTML page or notes.
- **Model code**: a model view has Simulation / Code tabs; Code shows the model, its tests and the view file,
  read-only (and you can draw on it).
- **Search**: every artifact can carry a description and a `README.md` (⋯ in the viewer). The browser's search
  bar and `artifacts search WORDS` match title, description, tags, README, page names and notes.
- **Share**: an open artifact's address is `/e/<token>/…` and always holds exactly what you see (page, tab, scroll,
  model params and cycle). Change the `e` to `v` and it's a **viewer link**: read-only, that artifact only, no
  tools or navigator. `/e/` URLs only edit on this machine or a browser signed in once with your sign-in link
  (Share box). `artifacts serve --lan` makes them reachable on your network;
  `artifacts link ID [--editor] [--revoke]` prints them. Viewers can re-run a model with other params, but those
  runs aren't saved.
- **Organize**: All / Pinned / Recent / Archived lists, sort, filter by page kind or tag, grid or list, pin (★),
  archive (hides), right-click a card to rename, tag, move, copy its viewer link or delete. Right-click a
  project or a page tab to delete it. Deleting moves it to `workspace/.trash`: Undo in the toast, the Trash
  entry in the sidebar, or `artifacts trash` / `artifacts restore ENTRY` bring it back. Search
  understands `tag:x kind:model is:pinned project:x`; `/` focuses it.
- **Two screens**: a browser (projects on the left, artifact cards with thumbnails and view types, search
  across everything, drag a card onto a project to move it) and a viewer for one artifact (its views as tabs
  along the top, drawing tools on the left, the artifact filling the rest; handwriting→LaTeX, notes for the agent
  and artifact info are popovers in the top bar).
  Back with ← or Backspace.
- **Projects**: a project holds many artifacts, and each artifact mixes pages, models, waveforms, diagrams,
  images and LaTeX. A project is a directory of artifacts
  (`workspace/projects/<name>/`). Agents working in a git repo get a project *named after* that repo
  automatically; the artifacts still live in the local `workspace/`, which is gitignored and never pushed
  (see `workspace/README.md`). Opt-in per project: `artifacts project new NAME --link <repo>/artifacts` makes
  the project a symlink into your own repo so you can version those artifacts with your code.
- **HTML pages** (the main type): exploration pages, design reviews and explainers written to the same rules
  as claude.ai artifacts, so they move both ways.
- **draw.io diagrams**: block, SoC and pipeline diagrams, editable in place. The view is a live draw.io canvas
  (same rendering engine): select, move, resize, double-click to relabel, Ctrl+Z, Ctrl+C/V/D, arrow keys. The
  tool bar's draw.io group inserts blocks, registers, operators, memories, FIFOs, muxes, text, notes, groups and
  connectors, and a bar over the selection applies the hardware styles. Edits autosave to the `.drawio` file.
  Your pen drawings sit on top of the diagram. "Open in draw.io" opens the full draw.io app for anything else.
- **Python hardware models** (`*.sim.py`): an interactive animation with parameter and seed controls, a pipeline
  lane view, an occupancy chart, waveforms and memories. The same class is the golden model for pytest/cocotb
  and exports `$readmemh` vectors.
- **WaveDrom** timing diagrams in an editor: the waveform on top, the WaveDrom source underneath. Edit the
  source (live re-render, autosave) or draw on the waveform and let an agent change it.
- SVG, PNG and Markdown views.
- HTML pages, models and waveforms fill the main area like a web page and scroll normally; your drawing is a
  transparent layer on top. Diagrams and images open on a pan/zoom canvas with a margin for notes.
- **Cursor tool** to use an artifact (sliders, tabs, play buttons). The drawing tools draw on top of it.
- **Drawings per view and per tab**: each `#tab` inside a page and each model frame keeps its own layer.
  Composites ("view + ink" PNGs) are rendered so the agent sees exactly what you saw.
- **Paste** screenshots (Ctrl+V) or drop files. **Handwritten notes** are US Letter pages; their
  **Handwriting | LaTeX** switch converts the whole page into a LaTeX document saved as `tex/<page>.tex`.
  Writing past the bottom edge adds another letter page (or use **+ Page**); all pages convert into one document.
  Conversion runs through your logged-in Claude Code CLI (no API key needed), or the Anthropic API / pix2tex if
  installed (`scripts/hw2latex.py --list`).

Needs Python 3 and Firefox (headless snapshots), plus Pillow and PyYAML. No other dependencies.

## Start

```sh
./artifacts serve            # http://127.0.0.1:8765
examples/make-demo.sh        # one artifact with every view type
./install.sh                 # optional: `artifacts` on PATH, skills in every Claude Code session, `import artsim` anywhere
./vendor.sh                  # optional: JS libs (incl. draw.io viewer) local for offline use
```

The draw.io *editor* loads from embed.diagrams.net (set `ARTIFACTS_DRAWIO_URL` to point at a self-hosted one).
Viewing `.drawio` files works offline after `vendor.sh`.

## Agent side

Agents: **`AGENTS.md`** is the whole contract (any coding agent). `artifacts guide [TOPIC]` prints it or one
section (models, waveforms, rtl, feedback, latex, ...). Claude Code also gets the thin `artifacts` skill and
`CLAUDE.md` imports `AGENTS.md`. In another repo, one line in its AGENTS.md is enough: "Visual artifacts and
hardware models: run `artifacts guide` first."

Tools: `artifacts` (CLI: run it alone for the command overview, `--json` for machine output), `scripts/artsim.py` (model library), `scripts/drawio.py` (diagram builder +
`dump`), `scripts/pipeline2drawio.py` (pipeline YAML → draw.io), `scripts/hw2latex.py`.

Models and RTL:

- **Signals** in the model player are WaveDrom lanes generated from the run by `scripts/trace2wave.py`
  (deterministic), with a *Copy WaveDrom JSON* button. `artifacts wave ID -p seed=3 --from 10 --to 40` writes the
  same thing as a `.wave.json` view with provenance; the viewer flags it stale (model changed) or hand-edited,
  and `artifacts wave ID --check` verifies every generated waveform.
- **Structure** shows a detailed schematic (registers with enable/reset, muxes with selects, operators,
  slices, memories, FSMs, instances, bus widths) with live values and beats animating along the datapath.
  `artifacts rtl ID --top TOP [-- slang args]` elaborates the artifact's `rtl/*.sv` with slang (pyslang in
  `.rtl-venv`: `python3 -m venv .rtl-venv && .rtl-venv/bin/pip install -r requirements-rtl.txt`) into `rtl/TOP.json|md`; a
  model opts in with `rtl_top = "TOP"`. Models without RTL can return a `schematic()`.

## Workspace layout

```
workspace/events.jsonl                  your actions            -> artifacts inbox
workspace/projects/<project>/           one directory per project (or a symlink to <repo>/artifacts)
  project.json                          title, description, repo
workspace/projects/<project>/<id>/      one artifact (ids are unique across projects)
  artifact.json                         title, description, main view
  README.md                             optional: what / why / keywords (searched, edited via ⋯)
  *.html *.drawio *.sim.py *.wave.json *.svg *.png *.md      views
  src/                                  data, generators (not shown)
  pastes/                               pasted screenshots (views)
  sketch/<view>[#tab].json|png|composite.png                 your drawings
  sim/<view>.last.json                  your last model run (params + trace)
  ink/ink-NNN.png|tex                   handwriting + LaTeX
  comments.md, FEEDBACK.md              your notes; digest of everything -> artifacts feedback ID
```

Projects from the CLI: `artifacts projects`, `artifacts project new NAME [--link DIR]`, `artifacts ls --project
NAME`, `artifacts mv ID PROJECT`. In the viewer: "＋ new" in the browser's project list, drag a card onto a
project (or use ⋯ in the viewer's top bar) to move an artifact.

## Viewer keys

| Key | Action | Key | Action |
|---|---|---|---|
| C / Esc | cursor: use the artifact | V / Space-drag | pan |
| P, H | pen, highlighter | E / right-drag | erase strokes |
| L, A | line, arrow (Shift = 45°) | R, O | rectangle, ellipse |
| T | text note | S | select / move / Delete |
| 1–7, [ ] | colour, width | X | hide drawings |
| 0, Ctrl+wheel | fit, zoom (canvas views) | Ctrl+Z / Ctrl+Shift+Z | undo / redo |
| Backspace | back to the browser | | |

Shortcuts work even while focus is inside an artifact, unless the artifact itself uses that key. With a pen
tablet, touch pans.

## Security

The server binds to 127.0.0.1, checks the Host header and requires an `X-Artifacts` header on every write, so
other websites can't drive it. HTML pages run in an opaque-origin sandbox. Model views (`*.sim.py`) run Python
on your machine when opened. They can only be added through the filesystem or CLI, never uploaded over HTTP.

## Limitations

- Page views (HTML, models, waveforms) are as wide as the window, so if you resize the window the page reflows and earlier drawings can sit slightly off. The saved composite always matches the width
  you drew at.
- Snapshots and composites capture an HTML page at load (plus its `#tab`), not later interaction state such as a
  moved slider. Model composites do reproduce the drawn frame.
- If an agent regenerates a view you've drawn on, your strokes may drift. The skills tell agents to write
  `*-v2.*` instead of overwriting.
