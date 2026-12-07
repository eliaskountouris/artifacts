"""slang AST of one module instance -> a detailed Schematic (registers, muxes, operators, slices, memories,
FSMs, submodule instances), used by rtl.py. Runs under pyslang (artifacts/.rtl-venv).

How procedural code becomes hardware:
  * always_ff: each assigned variable is symbolically executed through if / case into a mux tree; the result
    feeds a register's D. A top-level `if (reset) ... else ...` becomes the register's reset value; a final
    `mux(c, x, hold)` becomes an enable pin. Enum-typed state registers become an FSM node + state register.
  * always_comb / assign: the same mux / operator trees, driving the named net.
  * Indexed writes / reads of unpacked arrays (mem[addr]) become a memory with write / read ports.
  * Constructs that are not plain dataflow (loops, functions with side effects) become a `logic` node that
    shows their source code, wired to everything they read and write: honest, never invented.
"""
from __future__ import annotations

import os
import re
import sys

from schematic import Schematic

OPS = {"Add": "+", "Subtract": "−", "Multiply": "×", "Divide": "÷", "Mod": "%", "Power": "**",
       "BinaryAnd": "&", "BinaryOr": "|", "BinaryXor": "^", "BinaryXnor": "~^",
       "Equality": "==", "Inequality": "!=", "CaseEquality": "===", "CaseInequality": "!==",
       "WildcardEquality": "==?", "WildcardInequality": "!=?",
       "GreaterThan": ">", "GreaterThanEqual": "≥", "LessThan": "<", "LessThanEqual": "≤",
       "LogicalAnd": "&&", "LogicalOr": "||", "LogicalImplication": "->", "LogicalEquivalence": "<->",
       "LogicalShiftLeft": "<<", "LogicalShiftRight": ">>", "ArithmeticShiftLeft": "<<<", "ArithmeticShiftRight": ">>>",
       "BitwiseNot": "~", "LogicalNot": "!", "Minus": "−", "Plus": "+", "BitwiseAnd": "&", "BitwiseOr": "|",
       "BitwiseXor": "^", "BitwiseNand": "~&", "BitwiseNor": "~|", "BitwiseXnor": "~^"}


class Hold:
    """'keep the current value' (register feedback) in symbolic execution."""
    def __init__(self, var):
        self.var = var

    def __eq__(self, o):
        return isinstance(o, Hold) and o.var == self.var

    def __hash__(self):
        return hash(("hold", self.var))


