"""SQ2 on sky130: full analog chain Monte Carlo (rt5w_analog: bias -> IDACs -> 4x4 key array -> k-scale ->
softmax; PDK mismatch MC_MM_SWITCH = 1, one die per seed). Keys are written ideally (storage nodes forced to the
nominal key mapping, NO per-cell calibration), so this is the uncalibrated (S0) accuracy of the chain up to the
softmax outputs; the SAR is not in the loop (DC shares; the SAR adds +-0.5 LSB quantisation, readout MC separate).
Used to validate the behavioural die model (sq3_sssgd.py) that carries the block-level sigmas."""
import json
import math
import os
import re
import sys

import numpy as np

from common import RES, log, sim, tech
import tb_chain as C

OUT = "sq2_chain.txt"
# (q, keys k[j][i], ks): rows j = keys, columns i = query dimensions
VECS = [
    ([7, 7, 7, 7], [[1, 1, 1, 1]] * 4, [15] * 4),                                   # equal scores, x = 8.4
    ([15, 15, 15, 15], [[1] * 4, [16 / 18] * 4, [0.05] * 4, [0.05] * 4], [15] * 4),   # Illustrated-like: x ~ 18, 16, 0.9, 0.9
    ([15, 8, 4, 0], [[1, 0.2, 0.2, 1], [0.2, 1, 0.2, 1], [0.2, 0.2, 1, 1], [0.6, 0.6, 0.6, 1]], [15] * 4),
    ([3, 3, 3, 3], [[1, 1, 1, 1], [0.5] * 4, [0.25] * 4, [0.1] * 4], [15] * 4),       # small scores
    ([10, 5, 12, 2], [[0.3, 0.9, 0.5, 0.2], [0.8, 0.1, 0.4, 0.6], [0.5, 0.5, 0.5, 0.5], [0.2, 0.7, 0.9, 0.3]], [15] * 4),
    ([15, 8, 4, 0], [[1, 0.2, 0.2, 1], [0.2, 1, 0.2, 1], [0.2, 0.2, 1, 1], [0.6, 0.6, 0.6, 1]], [9, 15, 12, 6]),
]


def die(seed, corner="tt", temp=27.0, vecs=VECS):
    t = tech.measure(corner, temp)
    nu = C.nut_p(corner, temp)
    w_ref = t["dcol"]
    g0 = C.G0(corner, temp)
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0", "Vben bias_en 0 3.3", "Vvbp vb_probe_en 0 0", "Vua2 ua2 0 2.0",
         "Vua0 ua0 0 1.0", "Vrst adc_rst 0 3.3", "Vlat adc_lat 0 0"]
    for i in range(4):
        for b in range(4):
            L += [f"Vq{i}_{b} q{i}_{b} 0 0", f"Vk{i}_{b} k{i}_{b} 0 0"]
    L += [f"Vws{n} wsel{n} 0 0" for n in range(20)]
    L += [f"Vpu{j} pump_up{j} 0 0" for j in (1, 2, 3)] + [f"Vpd{j} pump_dn{j} 0 0" for j in (1, 2, 3)]
    L += [f"Vch{j} adc_ch{j} 0 0" for j in range(4)] + [f"Vd{kk} dac{kk} 0 0" for kk in range(8)]
    L.append(sim.inst("Xa", "rt5w_analog", **{p: p for p in sim.ports("rt5w_analog")}))
    for j in range(4):
        L.append(f"Vw{j} {C.node_w(j)} 0 {w_ref:.4f}")
        L += [f"Vh{j}{i} {C.node_h(j, i)} 0 {w_ref:.4f}" for i in range(4)]
    ctl = []
    for q, k, ks in vecs:
        for i in range(4):
            for b in range(4):
                ctl += [f"alter Vq{i}_{b} dc = {3.3 * ((q[i] >> b) & 1)}", f"alter Vk{i}_{b} dc = {3.3 * ((ks[i] >> b) & 1)}"]
        for j in range(4):
            for i in range(4):
                h = (w_ref - nu * math.log(k[j][i]) + nu * math.log(g0)) if k[j][i] > 0 else 3.3
                ctl.append(f"alter Vh{j}{i} dc = {h:.5f}")
        ctl += ["op"] + [f"print @m.xa.xsm.xmo{j}.msky130_fd_pr__pfet_g5v0d10v5[id]" for j in range(4)] + \
               [f"print @m.xa.xsm.xmr{j}.msky130_fd_pr__nfet_g5v0d10v5[id]" for j in range(4)] + ["print v(xa.vb)"]
    vals, _, out = sim.run("\n".join(L), "\n".join(ctl), corner, temp, blocks=C.BLOCKS, mc=True,
                           options=f"rshunt=1e12 seed={seed}", timeout=7200)
    mo = [abs(float(m.group(1))) for m in re.finditer(r"xmo\d\.msky130_fd_pr__pfet_g5v0d10v5\[id\]\s*=\s*([-+0-9.eE]+)", out)]
    mr = [abs(float(m.group(1))) for m in re.finditer(r"xmr\d\.msky130_fd_pr__nfet_g5v0d10v5\[id\]\s*=\s*([-+0-9.eE]+)", out)]
    vb = [float(m.group(1)) for m in re.finditer(r"^\s*v\(xa\.vb\)\s*=\s*([-+0-9.eE]+)", out, re.M)]
    I = (np.array(mo) - np.array(mr)).reshape(len(vecs), 4)
    A = np.clip(I, 0, None) / np.clip(I, 0, None).sum(1, keepdims=True)
    return A, np.array(vb)


def ideal(vecs=VECS):
    out = []
    for q, k, ks in vecs:
        codes, x = C.model_codes(q, k, ks)
        out.append(np.array(codes))
    return np.array(out)


def main(n=30, corner="tt", temp=27.0, seed0=100):
    want = ideal()
    log(OUT, f"=== full-chain MC (uncalibrated keys, DC shares, codes = round(255 a)), {corner} {temp:g} C, {n} dies")
    log(OUT, "ideal codes: " + "; ".join(str(list(w)) for w in want))
    rows = []
    path = os.path.join(RES, f"sq2_chain_{corner}.json")
    for d in range(n):
        A, vb = die(seed0 + d, corner, temp)
        codes = np.minimum(255, np.floor(255 * A + 0.5))
        err = np.abs(codes - want)
        rows.append(dict(seed=seed0 + d, A=A.tolist(), vb=vb.tolist(), max_err=float(err.max()), mae=float(err.mean()),
                         per_vec_max=err.max(1).tolist()))
        log(OUT, f"die {seed0 + d}: max |err| {err.max():5.0f} LSB, MAE {err.mean():6.2f}; per vector " + " ".join(f"{v:.0f}" for v in err.max(1)))
        json.dump(rows, open(path, "w"))
    me = np.array([r["max_err"] for r in rows]); ma = np.array([r["mae"] for r in rows])
    log(OUT, f"summary: max|err| median {np.median(me):.0f}, p90 {np.percentile(me, 90):.0f}, max {me.max():.0f} LSB; "
             f"MAE median {np.median(ma):.2f} LSB; dies within 7.65 LSB: {(me <= 7.65).sum()}/{n}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 30)
