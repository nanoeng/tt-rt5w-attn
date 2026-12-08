"""Shared helpers for the sky130 re-modelling of the scientific question (SQ1-SQ4, M), task 2026-12-08.
Every number comes from ngspice on the taped-out sky130 schematics (netlist/) and the open_pdks sky130A models,
with the PDK's own mismatch model (MC_MM_SWITCH=1) where mismatch matters. No gf180 numbers are reused."""
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DESIGN = os.path.join(ROOT, "design")
for p in (DESIGN, os.path.join(DESIGN, "tb"), os.path.join(DESIGN, "blocks"), os.path.join(DESIGN, "gmid"), ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

import sim  # noqa: E402
import tech  # noqa: E402

RES = os.path.join(ROOT, "results", "model_sky130")
os.makedirs(RES, exist_ok=True)
VDD = 3.3
CORNERS = (("tt", 27.0), ("ss", -40.0), ("ff", 125.0))


def scaled_netlist_dir(s, blocks=("rt5w_softmax",)):
    """Copy of the netlist directory in which every res_xhigh_po length of the given blocks is divided by s:
    a chip designed for bias I_u*s keeps the score scale x = I R_c / nU_T (R_c ~ 1/I_u, as the bias R_b does)."""
    td = tempfile.mkdtemp(prefix=f"nl_s{s:g}_")
    for f in os.listdir(sim.NETLIST_DIR):
        src = os.path.join(sim.NETLIST_DIR, f)
        if os.path.isfile(src):
            shutil.copy(src, td)
    for b in blocks:
        p = os.path.join(td, b + ".spice")
        txt = open(p).read()
        txt = re.sub(r"(res_xhigh_po_0p35 L=)([0-9.]+)", lambda m: m.group(1) + f"{float(m.group(2)) / s:.4f}", txt)
        open(p, "w").write(txt)
    return td


class netlist_dir:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.old = sim.NETLIST_DIR
        sim.NETLIST_DIR = self.path

    def __exit__(self, *a):
        sim.NETLIST_DIR = self.old


def log(name, text):
    print(text, flush=True)
    with open(os.path.join(RES, name), "a") as f:
        f.write(text + "\n")
