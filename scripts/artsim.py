"""artsim: cycle-based Python hardware models that animate in the artifacts viewer and double as golden models
for tests. Single file, stdlib only: copy it into a project or `import` it via PYTHONPATH (install.sh adds it).

Write a model:

    from artsim import Model, Param, run_cli

    class MacPipe(Model):
        name = "INT8 MAC pipeline"
        stages = ["FETCH", "MAC", "REDUCE", "OUT"]           # optional: enables the pipeline animation
        params = {"lanes": Param(4, 1, 64, doc="DSP lanes"),
                  "stall": Param(0.1, 0.0, 0.9, step=0.05, doc="P(tready low)"),
                  "seed": Param(1)}
        diagram = "mac.svg"   # optional custom SVG next to the script, elements bound with data-* attributes

        def reset(self):            # build state from self.lanes, self.stall, ...
            ...
        def step(self, cycle):      # advance ONE clock; record what the viewer should show
            self.probe("in.valid", v, width=1)
            self.occupy("MAC", token_id, label="x3")         # token in a stage this cycle
            self.array("fifo", list_of_values, width=8)      # memory / FIFO contents
            self.event("stall: tready low")
            self.probe("acc", acc, width=18, token=beat)       # token = which beat this is: animates the datapath
            self.check(out == ref, f"out={out:#x} ref={ref:#x}")
            self.vector_in(act=a); self.vector_out(out=o)   # test vectors for an RTL testbench
        def done(self):             # optional early stop (default: run max_cycles)
            return self.outputs_seen >= self.n

    if __name__ == "__main__":
        run_cli(MacPipe)

Use it:
    model.py --describe                       parameter schema (the viewer builds sliders from it)
    model.py -p lanes=8 -p stall=0.3          run, print trace JSON (the viewer animates it)
    model.py --check                          run, exit 1 if any self-check failed (CI / pytest)
    model.py --vectors out/                   write $readmemh vectors: out/in_<field>.hex, out/out_<field>.hex
    In tests:   m = MacPipe(lanes=8); m.run(); assert not m.failures
"""
from __future__ import annotations

import argparse
import inspect
import json
import math
import random
import sys
from pathlib import Path

__all__ = ["Model", "Param", "run_cli"]
# Detailed structure: give the model `rtl_top = "<module>"` after `artifacts rtl` (slang-extracted schematic), or a
# `schematic(self)` method returning scripts/schematic.py's Schematic. Both render registers, muxes and operators
# with live values; probe(..., token=) animates beats along the datapath.

JS_SAFE = 2 ** 53


class Param:
    def __init__(self, default, lo=None, hi=None, step=None, choices=None, doc=""):
        self.default, self.lo, self.hi, self.step, self.choices, self.doc = default, lo, hi, step, choices, doc

    def schema(self):
        t = "bool" if isinstance(self.default, bool) else "int" if isinstance(self.default, int) else \
            "float" if isinstance(self.default, float) else "str"
        d = {"default": self.default, "type": t, "doc": self.doc}
        for k in ("lo", "hi", "step", "choices"):
            if getattr(self, k) is not None:
                d[k] = getattr(self, k)
        return d

    def coerce(self, v):
        if isinstance(self.default, bool):
            return v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
        if isinstance(self.default, int):
            v = int(float(v))
        elif isinstance(self.default, float):
            v = float(v)
        else:
            v = str(v)
        if self.lo is not None and v < self.lo:
            v = type(v)(self.lo)
        if self.hi is not None and v > self.hi:
            v = type(v)(self.hi)
        if self.choices and v not in self.choices:
            raise ValueError(f"{v!r} not in {self.choices}")
        return v


def _jsonable(v):
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, int):
        return v if abs(v) < JS_SAFE else hex(v)
    if isinstance(v, float):
        return v if math.isfinite(v) else str(v)
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    return str(v)


