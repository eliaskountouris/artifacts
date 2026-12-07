"""The animated model is the test basis: same class, driven from pytest (and exportable as RTL vectors)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))   # artsim (install.sh makes this unnecessary)
from mac_pipe import MacPipe, reference  # noqa: E402


@pytest.mark.parametrize("lanes,stall,in_rate,seed", [(4, 0.0, 1.0, 1), (4, 0.5, 0.8, 2), (16, 0.3, 0.5, 3), (1, 0.9, 1.0, 4)])
def test_matches_reference_under_backpressure(lanes, stall, in_rate, seed):
    m = MacPipe(lanes=lanes, stall=stall, in_rate=in_rate, seed=seed, n=64)
    t = m.run(cycles=5000)
    assert not m.failures, m.failures[:3]
    assert m.outputs_seen == 64
    assert t["summary"]["vectors_out"] == 64


def test_throughput_one_per_cycle_without_stalls():
    m = MacPipe(lanes=8, stall=0.0, in_rate=1.0, n=100)
    t = m.run()
    assert t["meta"]["cycles"] <= 100 + 5        # 4-stage latency + skid


def test_injected_bug_is_caught():
    m = MacPipe(inject_bug=True, n=64, seed=11)
    m.run()
    assert m.failures, "rounding bug should make some outputs differ from the reference"


def test_reference_rounding():
    assert reference([64], [1], 6) == 1           # 64/64 = 1
    assert reference([32], [1], 6) == 1           # 0.5 rounds up
    assert reference([127] * 16, [127] * 16, 1) == 127   # clips


def test_vectors_written(tmp_path):
    m = MacPipe(n=10)
    m.run()
    files = {p.name for p in m.write_vectors(tmp_path)}
    assert {"in_act.hex", "out_out.hex", "vectors.json"} <= files
    assert len((tmp_path / "out_out.hex").read_text().split()) == 10