class Builder:
    def __init__(self, ast, inst, typeinfo, text):
        self.A, self.inst, self.typeinfo, self.text = ast, inst, typeinfo, text
        body = inst.body
        self.s = Schematic(body.definition.name)
        self.n = 0
        self.drivers: dict[str, tuple] = {}    # net name -> (node, outpin)
        self.uses: list[tuple] = []            # (net name, dst node, dst pin)
        self.mems: dict[str, dict] = {}
        self.widths: dict[str, int] = {}
        self.port_names = set()
        self.loopvars: dict[str, int] = {}      # unrolled loop variables -> current value
        self.benv = None                         # blocking-assignment values inside always_comb
        self.cur_lhs = None                      # target of the assignment being built (for `s += ...`)
        self.reset_sig = None
        try:
            self.ectx = ast.EvalContext(inst.body)
        except Exception:  # noqa: BLE001
            self.ectx = None

    def nid(self, base):
        self.n += 1
        return f"{base}_{self.n}"

    # ------------------------------------------------------------------ references
    # a "ref" is ('net', name) | ('node', id, outpin) | Hold(var) | ('const', text, width)
    def link(self, ref, dst, pin):
        if ref is None:
            return
        if isinstance(ref, Hold):
            self.uses.append((ref.var, dst, pin))
        elif ref[0] == "net":
            self.uses.append((ref[1], dst, pin))
        elif ref[0] == "node":
            self.s.wire(ref[1], dst, pin=pin, out=ref[2])
        elif ref[0] == "const":
            c = self.s.const(self.nid("k"), ref[1], ref[2])
            if len(ref) > 3:
                self.s.nodes[c]["title"] = ref[3]
            self.s.wire(c, dst, pin=pin)

    def width(self, e) -> int:
        try:
            return int(e.type.bitWidth) or 1
        except Exception:  # noqa: BLE001
            return 1

    def constval(self, e):
        try:
            c = e.constant
            if c is None:
                return None
            v = str(c)
            m = re.fullmatch(r"(?:\d+'s?[dhbo])?(-?[0-9a-fA-Fx_]+)", v)
            return int(m.group(1).replace("_", "")) if m and re.fullmatch(r"-?\d+", m.group(1).replace("_", "")) else v
        except Exception:  # noqa: BLE001
            return None

    def expr(self, e, prefix=""):
        """Build nodes for an expression; return a ref."""
        A = self.A
        if e is None:
            return None
        if isinstance(e, A.ConversionExpression):
            return self.expr(e.operand, prefix)
        if isinstance(e, (A.IntegerLiteral, A.UnbasedUnsizedIntegerLiteral)):
            return ("const", self.pretty(self.text(e)), self.width(e))
        if not isinstance(e, A.NamedValueExpression) and not self.refs(e) and not isinstance(e, A.CallExpression) or \
                (isinstance(e, A.CallExpression) and not self.refs(e) and e.isSystemCall()):
            v = self.fold(e)
            if v is not None:
                src = (self.text(e) or "").strip()
                if src and len(src) <= 16 and not re.search(r"[A-Za-z_]\w*(?!')", re.sub(r"\d+'s?[dhbo][0-9a-fA-F_xz]+", "", src)):
                    return ("const", src, self.width(e), f"= {v} as {self.width(e)}-bit {'signed' if e.type.isSigned else 'unsigned'}")
                return ("const", v, self.width(e), f"{src} = {v}")
        if type(e).__name__ == "LValueReferenceExpression":          # `s += x`: the current value of s
            if self.benv is not None and self.cur_lhs in self.benv:
                return self.benv[self.cur_lhs]
            return ("net", self.cur_lhs)
        if isinstance(e, A.NamedValueExpression):
            sym = e.symbol
            if sym.name in self.loopvars:
                return ("const", str(self.loopvars[sym.name]), 32)
            if self.benv is not None and sym.name in self.benv and not isinstance(self.benv[sym.name], Hold):
                return self.benv[sym.name]
            if sym.kind == A.SymbolKind.Parameter:
                return ("const", f"{sym.name}={sym.value}", self.width(e))
            return ("net", prefix + sym.name if self.local(sym) else sym.name)
        if isinstance(e, A.ElementSelectExpression):
            base = e.value
            idx = self.constval(e.selector)
            if idx is None:
                idx = self.fold_int(e.selector) if not (set(self.refs(e.selector)) - set(self.loopvars)) else None
            if isinstance(base, A.NamedValueExpression):
                name = self.netname(base, prefix)
                if name in self.mems and idx is None:                     # memory read port
                    m = self.mems[name]
                    m["reads"] += 1
                    pin = f"raddr{m['reads']}" if m["reads"] > 1 else "raddr"
                    self.link(self.expr(e.selector, prefix), name, pin)
                    out = f"rdata{m['reads']}" if m["reads"] > 1 else "rdata"
                    if out not in self.s.nodes[name]["outs"]:
                        self.s.nodes[name]["outs"].append(out)
                    return ("node", name, out)
                if idx is not None and self.is_unpacked(base):
                    return ("net", f"{name}[{idx}]")
            nid = self.s.slice(self.nid("sel"), f"[{idx}]" if idx is not None else f"[{self.text(e.selector)}]", self.width(e))
            if idx is None:
                self.s.nodes[nid]["ins"].append("idx")
                self.link(self.expr(e.selector, prefix), nid, "idx")
            self.link(self.expr(base, prefix), nid, "a")
            return ("node", nid, "y")
        if isinstance(e, A.RangeSelectExpression):
            l, r = self.constval(e.left), self.constval(e.right)
            kind = str(e.selectionKind).split(".")[-1]
            if l is not None and r is not None:
                lab = f"[{l}:{r}]" if kind == "Simple" else f"[{l}{'+' if 'Up' in kind else '-'}:{r}]"
                if kind != "Simple" and isinstance(l, int) and isinstance(r, int):
                    lab = f"[{l + r - 1}:{l}]" if "Up" in kind else f"[{l}:{l - r + 1}]"
            else:
                lab = "[" + self.text(e).split("[", 1)[-1]
            nid = self.s.slice(self.nid("sel"), lab, self.width(e))
            self.link(self.expr(e.value, prefix), nid, "a")
            return ("node", nid, "y")
        if isinstance(e, A.BinaryExpression):
            op = OPS.get(str(e.op).split(".")[-1], str(e.op).split(".")[-1])
            a, b = self.expr(e.left, prefix), self.expr(e.right, prefix)
            zero = lambda r: isinstance(r, tuple) and r[0] == "const" and str(r[1]).strip() in ("0", "'0", "1'b0")
            if op in ("+", "|", "^") and zero(a):                 # s = '0; s += x[0] ... -> no "0 +" adder
                return b
            if op in ("+", "−", "|", "^", "<<", ">>") and zero(b):
                return a
            nid = self.s.op(self.nid("op"), op, self.width(e), signed=bool(e.type.isSigned))
            self.link(a, nid, "a")
            self.link(b, nid, "b")
            return ("node", nid, "y")
        if isinstance(e, A.UnaryExpression):
            op = OPS.get(str(e.op).split(".")[-1], str(e.op).split(".")[-1])
            nid = self.s.op(self.nid("op"), op, self.width(e), arity=1)
            self.link(self.expr(e.operand, prefix), nid, "a")
            return ("node", nid, "y")
        if isinstance(e, A.ConditionalExpression):
            sel = " && ".join(self.text(c.expr) for c in e.conditions)
            nid = self.s.mux(self.nid("mux"), self.width(e), inputs=["1", "0"], sel=sel, conds=[sel, "else"])
            self.link(self.cond(e.conditions, prefix), nid, "sel")
            self.link(self.expr(e.left, prefix), nid, "i0")
            self.link(self.expr(e.right, prefix), nid, "i1")
            return ("node", nid, "y")
        if isinstance(e, A.ConcatenationExpression):
            ops = list(e.operands)
            nid = self.s.concat(self.nid("cat"), len(ops), self.width(e))
            for k, o in enumerate(ops):
                self.link(self.expr(o, prefix), nid, f"i{k}")
            return ("node", nid, "y")
        if isinstance(e, A.ReplicationExpression):
            nid = self.s.op(self.nid("rep"), f"{{{self.text(e.count)}{{}}}}", self.width(e), arity=1)
            self.link(self.expr(e.concat, prefix), nid, "a")
            return ("node", nid, "y")
        if isinstance(e, A.CallExpression):
            args = list(e.arguments)
            nid = self.s.op(self.nid("fn"), e.subroutineName, self.width(e), arity=max(1, len(args)))
            for k, a in enumerate(args):
                self.link(self.expr(a, prefix), nid, "a" if len(args) == 1 else ("a", "b")[k] if len(args) == 2 else f"i{k}")
            return ("node", nid, "y")
        # anything else: a logic node with its source text
        nid = self.s.logic(self.nid("expr"), self.text(e), ins=[f"i{k}" for k in range(len(self.refs(e)) or 1)], width=self.width(e))
        for k, r in enumerate(self.refs(e)):
            self.uses.append((r, nid, f"i{k}"))
        return ("node", nid, "y")

    def fold_int(self, e):
        if e is None:
            return None
        if isinstance(e, self.A.NamedValueExpression) and e.symbol.name in self.loopvars:
            return self.loopvars[e.symbol.name]
        v = self.fold(e)
        try:
            return int(str(v).replace("−", "-"))
        except (TypeError, ValueError):
            return None

    def fold(self, e):
        """Constant subexpression -> its value as text (via slang's evaluator)."""
        if self.ectx is None:
            return None
        try:
            v = e.eval(self.ectx)
            return self.pretty(str(v)) if v is not None and str(v) not in ("", "<unset>") else None
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def pretty(v: str) -> str:
        m = re.fullmatch(r"(-?)(\d+)'(s?)([dhbo])([0-9a-fA-FxXzZ_]+)", v.strip())
        if not m:
            return v
        neg, w, sgn, base, digits = m.groups()
        if neg:
            return "-" + Builder.pretty(v.strip()[1:])
        digits = digits.replace("_", "")
        if base == "d":
            return digits if not sgn else digits
        if base == "h":
            return "0x" + digits.lower()
        if base == "b" and len(digits) <= 4:
            return digits if int(w) > 1 else digits
        return f"{w}'{base}{digits}"

    def cond(self, conditions, prefix):
        conds = list(conditions)
        if len(conds) == 1:
            return self.expr(conds[0].expr, prefix)
        nid = self.s.op(self.nid("op"), "&&", 1)
        for k, c in enumerate(conds[:2]):
            self.link(self.expr(c.expr, prefix), nid, "ab"[k])
        return ("node", nid, "y")

    def refs(self, e) -> list[str]:
        A = self.A
        out = []

        def cb(x):
            if isinstance(x, A.NamedValueExpression) and x.symbol.kind in (A.SymbolKind.Variable, A.SymbolKind.Net, A.SymbolKind.Port):
                out.append(x.symbol.name)
            return A.VisitAction.Advance
        e.visit(cb)
        return list(dict.fromkeys(out))

    def local(self, sym) -> bool:
        return False

    def netname(self, e, prefix=""):
        return e.symbol.name

    def is_unpacked(self, e) -> bool:
        try:
            return bool(e.symbol.type.isUnpackedArray)
        except Exception:  # noqa: BLE001
            return False

    def lhs_name(self, e):
        """(name, index-ref or None) of an assignment target."""
        A = self.A
        if isinstance(e, A.NamedValueExpression):
            return e.symbol.name, None
        if isinstance(e, A.ElementSelectExpression) and isinstance(e.value, A.NamedValueExpression):
            idx = self.constval(e.selector)
            if idx is not None and self.is_unpacked(e.value):
                return f"{e.value.symbol.name}[{idx}]", None
            return e.value.symbol.name, e.selector
        if isinstance(e, (A.RangeSelectExpression, A.ElementSelectExpression)):
            return self.lhs_name(e.value)[0], None
        return self.text(e), None

    # ------------------------------------------------------------------ procedural code
    def run_stmt(self, stmt, env: dict, conds: list, ctx) -> dict:
        A = self.A
        if stmt is None:
            return env
        if isinstance(stmt, A.TimedStatement):
            return self.run_stmt(stmt.stmt, env, conds, ctx)
        if isinstance(stmt, A.BlockStatement):
            return self.run_stmt(stmt.body, env, conds, ctx)
        if isinstance(stmt, A.StatementList):
            for s in stmt.list:
                env = self.run_stmt(s, env, conds, ctx)
            return env
        if isinstance(stmt, A.ExpressionStatement):
            e = stmt.expr
            if isinstance(e, A.AssignmentExpression):
                name, idx = self.lhs_name(e.left)
                if idx is not None and name in self.mems:            # memory write port
                    m = self.mems[name]
                    self.link(self.expr(e.right), name, "wdata")
                    self.link(self.expr(idx), name, "waddr")
                    self.link(self.cond_ref(conds), name, "we")
                    m["writes"] += 1
                    return env
                self.cur_lhs = name
                self.benv = env if ctx.get("comb") else None
                rhs = self.expr(e.right)
                self.benv = None
                env = dict(env)
                env[name] = rhs
            return env
        if isinstance(stmt, A.ConditionalStatement):
            c = list(stmt.conditions)
            ctext = " && ".join(self.text(x.expr) for x in c)
            reset = ctx.get("reset") and set(self.refs_cond(c)) & {ctx["reset"]} and not conds
            t = self.run_stmt(stmt.ifTrue, dict(env), conds + [(ctext, c, False)], ctx)
            f = self.run_stmt(stmt.ifFalse, dict(env), conds + [(f"!({ctext})", c, True)], ctx) if stmt.ifFalse is not None else dict(env)
            if reset:                                               # async / sync reset branch
                for k, v in t.items():
                    if t.get(k) is not env.get(k):
                        ctx["reset_vals"][k] = v
                return f
            sel = None
            out = dict(env)
            for k in set(t) | set(f):
                tv, fv = t.get(k, env.get(k, Hold(k))), f.get(k, env.get(k, Hold(k)))
                if tv is fv or tv == fv:
                    out[k] = tv
                    continue
                if sel is None:
                    sel = self.cond_cached(ctext, c)
                nid = self.s.mux(self.nid("mux"), self.widths.get(k, 1), inputs=["1", "0"], sel=ctext, conds=[ctext, "else"])
                self.link(sel, nid, "sel")
                self.link(tv, nid, "i0")
                self.link(fv, nid, "i1")
                out[k] = ("node", nid, "y")
            return out
        if type(stmt).__name__ == "VariableDeclStatement":
            sym = stmt.symbol
            if sym.name in self.loopvars or sym.initializer is None:
                return env
            env = dict(env)
            self.benv = env if ctx.get("comb") else None
            env[sym.name] = self.expr(sym.initializer)
            self.benv = None
            return env
        if type(stmt).__name__ == "EmptyStatement":
            return env
        if isinstance(stmt, A.ForLoopStatement):
            var, start = None, None
            for lv in stmt.loopVars or []:
                var, start = lv.name, self.fold_int(lv.initializer)
            for ini in stmt.initializers or []:
                if isinstance(ini, A.AssignmentExpression):
                    var, start = self.lhs_name(ini.left)[0], self.fold_int(ini.right)
            stop = stmt.stopExpr
            if var is None or start is None or not isinstance(stop, A.BinaryExpression):
                raise NotImplementedError("loop")
            bound = self.fold_int(stop.right)
            op = str(stop.op).split(".")[-1]
            steps = " ".join(self.text(x) for x in stmt.steps)
            inc = -1 if "--" in steps or "-=" in steps else 1
            m = re.search(r"[+-]=\s*(\d+)", steps)
            if m:
                inc *= int(m.group(1))
            test = {"LessThan": lambda v: v < bound, "LessThanEqual": lambda v: v <= bound,
                    "GreaterThan": lambda v: v > bound, "GreaterThanEqual": lambda v: v >= bound,
                    "Inequality": lambda v: v != bound}.get(op)
            if bound is None or test is None:
                raise NotImplementedError("loop")
            v, n = start, 0
            while test(v):
                n += 1
                if n > 256:
                    raise NotImplementedError("loop too long to unroll")
                self.loopvars[var] = v
                env = self.run_stmt(stmt.body, env, conds, ctx)
                v += inc
            self.loopvars.pop(var, None)
            return env
        if isinstance(stmt, A.CaseStatement):
            branches, labels = [], []
            for item in stmt.items:
                branches.append(self.run_stmt(item.stmt, dict(env), conds + [("case", None, False)], ctx))
                labels.append(", ".join(self.text(x) for x in item.expressions))
            if stmt.defaultCase is not None:
                branches.append(self.run_stmt(stmt.defaultCase, dict(env), conds + [("default", None, False)], ctx))
                labels.append("default")
            else:
                branches.append(dict(env))
                labels.append("else")
            out = dict(env)
            sel = None
            for k in set().union(*[set(b) for b in branches]):
                vals = [b.get(k, env.get(k, Hold(k))) for b in branches]
                if all(v is vals[0] or v == vals[0] for v in vals):
                    out[k] = vals[0]
                    continue
                if sel is None:
                    sel = self.expr(stmt.expr)
                nid = self.s.mux(self.nid("mux"), self.widths.get(k, 1), inputs=labels, sel=self.text(stmt.expr), conds=labels)
                self.link(sel, nid, "sel")
                for j, v in enumerate(vals):
                    self.link(v, nid, f"i{j}")
                out[k] = ("node", nid, "y")
            return out
        raise NotImplementedError(type(stmt).__name__)

    def refs_cond(self, conds):
        out = []
        for c in conds:
            out += self.refs(c.expr)
        return out

    def cond_cached(self, text, c):
        """One comparator / gate tree per distinct condition, shared by every mux and enable that uses it."""
        cache = self.__dict__.setdefault("_cond_cache", {})
        if text not in cache:
            cache[text] = self.cond(c, "")
        return cache[text]

    def cond_ref(self, conds):
        """AND of the enclosing if-conditions (the real gates), for memory write enables. Reset tests and case
        arms (no single condition) are left out."""
        terms = []
        for text, c, neg in conds:
            if c is None:
                continue
            if self.reset_sig and set(self.refs_cond(c)) <= {self.reset_sig}:
                continue
            r = self.cond_cached(text.removeprefix("!(").removesuffix(")") if neg else text, c)
            if neg:
                nid = self.s.op(self.nid("op"), "!", 1, arity=1)
                self.link(r, nid, "a")
                r = ("node", nid, "y")
            terms.append(r)
        if not terms:
            return ("const", "1", 1)
        out = terms[0]
        for t in terms[1:]:
            nid = self.s.op(self.nid("op"), "&&", 1)
            self.link(out, nid, "a")
            self.link(t, nid, "b")
            out = ("node", nid, "y")
        return out

    def procedure(self, pb, info):
        """info: registers / fsms from the Extractor, for widths, clock / reset and enums."""
        A = self.A
        kind = str(pb.procedureKind).split(".")[-1]
        regs = {r["name"]: r for r in info["registers"]}
        assigned = []

        def cb(x):
            if isinstance(x, A.AssignmentExpression):
                assigned.append(self.lhs_name(x.left)[0])
            return A.VisitAction.Advance
        pb.visit(cb)
        assigned = list(dict.fromkeys(assigned))
        if not assigned:
            return
        seq = kind == "AlwaysFF" or any(a in regs for a in assigned)
        reset_sig = None
        clock = None
        if seq:
            r0 = regs.get(assigned[0]) or {}
            clock = r0.get("clock")
            if clock:
                clock = clock.split()[-1]
            if r0.get("reset"):
                reset_sig = r0["reset"].split()[-1]
        enum_vars = [a for a in assigned if regs.get(a, {}).get("enum")]
        ctx = {"reset": reset_sig, "reset_vals": {}, "comb": not seq}
        self.reset_sig = reset_sig
        try:
            env = self.run_stmt(pb.body, {}, [], ctx)
            fallback = False
        except NotImplementedError as e:
            if os.environ.get("RTL_DEBUG"):
                print(f"{self.s.name}: code block fallback ({e})", file=sys.stderr)
            env, fallback = {}, True
        if fallback:                                    # loops etc: show the code, wired honestly
            reads = [r for r in self.refs_stmt(pb) if r not in assigned]
            code = self.text(pb).replace("; ", ";\n").replace("begin ", "begin\n")[:600]
            nid = self.s.logic(self.nid(kind.lower()), code, ins=reads or ["a"], outs=assigned)
            for r in reads:
                self.uses.append((r, nid, r))
            for a in assigned:
                if seq:
                    self.make_reg(a, regs.get(a, {}), ("node", nid, a), None, clock)
                else:
                    self.drivers[a] = (nid, a)
            return
        for a in assigned:
            if a in self.mems:                           # memory: write ports were wired while walking
                continue
            val = env.get(a, Hold(a))
            if a in enum_vars:                           # FSM: next-state block + state register
                fsm = next((f for f in info["fsms"] if f["name"] == a), None)
                fid = self.s.fsm(f"fsm_{a}", regs[a]["enum"], fsm["transitions"] if fsm else [], width=regs[a].get("width", 1))
                reads = [r for r in self.refs_stmt(pb) if r not in (a, reset_sig, clock)]
                self.s.nodes[fid]["ins"] = ["state"] + reads
                self.uses.append((a, fid, "state"))
                for r in reads:
                    self.uses.append((r, fid, r))
                self.s.nodes[fid]["outs"] = ["next"]
                self.make_reg(a, regs[a], ("node", fid, "next"), ctx["reset_vals"].get(a), clock)
                self.prune(val)
                continue
            if seq:
                self.make_reg(a, regs.get(a, {}), val, ctx["reset_vals"].get(a), clock)
            else:
                if isinstance(val, Hold):
                    continue
                self.assign_net(a, val)

    def prune(self, ref):
        """Drop a mux tree we built but replaced (FSM next-state)."""
        stack = [ref]
        while stack:
            r = stack.pop()
            if isinstance(r, tuple) and r and r[0] == "node" and r[1] in self.s.nodes and self.s.nodes[r[1]]["kind"] in ("mux", "op", "const", "slice", "concat"):
                nid = r[1]
                ins = [e for e in self.s.edges if e["to"] == nid]
                self.s.edges = [e for e in self.s.edges if e["to"] != nid and e["from"] != nid]
                self.uses = [u for u in self.uses if u[1] != nid]
                del self.s.nodes[nid]
                stack += [("node", e["from"], e["out"]) for e in ins]

    def refs_stmt(self, pb):
        A = self.A
        out = []

        def cb(x):
            if isinstance(x, A.NamedValueExpression) and x.symbol.kind in (A.SymbolKind.Variable, A.SymbolKind.Net, A.SymbolKind.Port):
                out.append(x.symbol.name)
            return A.VisitAction.Advance
        pb.visit(cb)
        return list(dict.fromkeys(out))

    def make_reg(self, name, info, d, rst, clock):
        en = None
        # enable: mux(sel=c, i0=x, i1=hold)  ->  en pin
        if isinstance(d, tuple) and d[0] == "node" and self.s.nodes.get(d[1], {}).get("kind") == "mux":
            m = d[1]
            ins = {e["pin"]: e for e in self.s.edges if e["to"] == m}
            uses = {u[2]: u for u in self.uses if u[1] == m}
            hold_pin = next((p for p, u in uses.items() if u[0] == name and p in ("i0", "i1")), None)
            if hold_pin == "i1" and "i0" in (set(ins) | set(uses)) and len(self.s.nodes[m]["ins"]) == 3:
                en = self.s.nodes[m].get("sel")
                sel_src = ins.get("sel") or uses.get("sel")
                data = ins.get("i0") or uses.get("i0")
                self.s.edges = [e for e in self.s.edges if e["to"] != m]
                self.uses = [u for u in self.uses if u[1] != m]
                del self.s.nodes[m]
                rid = self.s.reg(name, info.get("width") or self.widths.get(name, 1), en=en,
                                 rst=self.rst_label(rst), clock=clock, signed=info.get("signed"), enum=info.get("enum"))
                self.reconnect(data, rid, "d")
                self.reconnect(sel_src, rid, "en")
                self.drivers[name] = (rid, "q")
                return
        rid = self.s.reg(name, info.get("width") or self.widths.get(name, 1), rst=self.rst_label(rst), clock=clock,
                         signed=info.get("signed"), enum=info.get("enum"))
        if not isinstance(d, Hold):
            self.link(d, rid, "d")
        self.drivers[name] = (rid, "q")

    def reconnect(self, src, dst, pin):
        if src is None:
            return
        if isinstance(src, dict):                       # an edge we removed
            self.s.wire(src["from"], dst, pin=pin, out=src["out"])
        else:                                           # a pending use (net)
            self.uses.append((src[0], dst, pin))

    def rst_label(self, rst):
        if rst is None:
            return None
        if isinstance(rst, tuple) and rst[0] == "const":
            return rst[1]
        if isinstance(rst, tuple) and rst[0] == "node":
            n = self.s.nodes.get(rst[1])
            if n and n["kind"] == "const":
                return n["value"]
        return "value"

    def assign_net(self, name, ref):
        if isinstance(ref, tuple) and ref[0] == "node":
            self.drivers[name] = (ref[1], ref[2])
        elif isinstance(ref, tuple) and ref[0] == "net":
            self.drivers[name] = ("@alias", ref[1])
        elif isinstance(ref, tuple) and ref[0] == "const":
            c = self.s.const(self.nid("k"), ref[1], ref[2])
            self.drivers[name] = (c, "y")

    # ------------------------------------------------------------------ the module
    def build(self, info, child_paths):
        A = self.A
        body = self.inst.body
        for p in info["ports"]:
            self.port_names.add(p["name"])
            self.widths[p["name"]] = p.get("width") or 1
            self.s.port(p["name"], "in" if p["dir"] == "in" else "out", p.get("width") or 1, p.get("signed"))
            if p["dir"] == "in":
                self.drivers[p["name"]] = (p["name"], "y")
        for sg in info["signals"] + info["registers"]:
            self.widths[sg["name"]] = sg.get("width") or 1
        # memories: unpacked arrays written with a variable index in always_ff
        for r in info["registers"]:
            if r.get("depth"):
                self.mems[r["name"]] = {"reads": 0, "writes": 0}
                self.s.mem(r["name"], r["depth"], r.get("width") or 1, ports=["wdata", "waddr", "we"])
                self.s.nodes[r["name"]]["outs"] = []
        self.walk(body, info, "")
        # wire every use to its net's driver
        for net, dst, pin in self.uses:
            if dst not in self.s.nodes:
                continue
            src = self.resolve(net)
            if src is None:
                continue
            node, out = src
            if node not in self.s.nodes:
                continue
            if pin not in self.s.nodes[dst]["ins"]:
                self.s.nodes[dst]["ins"].append(pin)
            self.s.edges.append({"from": node, "out": out, "to": dst, "pin": pin, "net": net,
                                 "width": self.widths.get(net) or self.s.nodes[node].get("width") or 1})
        # output ports
        for p in info["ports"]:
            if p["dir"] != "in":
                src = self.resolve(p["name"], skip_port=True)
                if src and src[0] in self.s.nodes:
                    self.s.edges.append({"from": src[0], "out": src[1], "to": p["name"], "pin": "d", "net": p["name"],
                                         "width": p.get("width") or 1})
        # drop unused constants and clock ports (clocks are implied by the flop symbol, like on a schematic)
        used = {e["from"] for e in self.s.edges} | {e["to"] for e in self.s.edges}
        for k in [k for k, n in self.s.nodes.items() if k not in used and (n["kind"] == "const" or
                  (n["kind"] == "port" and re.fullmatch(r"(clk|clock|clk_i|aclk)", k)))]:
            del self.s.nodes[k]
        return self.s

    def resolve(self, net, skip_port=False, depth=0):
        if depth > 20:
            return None
        if net in self.drivers and not (skip_port and self.drivers[net][0] == net and net in self.port_names):
            node, out = self.drivers[net]
            if node == "@alias":
                return self.resolve(out, depth=depth + 1)
            return node, out
        m = re.fullmatch(r"(.+)\[(\d+)\]", net)
        if m and m.group(1) in self.drivers:                # x[2] of an unpacked input / net: an element select
            sid = f"{m.group(1)}_el{m.group(2)}"
            if sid not in self.s.nodes:
                base = self.resolve(m.group(1), depth=depth + 1)
                if base is None:
                    return None
                self.s.slice(sid, f"[{m.group(2)}]", self.widths.get(m.group(1), 1))
                self.s.edges.append({"from": base[0], "out": base[1], "to": sid, "pin": "a", "net": m.group(1),
                                     "width": self.widths.get(m.group(1), 1)})
            return sid, "y"
        # whole unpacked array used: bundle its elements
        parts = sorted([k for k in self.drivers if k.startswith(net + "[")], key=lambda k: int(re.findall(r"\[(\d+)\]$", k)[0]) if re.findall(r"\[(\d+)\]$", k) else 0)
        if parts:
            bid = f"{net}_bundle"
            if bid not in self.s.nodes:
                self.s.concat(bid, len(parts), sum(self.widths.get(p, 1) for p in parts))
                self.s.nodes[bid]["label"] = net
                for k, p in enumerate(parts):
                    node, out = self.resolve(p) or (None, None)
                    if node:
                        self.s.edges.append({"from": node, "out": out, "to": bid, "pin": f"i{k}", "net": p, "width": self.widths.get(net, 1)})
            return bid, "y"
        return None

    def walk(self, scope, info, prefix):
        A = self.A
        for m in scope:
            k = m.kind
            if k == A.SymbolKind.ContinuousAssign:
                a = m.assignment
                name, _ = self.lhs_name(a.left)
                self.assign_net(name, self.expr(a.right))
            elif k == A.SymbolKind.ProceduralBlock:
                self.procedure(m, info)
            elif k == A.SymbolKind.Instance:
                self.instance(m, prefix + m.name)
            elif k == A.SymbolKind.InstanceArray:
                for i, el in enumerate(m.elements):
                    self.instance(el, f"{prefix}{m.name}[{i}]")
            elif k == A.SymbolKind.GenerateBlockArray:
                for e in m.entries:
                    self.walk(e, info, f"{prefix}{m.name}[{e.arrayIndex}].")
            elif k == A.SymbolKind.GenerateBlock and not getattr(m, "isUninstantiated", False):
                self.walk(m, info, prefix + (m.name + "." if m.name else ""))

    def instance(self, child, label):
        A = self.A
        body = child.body
        ins, outs, widths = [], [], {}
        conns = []
        for p in body.portList:
            d = str(p.direction).split(".")[-1].lower()
            widths[p.name] = int(p.type.bitWidth or 1)
            pc = child.getPortConnection(p)
            e = getattr(pc, "expression", None) if pc else None
            if d == "in":
                if re.search(r"^(clk|clock|clk_i|aclk)$", p.name):
                    continue                                  # clocks: implied, like the flop symbol
                ins.append(p.name)
            else:
                outs.append(p.name)
                if e is not None and e.kind == A.ExpressionKind.Assignment:
                    e = e.left
            conns.append((p.name, d, e))
        params = {}
        for prm in body.parameters:
            if not getattr(prm, "isLocalParam", False):
                params[prm.name] = str(prm.value)
        nid = self.s.inst(label, body.definition.name, ins=ins, outs=outs, params=params, widths=widths)
        for pname, d, e in conns:
            if e is None or (d == "in" and pname not in ins):
                continue
            if d == "in":
                self.link(self.expr(e), nid, pname)
            else:
                if isinstance(e, A.ConcatenationExpression):            # {a, b} = out: a split
                    ops = list(e.operands)
                    sp = self.s._add(self.nid("split"), "split", width=widths[pname], ins=["a"], outs=[f"o{k}" for k in range(len(ops))], label="")
                    self.s.wire(nid, sp, pin="a", out=pname)
                    for k, o in enumerate(ops):
                        name, _ = self.lhs_name(o)
                        self.drivers[name] = (sp, f"o{k}")
                else:
                    name, _ = self.lhs_name(e)
                    self.drivers[name] = (nid, pname)


def module_schematic(ast, inst, info, typeinfo, text, child_paths=()):
    from schematic import place
    b = Builder(ast, inst, typeinfo, text)
    s = b.build(info, child_paths)
    d = s.to_json(layout=False)
    d["module"] = inst.body.definition.name
    d["path"] = info["path"]
    d["params"] = info["params"]
    return place(d)