class Model:
    name = "model"
    doc = ""
    params: dict[str, Param] = {}
    stages: list[str] = []
    max_cycles = 200
    clock_mhz: float | None = None
    diagram: str | None = None      # SVG file next to the model's .py: custom animated view (data-* bindings)

    def __init__(self, **overrides):
        unknown = set(overrides) - set(self.params)
        if unknown:
            raise TypeError(f"unknown params: {sorted(unknown)}")
        self.values = {}
        for k, p in self.params.items():
            v = p.coerce(overrides[k]) if k in overrides else p.default
            self.values[k] = v
            setattr(self, k, v)
        self.rng = random.Random(self.values.get("seed", 0))

    # ---------------------------------------------------------------- override these
    def reset(self):
        pass

    def step(self, cycle: int):
        raise NotImplementedError

    def done(self) -> bool:
        return False

    # ---------------------------------------------------------------- recording API (call inside step)
    def probe(self, name: str, value, width: int | None = None, fmt: str | None = None, token=None):
        """A signal value this cycle. width=1 draws a digital wave; wider values draw bus boxes.
        fmt: 'hex' | 'dec' | 'bin' | 'signed' | 'enum' (display hint).
        token: which beat / transaction this value belongs to (same id as occupy()). The schematic colours the
        wires carrying it and animates it moving from register to register. Name probes like the RTL signal
        (`acc`, or `u_add.sum` for a submodule net) so they land on the RTL schematic's wires."""
        self._frame["v"][name] = _jsonable(value)
        if token is not None:
            self._frame["t"][name] = _jsonable(token)
        s = self._signals.get(name)
        if s is None:
            s = self._signals[name] = {"name": name, "width": width, "fmt": fmt}
        if width:
            s["width"] = width
        elif isinstance(value, bool):
            s["width"] = 1
        elif isinstance(value, int) and not s.get("width_fixed"):
            s["width_auto"] = max(s.get("width_auto", 1), value.bit_length() or 1)
        if fmt:
            s["fmt"] = fmt

    def occupy(self, stage: str, token, label: str | None = None):
        """Token (an id: int/str) sits in `stage` this cycle. Same id = same colour across stages."""
        if stage not in self.stages:
            raise KeyError(f"stage {stage!r} not in {self.stages}")
        self._frame["s"][stage] = None if token is None else {"id": _jsonable(token), "label": label or str(token)}

    def array(self, name: str, values, width: int | None = None, labels=None):
        """A memory / FIFO / register-file snapshot this cycle (list of values; None = empty slot)."""
        self._frame["a"][name] = _jsonable(list(values))
        meta = self._arrays.setdefault(name, {"name": name, "width": width})
        if labels:
            meta["labels"] = list(labels)

    def event(self, msg: str, level: str = "info"):
        self._frame["e"].append({"msg": str(msg), "level": level})

    def check(self, cond, msg: str = "") -> bool:
        ok = bool(cond)
        rec = {"c": self.cycle, "ok": ok, "msg": str(msg)}
        self.checks.append(rec)
        if not ok:
            self.failures.append(rec)
        return ok

    def vector_in(self, **fields):
        self._vec_in.append({k: int(v) for k, v in fields.items()})

    def vector_out(self, **fields):
        self._vec_out.append({k: int(v) for k, v in fields.items()})

    # ---------------------------------------------------------------- running
    def run(self, cycles: int | None = None) -> dict:
        self.cycle = 0
        self.checks, self.failures = [], []
        self._signals, self._arrays, self._frames = {}, {}, []
        self._vec_in, self._vec_out = [], []
        self.rng = random.Random(self.values.get("seed", 0))
        self.reset()
        limit = cycles or self.max_cycles
        for c in range(limit):
            self.cycle = c
            self._frame = {"c": c, "v": {}, "t": {}, "s": {}, "a": {}, "e": []}
            self.step(c)
            self._frames.append(self._frame)
            if self.done():
                break
        return self.trace()

    def _schematic(self):
        """Detailed structure declared by the model (schematic() returning a schematic.Schematic or dict)."""
        fn = getattr(self, "schematic", None)
        if not callable(fn):
            return None
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            import schematic as _sch
            s = fn()
            if s is None:
                return None
            return s.to_json() if hasattr(s, "to_json") else _sch.place(dict(s))
        except Exception as e:  # noqa: BLE001 - a broken diagram must not break the run
            return {"error": f"schematic(): {type(e).__name__}: {e}", "nodes": [], "edges": []}

    def _diagram_svg(self):
        if not self.diagram:
            return None
        p = Path(inspect.getfile(type(self))).resolve().parent / self.diagram
        return p.read_text() if p.exists() else f'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="40"><text x="8" y="24">diagram not found: {p}</text></svg>'

    def trace(self) -> dict:
        sigs = []
        for s in self._signals.values():
            w = s.get("width") or s.get("width_auto") or 1
            sigs.append({"name": s["name"], "width": w, "fmt": s.get("fmt") or ("bin" if w == 1 else "hex")})
        out = {
            "format": "artsim/1",
            "meta": {"name": self.name, "doc": self.doc, "params": self.values, "clock_mhz": self.clock_mhz,
                     "cycles": len(self._frames), "diagram": self.diagram,
                     "diagram_svg": self._diagram_svg(), "schematic": self._schematic(),
                     "rtl_top": getattr(self, "rtl_top", None), "rtl_map": getattr(self, "rtl", None)},
            "stages": list(self.stages),
            "signals": sigs,
            "arrays": list(self._arrays.values()),
            "frames": self._frames,
            "checks": self.checks,
            "summary": {"checks": len(self.checks), "failures": len(self.failures),
                        "first_failure": self.failures[0] if self.failures else None,
                        "vectors_in": len(self._vec_in), "vectors_out": len(self._vec_out)},
        }
        # the Signals section is drawn from this, by the one deterministic generator (see trace2wave.py)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import trace2wave
        out["wave"] = trace2wave.wavedrom(out)
        return out

    def write_vectors(self, outdir) -> list[Path]:
        """Write one $readmemh file per field: in_<field>.hex / out_<field>.hex, plus vectors.json."""
        out = Path(outdir)
        out.mkdir(parents=True, exist_ok=True)
        written = []
        for prefix, rows in (("in", self._vec_in), ("out", self._vec_out)):
            fields = sorted({k for r in rows for k in r})
            for f in fields:
                vals = [r.get(f, 0) for r in rows]
                bits = max([v.bit_length() for v in vals] + [1])
                digits = max(1, math.ceil(bits / 4))
                p = out / f"{prefix}_{f}.hex"
                p.write_text("".join(f"{v & ((1 << (digits * 4)) - 1):0{digits}x}\n" for v in vals))
                written.append(p)
        (out / "vectors.json").write_text(json.dumps(
            {"model": self.name, "params": self.values, "in": self._vec_in, "out": self._vec_out}, indent=1))
        written.append(out / "vectors.json")
        return written

    @classmethod
    def describe(cls) -> dict:
        return {"name": cls.name, "doc": cls.doc, "stages": cls.stages, "max_cycles": cls.max_cycles,
                "params": {k: p.schema() for k, p in cls.params.items()}, "diagram": cls.diagram}


