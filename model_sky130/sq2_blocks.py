"""SQ2 on sky130: block-level Monte Carlo with the PDK mismatch model (MC_MM_SWITCH = 1), as the inputs of the
chain error budget.  Every instance in one netlist is an independent mismatch sample (checked: a repeated op on the
same netlist gives identical values; a different seed gives new ones).

Blocks and what is extracted (all as natural-log gain errors unless stated):
  keycell  groups of one column diode + 4 key cells at I_Q = 15 I_LSB, V_w = 0 and 0.1 V:
           per-cell ln(I_cell/I_Q) -> column part (mean of the 4 cells on one diode) and cell part (the rest);
           slope error of the key law (nU_T,p per cell).
  idac     column IDAC, codes 1..15: gain (code 15) and INL per instance.
  kscale   per-key scale, ks = 15, 8, 4, 2, 1: ln(I_g / (ks/15 I_row)) per instance and code.
  softmax  core with ideal score currents (chip keep-alive): per-row additive log-share error d_j (V_T of Me plus
           the output-mirror ratio; both enter ln a_j as a constant), fitted per die over 12 vectors, plus the
           residual (slope / law) error; and the raw max share error per die."""
import json
import math
import os
import sys

import numpy as np

from common import RES, log, sim, tech
import tb_softmax as S
from units import NU

S.KAPPA = 0.01
OUT = "sq2_blocks.txt"


def _run(body, ctl, corner, temp, blocks, seed):
    return sim.run(body, ctl, corner, temp, blocks=blocks, mc=True, options=f"seed={seed}", timeout=7200)


def keycell(corner, temp, groups=50, seed=11):
    t = tech.measure(corner, temp)
    i_lsb = t["I_u"] / 15
    w = t["dcol"]
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0", f"Ib vdd vbn {t['I_u']:.4e}",
         f"Xbn vbn vbn vss vss sky130_fd_pr__nfet_g5v0d10v5 L={NU['L']} W={NU['W']} nf=1 m=1", f"Vw w 0 {w}", "Vsel wsel 0 3.3",
         f"Vh vw 0 {w}", "Vrow row 0 0.85"]
    for g in range(groups):
        L += [f"Iq{g} dcol{g} 0 {15 * i_lsb:.6e}", sim.inst(f"Xd{g}", "rt5w_coldiode", dcol=f"dcol{g}", vdd="vdd")]
        for c in range(4):
            L += [f"Vr{g}_{c} row{g}_{c} 0 0.85",
                  sim.inst(f"Xc{g}_{c}", "rt5w_keycell", dcol=f"dcol{g}", w="w", vw="vw", wsel="wsel", vbn="vbn",
                           row=f"row{g}_{c}", vdd="vdd", vss="vss")]
    pr = "\n".join(f"print i(Vr{g}_{c})" for g in range(groups) for c in range(4))
    ctl = f"op\n{pr}\nalter Vh dc = {w + 0.1}\nop\n" + pr.replace("print i(", "print i(").replace(")", ")")
    # second op: names repeat -> collect from raw stdout order
    vals, _, out = _run("\n".join(L), ctl.replace("print i(Vr", "print i(Vr"), corner, temp,
                        ["rt5w_coldiode", "rt5w_keycell"], seed)
    import re
    allv = [float(m.group(1)) for m in re.finditer(r"^\s*i\(vr\d+_\d\)\s*=\s*([-+0-9.eE]+)", out, re.M)]
    n = groups * 4
    i0 = np.abs(np.array(allv[:n])).reshape(groups, 4)
    i1 = np.abs(np.array(allv[n:2 * n])).reshape(groups, 4)
    lg = np.log(i0 / (15 * i_lsb))
    col = lg.mean(1)
    cell = lg - col[:, None]
    slope = 0.1 / np.log(i0 / i1)                      # in-cell nU_T,p
    return dict(ln_gain=lg.tolist(), sigma_col=float(col.std(ddof=1)), sigma_cell=float(cell.std(ddof=1) * math.sqrt(4 / 3)),
                mean=float(lg.mean()), nut_mean=float(slope.mean()), nut_sigma_rel=float(slope.std(ddof=1) / slope.mean()))


