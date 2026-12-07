#!/usr/bin/env python3
"""RTL structure from slang elaboration (pyslang), for building and checking artsim models.

Elaborates SystemVerilog the way slang does (same options: -I, -D, -G PARAM=V, --top, -f filelist) and writes:

    rtl/<top>.json   elaborated hierarchy: every instance with resolved parameters, ports (direction, width,
                     signedness, what it is connected to), registers (clock / reset, enum states, memories),
                     FSMs with transitions, and dataflow edges between sibling instances (with register latency)
    rtl/<top>.md     the same as a readable summary for an agent
    <top>.rtl.drawio block diagram of the top level (instances, ports, dataflow), editable in the viewer

Usage (the `artifacts rtl` command wraps this; it needs pyslang, which lives in artifacts/.rtl-venv):
    rtl.py elab OUTDIR [slang args...]         e.g. rtl.py elab out/ --top mac_pipe -GLANES=8 rtl/*.sv
    rtl.py scaffold rtl/<top>.json model.py    artsim model skeleton from the structure
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------------------------------------- elaboration
def elaborate(args: list[str]):
    import pyslang
    from pyslang import driver
    d = driver.Driver()
    d.addStandardArgs()
    cmd = "slang " + " ".join(_quote(a) for a in args)
    if not d.parseCommandLine(cmd, driver.CommandLineOptions()) or not d.processOptions() or not d.parseAllSources():
        raise SystemExit("slang could not read the sources (check the file list / include dirs)")
    comp = d.createCompilation()
    return pyslang, comp


def _quote(a: str) -> str:
    return a if re.fullmatch(r"[\w./=+:,@-]+", a) else "'" + a.replace("'", "'\\''") + "'"


def diagnostics(pyslang, comp) -> list[dict]:
    sm = comp.sourceManager
    eng = pyslang.DiagnosticEngine(sm)
    out = []
    for dg in comp.getAllDiagnostics():
        loc = dg.location
        try:
            f, line = sm.getFileName(loc), sm.getLineNumber(loc)
        except Exception:  # noqa: BLE001 - diagnostics without a location
            f, line = "", 0
        out.append({"severity": "error" if dg.isError() else "warning", "code": str(dg.code).replace("DiagCode(", "").rstrip(")"),
                    "file": os.path.abspath(str(f)), "line": int(line), "msg": eng.formatMessage(dg)})
    return out


# ---------------------------------------------------------------------------------------------- extraction
class Extractor:
    def __init__(self, pyslang, comp):
        self.ps, self.comp = pyslang, comp
        self.ast = pyslang.ast
        self.sm = comp.sourceManager
        self.instances: list[dict] = []
        self.schematics: dict[str, dict] = {}

    def src(self, sym) -> str:
        try:
            return f"{Path(str(self.sm.getFileName(sym.location))).name}:{self.sm.getLineNumber(sym.location)}"
        except Exception:  # noqa: BLE001
            return ""

    @staticmethod
    def text(node) -> str:
        s = getattr(node, "syntax", None)
        return re.sub(r"\s+", " ", str(s)).strip() if s is not None else ""

    def typeinfo(self, t) -> dict:
        ct = t.canonicalType
        info = {"type": str(t), "width": int(t.bitWidth) if t.bitWidth else 0, "signed": bool(t.isSigned)}
        if getattr(ct, "isEnum", False) or "enum{" in str(ct):
            info["enum"] = re.findall(r"(\w+)=", str(ct))
        dims = re.findall(r"\$\[(\d+)(?::(\d+))?\]|\[(\d+)\]$", str(t))
        if getattr(t, "isUnpackedArray", False):
            m = re.findall(r"\[(\d+)(?::(\d+))?\]", str(t).split("$")[-1])
            depth = 1
            for a, b in m:
                depth *= (abs(int(a) - int(b)) + 1) if b else int(a)
            info["depth"] = depth
            try:
                info["width"] = int(ct.elementType.bitWidth)
            except Exception:  # noqa: BLE001
                pass
        return info

    def symbols_in(self, expr) -> list[str]:
        names = []

        def cb(x):
            if isinstance(x, self.ast.NamedValueExpression) and x.symbol.kind in (
                    self.ast.SymbolKind.Variable, self.ast.SymbolKind.Net, self.ast.SymbolKind.Port):
                names.append(x.symbol.name)
            return self.ast.VisitAction.Advance
        if expr is not None:
            expr.visit(cb)
        return list(dict.fromkeys(names))

    # one instance body -> dict; recurses into children
    def instance(self, inst, parent_path: str | None, label: str | None = None) -> dict:
        A = self.ast
        body = inst.body
        path = f"{parent_path}.{label or inst.name}" if parent_path else inst.name
        d = {"path": path, "name": label or inst.name, "module": body.definition.name, "parent": parent_path,
             "source": self.src(body.definition), "params": {}, "localparams": {}, "ports": [], "registers": [],
             "comb": [], "signals": [], "fsms": [], "children": [], "deps": {}}
        for p in body.parameters:
            try:
                v = p.value
                v = int(str(v)) if re.fullmatch(r"-?\d+", str(v)) else str(v)
            except Exception:  # noqa: BLE001
                v = None
            (d["localparams"] if getattr(p, "isLocalParam", False) else d["params"])[p.name] = v
        for p in body.portList:
            pi = {"name": p.name, "dir": str(p.direction).split(".")[-1].lower(), **self.typeinfo(p.type)}
            if parent_path is not None:
                pc = inst.getPortConnection(p)
                e = getattr(pc, "expression", None) if pc else None
                if e is not None and e.kind == A.ExpressionKind.Assignment:
                    e = e.left
                pi["conn"] = self.text(e) or (p.name if e is not None else "")
                pi["nets"] = self.symbols_in(e)
            d["ports"].append(pi)
        port_names = {p["name"] for p in d["ports"]}
        self.instances.append(d)
        self.scope(body, d, path, port_names)
        mod = body.definition.name
        if mod not in self.schematics:
            try:
                from rtl_schematic import module_schematic
                self.schematics[mod] = module_schematic(self.ast, inst, d, self.typeinfo, self.text)
            except Exception as e:  # noqa: BLE001 - keep the structure even if one schematic fails
                import traceback
                self.schematics[mod] = {"module": mod, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-1500:],
                                        "nodes": [], "edges": []}
        d["schematic"] = mod
        return d

    def scope(self, scope, d, path, port_names, prefix=""):
        A = self.ast
        for m in scope:
            k = m.kind
            if k == A.SymbolKind.Instance:
                child = self.instance(m, path, prefix + m.name)
                d["children"].append(child["path"])
            elif k == A.SymbolKind.InstanceArray:
                for i, el in enumerate(m.elements):
                    child = self.instance(el, path, f"{prefix}{m.name}[{i}]")
                    d["children"].append(child["path"])
            elif k == A.SymbolKind.GenerateBlockArray:
                for e in m.entries:
                    idx = getattr(e, "arrayIndex", None)
                    self.scope(e, d, path, port_names, f"{prefix}{m.name}[{idx if idx is not None else ''}].")
            elif k == A.SymbolKind.GenerateBlock:
                if not getattr(m, "isUninstantiated", False):
                    self.scope(m, d, path, port_names, prefix + (m.name + "." if m.name else ""))
            elif k in (A.SymbolKind.Variable, A.SymbolKind.Net) and m.name not in port_names:
                d["signals"].append({"name": prefix + m.name, **self.typeinfo(m.type), "source": self.src(m)})
            elif k == A.SymbolKind.ProceduralBlock:
                self.procedure(m, d, prefix)
            elif k == A.SymbolKind.ContinuousAssign:
                a = m.assignment
                for lhs in self.symbols_in(a.left):
                    d["comb"].append({"name": prefix + lhs, "expr": self.text(a), "source": self.src(m)})
                    d["deps"].setdefault(prefix + lhs, {"reads": [], "reg": False})["reads"] += [prefix + s for s in self.symbols_in(a.right)]

    def procedure(self, pb, d, prefix):
        A = self.ast
        kind = str(pb.procedureKind).split(".")[-1]
        clock = reset = None
        timing = getattr(pb.body, "timing", None)
        if timing is not None:
            evs = list(getattr(timing, "events", [timing]))
            names = [f"{str(getattr(e, 'edge', '')).split('.')[-1].replace('PosEdge', 'posedge').replace('NegEdge', 'negedge').replace('None', '')} {self.text(e.expr)}".strip()
                     for e in evs if getattr(e, "expr", None) is not None]
            if names:
                clock = names[0]
                reset = names[1] if len(names) > 1 else None
        seq = kind == "AlwaysFF" or (kind == "Always" and clock and ("posedge" in clock or "negedge" in clock))
        assigned: dict[str, list[str]] = {}

        def cb(x):
            if isinstance(x, A.AssignmentExpression):
                for s in self.symbols_in(x.left):
                    assigned.setdefault(s, [])
                    assigned[s] += self.symbols_in(x.right)
            return A.VisitAction.Advance
        pb.visit(cb)
        reads_all = set()
        cond_reads = self.condition_reads(pb.body)
        for name, rds in assigned.items():
            rds = list(dict.fromkeys(rds + cond_reads))
            reads_all.update(rds)
            dep = d["deps"].setdefault(prefix + name, {"reads": [], "reg": False})
            dep["reads"] += [prefix + r for r in rds if r != name]
            dep["reg"] = dep["reg"] or bool(seq)
            if seq:
                sym = self.lookup(pb, name)
                info = self.typeinfo(sym.type) if sym is not None else {}
                reg = {"name": prefix + name, **info, "clock": clock, "reset": reset, "source": self.src(pb)}
                if not any(r["name"] == reg["name"] for r in d["registers"]):
                    d["registers"].append(reg)
                if info.get("enum"):
                    fsm = self.fsm(pb, name, info["enum"])
                    if fsm and not any(f["name"] == prefix + name for f in d["fsms"]):
                        fsm["name"] = prefix + name
                        d["fsms"].append(fsm)
            elif not any(c["name"] == prefix + name for c in d["comb"]):
                d["comb"].append({"name": prefix + name, "expr": f"{kind} block", "source": self.src(pb)})

    def lookup(self, pb, name):
        sc = pb.parentScope
        try:
            return sc.lookupName(name)
        except Exception:  # noqa: BLE001
            return None

    def condition_reads(self, stmt) -> list[str]:
        out = []
        A = self.ast

        def cb(x):
            if isinstance(x, A.ConditionalStatement):
                for c in x.conditions:
                    out.extend(self.symbols_in(c.expr))
            elif isinstance(x, A.CaseStatement):
                out.extend(self.symbols_in(x.expr))
            return A.VisitAction.Advance
        stmt.visit(cb)
        return list(dict.fromkeys(out))

    # FSM: case(state) items -> assignments to state under nested if conditions
    def fsm(self, pb, var, states) -> dict | None:
        A = self.ast
        trans = []

        def assigns(stmt, conds, from_states):
            if stmt is None:
                return
            if isinstance(stmt, A.CaseStatement) and var in self.symbols_in(stmt.expr):
                covered = []
                for item in stmt.items:
                    vals = [self.text(e) for e in item.expressions]
                    covered += vals
                    assigns(item.stmt, conds, vals)
                if stmt.defaultCase is not None and [s for s in states if s not in covered]:
                    assigns(stmt.defaultCase, conds, [s for s in states if s not in covered])
                return
            if isinstance(stmt, A.ConditionalStatement):
                c = " && ".join(self.text(x.expr) for x in stmt.conditions)
                assigns(stmt.ifTrue, conds + [c], from_states)
                if stmt.ifFalse is not None:
                    assigns(stmt.ifFalse, conds + [f"!({c})"], from_states)
                return
            if isinstance(stmt, A.ExpressionStatement):
                e = stmt.expr
                if isinstance(e, A.AssignmentExpression) and self.symbols_in(e.left) == [var]:
                    to = self.text(e.right)
                    for f in from_states or ["*"]:
                        trans.append({"from": f, "to": to, "cond": " && ".join(conds) or "1"})
                return
            for attr in ("body", "stmt", "list"):
                sub = getattr(stmt, attr, None)
                if sub is None:
                    continue
                if isinstance(sub, (list, tuple)) or (hasattr(sub, "__iter__") and not hasattr(sub, "kind")):
                    for s in sub:
                        assigns(s, conds, from_states)
                else:
                    assigns(sub, conds, from_states)
                return
        assigns(pb.body, [], None)
        rst = re.compile(r"^!?\(?!?\s*\w*(rst|reset)\w*\s*\)?$", re.I)
        clean = []
        for t in trans:
            parts = [c for c in t["cond"].split(" && ") if c]
            if t["from"] == "*" and parts and all(rst.match(c) for c in parts) and not parts[0].startswith("!(!"):
                t["from"], t["cond"] = "reset", parts[0]
            elif t["from"] == "*" and parts and parts[0].startswith("!(!") and rst.match(parts[0]):
                continue                                   # the non-reset path of a reset if: not a transition
            else:
                parts = [c for c in parts if not (c.startswith("!(") and rst.match(c))]
                t["cond"] = " && ".join(parts) or "1"
            clean.append(t)
        trans = clean
        return {"states": states, "transitions": trans} if trans else None


# ---------------------------------------------------------------------------------------------- dataflow
def dataflow(parent: dict, by_path: dict) -> list[dict]:
    """Edges between sibling instances (and the parent's ports) through the parent's own logic.
    latency = registers crossed in the parent's logic (the child's own pipeline depth is not counted)."""
    kids = [by_path[c] for c in parent["children"]]
    deps = parent["deps"]
    port_dir = {p["name"]: p["dir"] for p in parent["ports"]}
    # net -> readers among children (input ports) and parent outputs
    readers: dict[str, list[tuple[str, str]]] = {}
    for k in kids:
        for p in k["ports"]:
            if p["dir"] in ("in", "inout"):
                for n in p.get("nets", []):
                    readers.setdefault(n, []).append((k["name"], p["name"]))
    for name, dr in port_dir.items():
        if dr in ("out", "inout"):
            readers.setdefault(name, []).append(("@out", name))
    # forward graph through local logic: net -> nets that read it (with register flag)
    fwd: dict[str, list[tuple[str, bool]]] = {}
    for lhs, dep in deps.items():
        for r in dep["reads"]:
            fwd.setdefault(r, []).append((lhs, dep["reg"]))
    sources = []
    for k in kids:
        for p in k["ports"]:
            if p["dir"] in ("out", "inout"):
                for n in p.get("nets", []):
                    sources.append((k["name"], p["name"], n))
    for name, dr in port_dir.items():
        if dr in ("in", "inout"):
            sources.append(("@in", name, name))
    edges = {}
    for src_inst, src_port, net in sources:
        seen = {net: 0}
        stack = [(net, 0, [net])]
        while stack:
            n, lat, via = stack.pop()
            for dst_inst, dst_port in readers.get(n, []):
                if dst_inst == src_inst and dst_inst != "@out":
                    continue
                key = (src_inst, dst_inst)
                e = edges.setdefault(key, {"from": src_inst, "to": dst_inst, "nets": [], "latency": lat})
                lbl = f"{src_port}->{dst_port}"
                if lbl not in e["nets"]:
                    e["nets"].append(lbl)
                e["latency"] = min(e["latency"], lat)
            for nxt, reg in fwd.get(n, []):
                nl = lat + (1 if reg else 0)
                if nxt not in seen or seen[nxt] > nl:
                    seen[nxt] = nl
                    stack.append((nxt, nl, via + [nxt]))
    # clock / reset fan-out is noise in a dataflow picture
    out = []
    for e in edges.values():
        e["nets"] = [n for n in e["nets"] if not re.search(r"(^|_)(clk|clock|rst|reset)(_n|_ni)?(->|$)", n.split("->")[0])]
        if e["nets"]:
            out.append(e)
    return out


def stage_order(parent: dict, edges: list[dict]) -> list[str]:
    """Children in dataflow order: DFS from the inputs, back edges (stall / feedback loops) ignored, then
    longest-path layering."""
    kids = [c[len(parent["path"]) + 1:] for c in parent["children"]]
    succ: dict[str, list] = {k: [] for k in kids + ["@in"]}
    ctrl = re.compile(r"->(\w*_)?(en|enable|ce|ready|stall|flush|clear|clr)$", re.I)
    for e in edges:
        data = [n for n in e["nets"] if not ctrl.search(n)]       # order by data, not control fan-out
        if data and e["from"] in succ and (e["to"] in succ) and e["to"] != "@in":
            succ[e["from"]].append(e["to"])
    back, color = set(), {}

    def dfs(v):
        color[v] = 1
        for w in succ.get(v, []):
            if color.get(w) == 1:
                back.add((v, w))
            elif w not in color:
                dfs(w)
        color[v] = 2
    dfs("@in")
    for k in kids:
        if k not in color:
            dfs(k)
    level = {k: 0 for k in kids}
    for _ in range(len(kids) + 1):
        for a in ["@in"] + kids:
            for b in succ.get(a, []):
                if (a, b) in back or b == "@in":
                    continue
                la = level.get(a, -1)
                if level[b] < la + 1:
                    level[b] = la + 1
    return sorted(kids, key=lambda k: (level[k], k))


# ---------------------------------------------------------------------------------------------- outputs
def build(args: list[str]) -> dict:
    pyslang, comp = elaborate(args)
    diags = diagnostics(pyslang, comp)
    tops = list(comp.getRoot().topInstances)
    if not tops:
        raise SystemExit("no top module found (pass --top NAME)\n" + "\n".join(f"{d['file']}:{d['line']}: {d['msg']}" for d in diags[:20]))
    ex = Extractor(pyslang, comp)
    for t in tops:
        ex.instance(t, None)
    by_path = {i["path"]: i for i in ex.instances}
    for i in ex.instances:
        if i["children"]:
            i["dataflow"] = dataflow(i, by_path)
            i["stage_order"] = stage_order(i, i["dataflow"])
    files = sorted({str(Path(str(comp.sourceManager.getFileName(b.location))).resolve())
                    for b in [ex.comp.getRoot()] if False})  # filled below
    srcs = []
    for a in args:
        p = Path(a)
        if p.suffix in (".sv", ".v", ".svh", ".vh") and p.exists():
            srcs.append(str(p.resolve()))
    for i in ex.instances:
        i.pop("deps", None)
    return {"top": tops[0].name, "tops": [t.name for t in tops], "generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "tool": f"slang {pyslang.VersionInfo.getMajor()}.{pyslang.VersionInfo.getMinor()} (pyslang)",
            "args": args, "files": srcs or files,
            "diagnostics": diags, "instances": ex.instances, "schematics": ex.schematics}


def bits(p: dict) -> str:
    w = p.get("width") or 1
    s = ("s" if p.get("signed") else "") + (f"{w}b" if w != 1 else "1b")
    if p.get("depth"):
        s += f" x{p['depth']}"
    return s


def markdown(st: dict) -> str:
    L = [f"# RTL structure: `{st['top']}`", "",
         f"_Elaborated by {st['tool']} at {st['generated']}. Regenerate: `artifacts rtl ID {' '.join(st['args'])}`_", ""]
    errs = [d for d in st["diagnostics"] if d["severity"] == "error"]
    warns = [d for d in st["diagnostics"] if d["severity"] != "error"]
    L += [f"Diagnostics: {len(errs)} errors, {len(warns)} warnings" + (" (listed at the end)" if st["diagnostics"] else ""), ""]
    for inst in st["instances"]:
        depth = inst["path"].count(".")
        h = "#" * min(2 + depth, 6)
        L.append(f"{h} `{inst['path']}` : {inst['module']}  ({inst['source']})")
        if inst["params"] or inst["localparams"]:
            L.append("- params: " + ", ".join(f"{k}={v}" for k, v in inst["params"].items()) +
                     ("; local: " + ", ".join(f"{k}={v}" for k, v in inst["localparams"].items()) if inst["localparams"] else ""))
        L.append("- ports: " + ", ".join(f"{p['dir']} {p['name']} [{bits(p)}]" + (f" <- `{p['conn']}`" if p.get("conn") and p["conn"] != p["name"] else "")
                                         for p in inst["ports"]))
        if inst["registers"]:
            L.append("- registers: " + ", ".join(f"{r['name']} [{bits(r)}]" + (" (memory)" if r.get("depth") else "") +
                                                 (f" enum{{{','.join(r['enum'])}}}" if r.get("enum") else "") for r in inst["registers"]))
            clocks = sorted({f"{r['clock']}" + (f", reset {r['reset']}" if r.get("reset") else "") for r in inst["registers"] if r.get("clock")})
            L.append("- clocking: " + "; ".join(clocks))
        for f in inst["fsms"]:
            L.append(f"- FSM `{f['name']}` states {', '.join(f['states'])}:")
            for t in f["transitions"]:
                L.append(f"  - {t['from']} -> {t['to']} when `{t['cond']}`")
        if inst.get("dataflow"):
            L.append("- dataflow order: " + " -> ".join(inst["stage_order"]))
            for e in inst["dataflow"]:
                L.append(f"  - {e['from']} -> {e['to']}: {', '.join(e['nets'])}" + (f" (+{e['latency']} reg)" if e["latency"] else ""))
        L.append("")
    if st["diagnostics"]:
        L += ["## Diagnostics", ""] + [f"- {d['severity']} {d['file'] and Path(d['file']).name}:{d['line']} [{d['code']}] {d['msg']}" for d in st["diagnostics"]] + [""]
    return "\n".join(L)


def diagram(st: dict, path: Path):
    sys.path.insert(0, str(HERE))
    from drawio import Diagram
    top = st["instances"][0]
    by_path = {i["path"]: i for i in st["instances"]}
    kids = [by_path[c] for c in top["children"]]
    order = top.get("stage_order") or [k["name"] for k in kids]
    d = Diagram(f"{top['module']} (RTL)")
    # columns by dataflow level
    level, col = {}, 0
    edges = top.get("dataflow", [])
    succ = {}
    for e in edges:
        succ.setdefault(e["from"], set()).add(e["to"])
    for k in order:
        level[k] = 0
    for _ in order:
        for a in order:
            for b in succ.get(a, ()):
                if b in level and level[b] <= level[a] and level[b] < len(order):
                    level[b] = level[a] + 1
    cols: dict[int, list[str]] = {}
    for k in order:
        cols.setdefault(level[k], []).append(k)
    ins = [p for p in top["ports"] if p["dir"] == "in" and not re.search(r"clk|clock|rst|reset", p["name"])]
    outs = [p for p in top["ports"] if p["dir"] == "out"]
    X0, DX, DY = 220, 230, 110
    nkids = {k["name"]: k for k in kids}
    for c, names in sorted(cols.items()):
        for r, n in enumerate(names):
            k = nkids[n]
            kind = "mem" if any(rg.get("depth") for rg in k["registers"]) else "ctrl" if k["fsms"] else \
                "dsp" if re.search(r"mul|mac|dsp", k["module"], re.I) else "logic"
            regs = sum((rg.get("width") or 1) * (rg.get("depth") or 1) for rg in k["registers"])
            lbl = f"<b>{n}</b><br><font style='font-size:11px'>{k['module']}</font>"
            d.box("i_" + re.sub(r"\W", "_", n), lbl, X0 + c * DX, 40 + r * DY, w=170, h=64, kind=kind,
                  tooltip=f"{k['path']}\nparams {k['params']}\n{len(k['registers'])} registers ({regs} bits)")
    ymax = 40 + max((len(v) for v in cols.values()), default=1) * DY
    for i, p in enumerate(ins):
        d.box("in_" + p["name"], f"{p['name']}<br><font style='font-size:10px'>{bits(p)}</font>", 20, 40 + i * 70, w=120, h=44, kind="io")
    xo = X0 + (max(cols) + 1 if cols else 1) * DX + 20
    for i, p in enumerate(outs):
        d.box("out_" + p["name"], f"{p['name']}<br><font style='font-size:10px'>{bits(p)}</font>", xo, 40 + i * 70, w=120, h=44, kind="io")
    for e in edges:
        def node(n, port_side):
            if n == "@in":
                return "in_" + port_side
            if n == "@out":
                return "out_" + port_side
            return "i_" + re.sub(r"\W", "_", n)
        for lbl in e["nets"][:1]:
            sp, dp = lbl.split("->")
            src, dst = node(e["from"], sp), node(e["to"], dp)
            if src.startswith("in_") and not any(src == "in_" + p["name"] for p in ins):
                continue
            more = f" +{len(e['nets']) - 1}" if len(e["nets"]) > 1 else ""
            d.edge(src, dst, (lbl if e["from"] not in ("@in",) and e["to"] != "@out" else "") + more +
                   (f" (+{e['latency']}r)" if e["latency"] else ""))
    _ = ymax
    d.save(path)


# ---------------------------------------------------------------------------------------------- scaffold
def scaffold(st: dict, top_path: str | None = None) -> str:
    top = st["instances"][0] if not top_path else next(i for i in st["instances"] if i["path"] == top_path)
    by_path = {i["path"]: i for i in st["instances"]}
    stages = top.get("stage_order") or []
    cls = "".join(w.capitalize() for w in re.split(r"[_\W]+", top["module"]) if w) or "Top"
    params = []
    for k, v in top["params"].items():
        if isinstance(v, int):
            lo, hi = (1, max(64, v * 4)) if v > 0 else (min(-1, v * 4), max(1, -v * 4))
            params.append(f'        "{k.lower()}": Param({v}, {lo}, {hi}, doc="RTL parameter {k}"),')
    ins = [p for p in top["ports"] if p["dir"] == "in" and not re.search(r"clk|clock|rst|reset", p["name"])]
    outs = [p for p in top["ports"] if p["dir"] == "out"]
    L = [f'"""artsim model of RTL module `{top["module"]}` (scaffold from `artifacts rtl`, {st["generated"]}).',
         "",
         f"Structure source: {', '.join(Path(f).name for f in st['files'])} elaborated by {st['tool']}.",
         "Fill in reset() and step(); keep stage / probe names equal to the RTL so traces line up with RTL VCDs.",
         '"""',
         "from artsim import Model, Param, run_cli", "", "",
         f"class {cls}(Model):",
         f'    name = "{top["module"]}"',
         f"    stages = {json.dumps(stages)}" + "   # top-level instances in dataflow order",
         "    params = {", *params, '        "seed": Param(1, doc="stimulus seed"),', "    }",
         "    # RTL instance -> model stage, for the RTL tab and for comparing against RTL simulation",
         f"    rtl = {json.dumps({s: f'{top['path']}.{s}' for s in stages})}", "",
         "    def reset(self):",
         "        import random",
         "        self.rng = random.Random(self.seed)",
         "        # architectural state, mirroring the RTL registers:"]
    for s in stages:
        inst = by_path.get(f"{top['path']}.{s}")
        if not inst:
            continue
        for r in inst["registers"]:
            init = f"[0] * {r['depth']}" if r.get("depth") else (f'"{r["enum"][0]}"' if r.get("enum") else "0")
            L.append(f"        self.{re.sub(chr(92) + 'W', '_', s)}_{re.sub(chr(92) + 'W', '_', r['name'])} = {init}"
                     f"   # {inst['path']}.{r['name']} [{bits(r)}]")
    for r in top["registers"]:
        init = f"[0] * {r['depth']}" if r.get("depth") else (f'"{r["enum"][0]}"' if r.get("enum") else "0")
        L.append(f"        self.{re.sub(chr(92) + 'W', '_', r['name'])} = {init}   # {top['path']}.{r['name']} [{bits(r)}]")
    L += ["", "    def step(self, cycle):",
          "        # 1. drive inputs (stimulus)"]
    for p in ins:
        L.append(f"        {p['name']} = 0   # in [{bits(p)}]")
    L += ["        # 2. advance each stage (one clock), outputs before inputs so values move one stage per cycle"]
    for s in reversed(stages):
        L.append(f"        # {s}: self.occupy({s!r}, token_id)  when it holds a beat")
    L += ["        # 3. record what the viewer shows (names = RTL names)"]
    for p in ins + outs:
        L.append(f"        self.probe({p['name']!r}, {p['name'] if p in ins else 0}, width={p.get('width') or 1})")
    for f in top["fsms"]:
        L.append(f"        self.probe({f['name']!r}, self.{re.sub(chr(92) + 'W', '_', f['name'])}, fmt='enum')   # FSM: {', '.join(f['states'])}")
    L += ["        # self.check(out == reference(...), 'message')", "", "",
          'if __name__ == "__main__":', f"    run_cli({cls})", ""]
    return "\n".join(L)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    cmd = argv.pop(0)
    if cmd == "elab":
        out = Path(argv.pop(0))
        out.mkdir(parents=True, exist_ok=True)
        st = build(argv)
        (out / f"{st['top']}.json").write_text(json.dumps(st, indent=1))
        (out / f"{st['top']}.md").write_text(markdown(st))
        print(json.dumps({"top": st["top"], "json": str(out / f"{st['top']}.json"), "md": str(out / f"{st['top']}.md"),
                          "instances": len(st["instances"]),
                          "errors": sum(d["severity"] == "error" for d in st["diagnostics"]),
                          "warnings": sum(d["severity"] != "error" for d in st["diagnostics"])}))
        return 0
    if cmd == "diagram":
        st = json.loads(Path(argv[0]).read_text())
        diagram(st, Path(argv[1]))
        return 0
    if cmd == "scaffold":
        st = json.loads(Path(argv[0]).read_text())
        text = scaffold(st)
        if len(argv) > 1:
            Path(argv[1]).write_text(text)
        else:
            print(text)
        return 0
    print(f"unknown command {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