def run_cli(model_cls, argv=None):
    ap = argparse.ArgumentParser(description=f"{model_cls.name}: artsim model")
    ap.add_argument("--describe", action="store_true", help="print parameter schema as JSON")
    ap.add_argument("-p", "--param", action="append", default=[], metavar="NAME=VALUE")
    ap.add_argument("--params", help="JSON object of parameter values")
    ap.add_argument("--cycles", type=int)
    ap.add_argument("--trace", help="write trace JSON here (default: stdout)")
    ap.add_argument("--check", action="store_true", help="print a summary; exit 1 on failed checks")
    ap.add_argument("--vectors", metavar="DIR", help="write $readmemh test vectors to DIR")
    a = ap.parse_args(argv)
    if a.describe:
        print(json.dumps(model_cls.describe(), indent=1))
        return
    vals = json.loads(a.params) if a.params else {}
    for kv in a.param:
        k, _, v = kv.partition("=")
        vals[k] = v
    m = model_cls(**vals)
    trace = m.run(a.cycles)
    if a.vectors:
        for p in m.write_vectors(a.vectors):
            print(p, file=sys.stderr)
    if a.check:
        s = trace["summary"]
        print(f"{model_cls.name}: {trace['meta']['cycles']} cycles, {s['checks']} checks, {s['failures']} failed")
        for f in m.failures[:20]:
            print(f"  FAIL @cycle {f['c']}: {f['msg']}")
        sys.exit(1 if m.failures else 0)
    if a.vectors and not a.trace:
        return
    text = json.dumps(trace, separators=(",", ":"))
    if a.trace and a.trace != "-":
        Path(a.trace).write_text(text)
    else:
        sys.stdout.write(text)