def idac(corner, temp, n=50, seed=12):
    t = tech.measure(corner, temp)
    i_lsb = t["I_u"] / 15
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0"] + [f"Vb{b} bb{b} 0 0" for b in range(4)]
    for k in range(n):
        L += [f"Iref{k} vdd nd{k} {i_lsb:.6e}", f"Vc{k} c{k} 0 {t['dcol']}",
              sim.inst(f"Xi{k}", "rt5w_idac4", nd=f"nd{k}", col=f"c{k}", vss="vss", **{f"b{b}": f"bb{b}" for b in range(4)})]
    ctl = []
    for q in range(16):
        ctl += [f"alter Vb{b} dc = {3.3 if (q >> b) & 1 else 0}" for b in range(4)] + ["op"]
        ctl += [f"print -i(Vc{k})" for k in range(n)]
    vals, _, out = _run("\n".join(L), "\n".join(ctl), corner, temp, ["rt5w_idac4"], seed)
    import re
    allv = [float(m.group(1)) for m in re.finditer(r"^\s*-i\(vc\d+\)\s*=\s*([-+0-9.eE]+)", out, re.M)]
    I = np.array(allv).reshape(16, n).T                      # [instance, code]
    gain = np.log(I[:, 15] / (15 * i_lsb))
    rel = I[:, 1:] / (np.arange(1, 16) * I[:, 15:16] / 15)   # code-dependent ratio to the end-point line
    return dict(sigma_gain=float(gain.std(ddof=1)), mean_gain=float(gain.mean()),
                sigma_code_rel=np.log(rel).std(0, ddof=1).tolist(), I=I.tolist())


def kscale(corner, temp, n=50, seed=13):
    t = tech.measure(corner, temp)
    i_row = 4 * 15 * t["I_u"] / 15 * 1.0                     # full row: 4 columns at q = 15
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0"] + [f"Vk{b} kk{b} 0 0" for b in range(4)]
    for k in range(n):
        L += [f"Ir{k} vdd r{k} {i_row:.6e}", f"Vg{k} g{k} 0 {t['vr'] + 0.5:.4f}",
              sim.inst(f"Xk{k}", "rt5w_kscale", row=f"r{k}", g=f"g{k}", vdd="vdd", vss="vss",
                       **{f"k{b}": f"kk{b}" for b in range(4)})]
    codes = (15, 8, 4, 2, 1)
    ctl = []
    for ks in codes:
        ctl += [f"alter Vk{b} dc = {3.3 if (ks >> b) & 1 else 0}" for b in range(4)] + ["op"]
        ctl += [f"print i(Vg{k})" for k in range(n)]
    vals, _, out = _run("\n".join(L), "\n".join(ctl), corner, temp, ["rt5w_kscale"], seed)
    import re
    allv = [abs(float(m.group(1))) for m in re.finditer(r"^\s*i\(vg\d+\)\s*=\s*([-+0-9.eE]+)", out, re.M)]
    I = np.array(allv).reshape(len(codes), n).T
    lg = np.log(I / (np.array(codes)[None, :] / 15 * i_row))
    return dict(codes=codes, sigma=lg.std(0, ddof=1).tolist(), mean=lg.mean(0).tolist(),
                sigma_rel_to15=(lg - lg[:, :1]).std(0, ddof=1).tolist())


VEC12 = [[0, 0, 0, 0], [18, 16, 0, 0], [10, 10, 10, 10], [5, 8, 4, 4.6], [3, 6, 9, 12], [12, 11.5, 11, 10.5],
         [2, 2, 2, 2], [16, 16, 16, 16], [6, 0, 6, 0], [0, 6, 0, 6], [14, 13, 15, 12], [1, 4, 2, 3]]


def softmax(corner, temp, n=60, seed=14, vecs=VEC12):
    t = tech.measure(corner, temp)
    R_C = S.RC_L * t["R_per_um"]
    I_SUM, nut = 4 * t["I_u"], t["nUT_n"]
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0", f"Vr vr 0 {t['vr']}", f"Vc vcas 0 {t['vcas']}"]
    for k in range(n):
        L += [f"Ib{k} vdd nb{k} {I_SUM / 4:.5e}", f"Ik{k} vdd kb{k} {S.KAPPA * I_SUM:.5e}"]
        L += [f"Ig{k}_{j} vdd g{k}_{j} 0" for j in range(4)]
        L += [f"Vo{k}_{j} o{k}_{j} 0 {S.V_O}" for j in range(4)]
        L.append(sim.inst(f"Xs{k}", "rt5w_softmax", vdd="vdd", vss="vss", vr="vr", vcas="vcas", nbias=f"nb{k}",
                          kbias=f"kb{k}", vb=f"vb{k}", **{f"g{j}": f"g{k}_{j}" for j in range(4)},
                          **{f"out{j}": f"o{k}_{j}" for j in range(4)}))
    ctl = []
    for x in vecs:
        ctl += [f"alter Ig{k}_{j} dc = {x[j] * nut / R_C:.5e}" for k in range(n) for j in range(4)] + ["op"]
        ctl += [f"print -i(Vo{k}_{j})" for k in range(n) for j in range(4)]
    vals, _, out = _run("\n".join(L), "\n".join(ctl), corner, temp, ["rt5w_softmax"], seed)
    import re
    allv = [float(m.group(1)) for m in re.finditer(r"^\s*-i\(vo\d+_\d\)\s*=\s*([-+0-9.eE]+)", out, re.M)]
    I = -np.array(allv).reshape(len(vecs), n, 4)            # [vec, die, row]
    A = I / I.sum(2, keepdims=True)
    X = np.array(vecs, float)
    # per-die fit: ln a_j - ln a_0 = beta (x_j - x_0) + (d_j - d_0); one beta per die, d_0 = 0
    d = np.zeros((n, 4)); beta = np.zeros(n); resid = np.zeros(n); raw = np.zeros(n); after_d = np.zeros(n)
    for k in range(n):
        rows, rhs = [], []
        for v in range(len(vecs)):
            for j in (1, 2, 3):
                if min(A[v, k, j], A[v, k, 0]) < 2e-3:      # below 0.5 LSB: no usable log ratio
                    continue
                r = np.zeros(4); r[0] = X[v, j] - X[v, 0]; r[j] = 1.0
                rows.append(r); rhs.append(math.log(A[v, k, j] / A[v, k, 0]))
        sol = np.linalg.lstsq(np.array(rows), np.array(rhs), rcond=None)[0]
        beta[k] = sol[0]; d[k, 1:] = sol[1:]
        fit = np.array([S.golden(beta[k] * X[v] + d[k]) for v in range(len(vecs))])
        resid[k] = 255 * np.abs(A[:, k, :] - fit).max()
        raw[k] = 255 * np.abs(A[:, k, :] - np.array([S.golden(1.0 * X[v]) for v in range(len(vecs))])).max()
    bnom = float(np.median(beta))
    for k in range(n):
        after_d[k] = 255 * np.abs(A[:, k, :] - np.array([S.golden(bnom * X[v] + d[k]) for v in range(len(vecs))])).max()
    calraw = 255 * np.abs(A - np.array([S.golden(bnom * X[v]) for v in range(len(vecs))])[:, None, :]).max((0, 2))
    dc = d - d.mean(1, keepdims=True)
    return dict(beta_median=bnom, beta_sigma_rel=float(beta.std(ddof=1) / bnom), sigma_d=float(dc[:, :].std(ddof=1) * math.sqrt(4 / 3)),
                d=d.tolist(), max_err_raw_cal=calraw.tolist(), max_err_resid=resid.tolist(), max_err_slope_only=after_d.tolist(),
                A=A.tolist(), vecs=vecs)


