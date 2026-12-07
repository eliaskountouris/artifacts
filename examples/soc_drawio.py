#!/usr/bin/env python3
"""Example: build an editable draw.io SoC block diagram with the drawio.py builder."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from drawio import Diagram

d = Diagram("Zynq-7020 MAC accelerator")
d.text("t", "<b style='font-size:18px'>Zynq-7020: MAC accelerator integration</b>", 0, 0, 600, 28)
# two rows: control path on top (y≈130), data path below (y≈250); edges run straight along the rows
ps = d.group("ps", "PS · Cortex-A9 (667 MHz)", 0, 50, 300, 330)
d.box("cpu", "Cortex-A9 ×2<br><span style='font-size:10px'>PYNQ / Linux</span>", 20, 50, 150, 60, kind="ctrl", parent=ps)
d.box("gp0", "M_AXI_GP0", 195, 58, 90, 44, kind="bus", parent=ps)
d.box("ddr", "DDR3 controller<br><span style='font-size:10px'>512 MB</span>", 20, 170, 150, 60, kind="mem", parent=ps)
d.box("hp0", "S_AXI_HP0", 195, 178, 90, 44, kind="bus", parent=ps)
pl = d.group("pl", "PL · 150 MHz", 380, 50, 560, 330)
d.box("ctl", "AXI-Lite regs<br><span style='font-size:10px'>shift, n, start</span>", 30, 50, 160, 60, kind="ctrl", parent=pl)
d.box("wbram", "weight BRAM<br><span style='font-size:10px'>RAMB36 ×2</span>", 390, 50, 140, 60, kind="mem", parent=pl)
d.box("dma", "AXI DMA<br><span style='font-size:10px'>MM2S + S2MM</span>", 30, 170, 160, 60, kind="bus", parent=pl)
d.box("fifo", "skid FIFO", 230, 170, 110, 60, kind="fifo", parent=pl)
d.box("mac", "MAC engine<br><span style='font-size:10px'>4–16 lanes DSP48E1</span>", 390, 170, 140, 60, kind="dsp", parent=pl)
R, L, T, B = (1, 0.5), (0, 0.5), (0.5, 0), (0.5, 1)
d.edge("cpu", "gp0", "MMIO", kind="ctrl", exit=R, entry=L)
d.edge("gp0", "ctl", "AXI-Lite", kind="ctrl", exit=R, entry=L)
d.edge("ctl", "wbram", "load weights", kind="ctrl", exit=R, entry=L)
d.edge("wbram", "mac", "wgt", kind="data", exit=B, entry=T)
d.edge("ddr", "hp0", "", kind="data", exit=R, entry=L)
d.edge("hp0", "dma", "AXI4 64b", kind="bus", exit=R, entry=L)
d.edge("dma", "fifo", "AXIS act", kind="data", exit=R, entry=L)
d.edge("fifo", "mac", "64b", kind="data", exit=R, entry=L)
d.edge("mac", "dma", "AXIS out 8b", kind="data", exit=B, entry=B, points=[(840, 340), (490, 340)])
d.edge("ctl", "cpu", "IRQ", kind="feedback", exit=(0, 0.95), entry=(1, 0.95))
d.save(sys.argv[1] if len(sys.argv) > 1 else "soc.drawio")
