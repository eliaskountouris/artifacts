"""INT8 dot-product pipeline with AXI-Stream style valid/ready backpressure.

Golden model for an RTL kernel: IN (2-deep skid buffer) -> MUL (DSP48 multiplies) -> ADD (adder tree)
-> OUT (requantise + output register). A stalled output (tready low while OUT holds data) freezes the
whole pipeline, as a simple global-stall RTL design would.

    python mac_pipe.py --check                 # self-check against the pure reference
    python mac_pipe.py --vectors build/vec     # $readmemh vectors for the SV testbench
    pytest test_mac_pipe.py
"""
from artsim import Model, Param, run_cli


def to_s8(x):
    x &= 0xFF
    return x - 256 if x & 0x80 else x


def pack(vals, bits=8):
    out = 0
    for i, v in enumerate(vals):
        out |= (v & ((1 << bits) - 1)) << (i * bits)
    return out


def requant(acc, shift, bug=False):
    r = acc if bug else acc + (1 << (shift - 1))   # round half up (the bug drops the rounding term)
    return max(-128, min(127, r >> shift))


def reference(acts, wgts, shift):
    """Pure-Python reference: what the hardware must output for one input vector."""
    return requant(sum(a * w for a, w in zip(acts, wgts)), shift)


class MacPipe(Model):
    name = "INT8 MAC pipeline"
    doc = "IN → MUL → ADD → OUT with valid/ready backpressure; every output is checked against the reference."
    stages = ["IN", "MUL", "ADD", "OUT"]
    max_cycles = 400
    clock_mhz = 150
    diagram = "mac_pipe.svg"
    rtl_top = "mac_pipe"                # examples/rtl/mac_pipe.sv: `artifacts rtl` puts its schematic in the player
    rtl = {"in.tvalid": "s_tvalid", "in.tready": "s_tready", "out.tvalid": "m_tvalid", "out.tready": "m_tready",
           "out.tdata": "m_tdata", "acc": "acc", "advance": "advance", "mul_valid": "mul_valid",
           "in_valid": "in_valid", "add_valid": "add_valid", "state": "state"}   # probe -> RTL net
    params = {
        "lanes": Param(4, 1, 16, doc="multipliers per vector"),
        "n": Param(24, 1, 256, doc="vectors to stream"),
        "in_rate": Param(0.8, 0.05, 1.0, step=0.05, doc="P(tvalid) at input"),
        "stall": Param(0.25, 0.0, 0.9, step=0.05, doc="P(tready low) at output"),
        "shift": Param(6, 1, 12, doc="requant right shift"),
        "seed": Param(7, doc="stimulus seed"),
        "inject_bug": Param(False, doc="drop the rounding term"),
    }

    def reset(self):
        r = self.rng
        self.wgts = [r.randint(-128, 127) for _ in range(self.lanes)]
        self.vectors = [[r.randint(-128, 127) for _ in range(self.lanes)] for _ in range(self.n)]
        self.skid = []                  # up to 2 accepted input vectors (idx)
        self.mul = self.add = self.out = None
        self.next_in = 0
        self.outputs_seen = 0
        self.state = "IDLE"             # the RTL's status FSM, same transitions as mac_pipe.sv

    def step(self, c):
        r = self.rng
        tready = r.random() >= self.stall
        stalled = self.out is not None and not tready
        in_valid = self.next_in < self.n and r.random() < self.in_rate
        in_ready = len(self.skid) < 2
        skid_valid = bool(self.skid)    # RTL in_valid, before this edge

        # ---- what the viewer sees this cycle (state at the clock edge) ----
        self.probe("in.tvalid", in_valid, width=1)
        self.probe("in.tready", in_ready, width=1)
        self.probe("in.tdata", pack(self.vectors[self.next_in]) if in_valid else None, width=8 * self.lanes,
                   token=self.next_in if in_valid else None)
        self.probe("stall", stalled, width=1)
        self.probe("advance", not stalled, width=1)
        self.probe("in_valid", skid_valid, width=1)
        self.probe("mul_valid", self.mul is not None, width=1)
        self.probe("add_valid", self.add is not None, width=1)
        self.probe("out.tvalid", self.out is not None, width=1)
        self.probe("out.tready", tready, width=1)
        self.probe("out.tdata", self.out["val"] & 0xFF if self.out else None, width=8, fmt="signed",
                   token=self.out["idx"] if self.out else None)
        self.probe("acc", (self.add["acc"] & 0x3FFFF) if self.add else None, width=18, fmt="signed",
                   token=self.add["idx"] if self.add else None)
        self.probe("state", self.state, fmt="enum")
        self.occupy("IN", self.skid[0] if self.skid else None, f"v{self.skid[0]}" if self.skid else None)
        for st, reg in (("MUL", self.mul), ("ADD", self.add), ("OUT", self.out)):
            self.occupy(st, reg["idx"] if reg else None, f"v{reg['idx']}" if reg else None)
        self.array("skid", [f"v{i}" for i in self.skid] + [None] * (2 - len(self.skid)))
        self.array("weights", [w & 0xFF for w in self.wgts], width=8)
        if stalled:
            self.event("backpressure: tready low, pipeline frozen", "warn")

        # ---- output handshake: check against the reference ----
        if self.out is not None and tready:
            idx, val = self.out["idx"], self.out["val"]
            ref = reference(self.vectors[idx], self.wgts, self.shift)
            self.check(idx == self.outputs_seen, f"order: got v{idx}, expected v{self.outputs_seen}")
            self.check(val == ref, f"v{idx}: out={val} ref={ref}")
            self.vector_out(out=val & 0xFF)
            self.event(f"out v{idx} = {val}")
            self.outputs_seen += 1

        # ---- clock edge: advance unless stalled ----
        if not stalled:
            new_out = {"idx": self.add["idx"], "val": requant(self.add["acc"], self.shift, self.inject_bug)} if self.add else None
            new_add = {"idx": self.mul["idx"], "acc": sum(self.mul["prods"])} if self.mul else None
            new_mul = None
            if self.skid:
                idx = self.skid.pop(0)
                new_mul = {"idx": idx, "prods": [a * w for a, w in zip(self.vectors[idx], self.wgts)]}
            self.out, self.add, self.mul = new_out, new_add, new_mul
        self.state = {"IDLE": "RUN" if in_valid else "IDLE",
                      "RUN": "STALL" if stalled else "IDLE" if not in_valid and not skid_valid else "RUN",
                      "STALL": "RUN" if tready else "STALL"}[self.state]
        if in_valid and in_ready:
            self.vector_in(act=pack(self.vectors[self.next_in]))
            self.skid.append(self.next_in)
            self.event(f"in v{self.next_in} accepted")
            self.next_in += 1

    def done(self):
        return self.outputs_seen >= self.n


if __name__ == "__main__":
    run_cli(MacPipe)
