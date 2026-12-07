---
name: artifacts
description: Work with the user's local `artifacts` viewer. Use whenever the user asks for a diagram, page, explainer, comparison, dashboard, draw.io / block / SoC / pipeline diagram, timing diagram or waveform, or says "put it in artifacts"; wants to model, simulate or animate hardware in Python (golden model, test vectors, cocotb scoreboard) or see detailed RTL structure (slang schematics); says "look at what I drew / my markup / I annotated it / I changed the diagram / I ran the model"; or asks to convert handwriting or fix the LaTeX of a drawing page.
---

# artifacts

The full contract is `~/Desktop/projects/artifacts/AGENTS.md`. Read the sections you need before acting:

- `artifacts guide` prints all of it; `artifacts guide TOPIC` prints one section. Topics: `quick` (start), `cli`,
  `workflow`, `views`, `html`, `diagrams`, `models`, `waveforms`, `rtl`, `feedback`, `latex`, `revising`.
- CLI: `artifacts` (or `~/Desktop/projects/artifacts/artifacts`); `artifacts` alone lists commands; `artifacts help CMD` shows examples; `--json` on any command; errors say `error:` + `hint:`.

Non-negotiables (details in AGENTS.md):

- Feedback: run `artifacts look` and open every image it lists before answering.
- Waveforms of modelled behaviour come from `artifacts wave`, never by hand.
- Hardware diagrams are detailed schematics (`artifacts rtl` or a model `schematic()`), never vague boxes.
- Never overwrite a view the user drew on: write `name-v2.*`. Never delete anything in the workspace.
- Snapshot (`artifacts snapshot ID VIEW -o /tmp/x.png`) and look before reporting.