def main(corner="tt", temp=27.0, only=None):
    out = {}
    if only == "softmax":
        p = os.path.join(RES, f"sq2_blocks_{corner}.json")
        out = json.load(open(p)) if os.path.exists(p) else {}
        r = softmax(corner, temp); out["softmax"] = r
        _log_sm(r)
        json.dump(out, open(p, "w"))
        return out
    log(OUT, f"=== SQ2 block MC, {corner} {temp:g} C (MC_MM_SWITCH=1)")
    r = keycell(corner, temp); out["keycell"] = r
    log(OUT, f"keycell (50 diodes x 4 cells): sigma ln-gain column part {r['sigma_col']*100:.2f} %, cell part {r['sigma_cell']*100:.2f} %, "
             f"mean {r['mean']*100:+.2f} %; key-law slope {r['nut_mean']*1e3:.2f} mV, sigma {r['nut_sigma_rel']*100:.2f} %")
    r = idac(corner, temp); out["idac"] = r
    log(OUT, f"idac (50): sigma gain {r['sigma_gain']*100:.2f} %, mean {r['mean_gain']*100:+.2f} %; code-dependent sigma (q=1,2,4,8): "
             + ", ".join(f"{r['sigma_code_rel'][q-1]*100:.2f} %" for q in (1, 2, 4, 8)))
    r = kscale(corner, temp); out["kscale"] = r
    json.dump(out, open(os.path.join(RES, f"sq2_blocks_{corner}.json"), "w"))
    log(OUT, "kscale (50): sigma ln-gain at ks " + ", ".join(f"{c}: {s*100:.2f} %" for c, s in zip(r["codes"], r["sigma"]))
             + "; mean " + ", ".join(f"{m*100:+.1f} %" for m in r["mean"]))
    r = softmax(corner, temp); out["softmax"] = r
    _log_sm(r)
    json.dump(out, open(os.path.join(RES, f"sq2_blocks_{corner}.json"), "w"))
    return out


def _log_sm(r):
    log(OUT, f"softmax (60 dies x 12 vectors): beta median {r['beta_median']:.4f} (sigma {r['beta_sigma_rel']*100:.2f} %), "
             f"sigma d_j (per-row log-share offset) {r['sigma_d']*100:.2f} %; max share error per die "
             f"[median / p90 / max] raw-calibrated {np.median(r['max_err_raw_cal']):.2f} / {np.percentile(r['max_err_raw_cal'],90):.2f} / {np.max(r['max_err_raw_cal']):.2f} LSB, "
             f"after removing d_j {np.median(r['max_err_slope_only']):.2f} / {np.percentile(r['max_err_slope_only'],90):.2f} / {np.max(r['max_err_slope_only']):.2f} LSB")


if __name__ == "__main__":
    c = sys.argv[1] if len(sys.argv) > 1 else "tt"
    T = dict(tt=27.0, ss=-40.0, ff=125.0)[c]
    main(c, T, sys.argv[2] if len(sys.argv) > 2 else None)
