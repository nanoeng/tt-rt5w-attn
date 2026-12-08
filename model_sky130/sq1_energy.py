"""SQ1 on sky130: energy per softmax decision vs bias level (settling-energy law).

Law (weak inversion): the slowest node is V_B (C_B to the shared source), tau = C_B nU_T / I_tail, settling to
1/2 LSB of B = 8 bits takes T_s = tau ln 2^(B+1); with P = V_DD I_total,
    E_dec = V_DD I_total T_s = kappa E0,   E0 = V_DD C_B nU_T ln 2^(B+1),   kappa = (I_total / I_tail) (T_s / T_s,ideal)
independent of the bias level while every exponentiator stays in weak inversion.

Sweep: a family of softmax cores designed for bias s * I_u (tail, keep-alive and score currents x s, R_c / s so the
score scale x is unchanged), s = 1/8 .. 16. Measured per s: settling time (0.5 LSB, two steps), core and score-branch
power, E_dec, C_B (cgg of the drawn MOS cap at the op), the exponentiators' gm/ID and inversion coefficient, and the
DC share error against softmax(x) after one fitted score scale per s (epsilon_law)."""
import json
import math
import os

import numpy as np

from common import CORNERS, RES, VDD, log, netlist_dir, scaled_netlist_dir, sim, tech
import tb_softmax as S

# keep-alive per PMOS diode on the chip: bias.py kbias = I_u/25 into the 1:1 KA diode -> KAPPA = (I_u/25)/(4 I_u).
# (tb_softmax.KAPPA = 0.04 is 4x the chip value; the 2026-12-03 camp-3 settle/energy numbers used it.)
S.KAPPA = 0.01

OUT = "sq1_energy.txt"
SCALES = (0.125, 0.25, 0.5, 1, 2, 4, 8, 16)
STEPS = (((0, 0, 0, 0), (18, 16, 0, 0)), ((12, 12, 12, 12), (18, 0, 0, 0)))
ME = "@m.xs.xme{j}.msky130_fd_pr__nfet_g5v0d10v5"
CB = "@m.xs.xcb.msky130_fd_pr__nfet_g5v0d10v5[cgg]"


def tb_lines(t, s, x_of_t):
    """x_of_t(j) -> PWL text of score j (in units of x). Score sources on their own supply (vdds)."""
    R_C = S.RC_L * t["R_per_um"] / s
    I_SUM, nut = 4 * t["I_u"] * s, t["nUT_n"]
    L = ["Vdd vdd 0 3.3", "Vdds vdds 0 3.3", "Vss vss 0 0", f"Vr vr 0 {t['vr']}", f"Vc vcas 0 {t['vcas']}",
         f"Ib vdd nb {I_SUM / 4:.5e}", f"Ik vdd kb {S.KAPPA * I_SUM:.5e}"]
    for j in range(4):
        L.append(f"Ig{j} vdds g{j} {x_of_t(j, nut / R_C)}")
    L += [f"Vo{j} o{j} 0 {S.V_O}" for j in range(4)]
    L.append(sim.inst("Xs", "rt5w_softmax", vdd="vdd", vss="vss", vr="vr", vcas="vcas", nbias="nb", kbias="kb",
                      vb="vb", **{f"g{j}": f"g{j}" for j in range(4)}, **{f"out{j}": f"o{j}" for j in range(4)}))
    return L


def settle(corner, temp, s, x0, x1):
    t = tech.measure(corner, temp)
    t_end = 1e-6 + min(400e-6, 60e-6 / s)
    tstep = max(2e-9, min(50e-9, 20e-9 / s))
    pwl = lambda j, k: f"PWL(0 {x0[j] * k:.5e} 1u {x0[j] * k:.5e} 1.001u {x1[j] * k:.5e})"  # noqa: E731
    L = tb_lines(t, s, pwl)
    win = min(5e-6, 0.1 * t_end)
    ctl = (f"tran {tstep:.3e} {t_end:.3e}\nset wr_singlescale\nwrdata __DATA__ " + " ".join(f"i(Vo{j})" for j in range(4))
           + f"\nmeas tran idd avg i(Vdd) from={t_end - win:.3e} to={t_end:.3e}\nprint idd"
           + f"\nmeas tran ids avg i(Vdds) from={t_end - win:.3e} to={t_end:.3e}\nprint ids")
    vals, d, _ = sim.run("\n".join(L), ctl, corner, temp, blocks=["rt5w_softmax"], timeout=3600)
    tt = d[:, 0]
    I = -np.stack([d[:, 1 + j] for j in range(4)], 1)
    a = I / I.sum(1, keepdims=True)
    fin = a[-1]
    bad = np.abs(a - fin).max(1) > 0.5 / 255
    idx = np.where(bad & (tt > 1e-6))[0]
    ts = (tt[idx[-1]] - 1e-6) if len(idx) else 0.0
    # decay constant of the losing output (j = 3): excess share from 10 % to 1 % of its peak
    e = np.abs(a[:, 3] - fin[3]); m = tt > 1e-6; em = e[m].max()
    t1 = tt[m][np.where(e[m] > 0.1 * em)[0][-1]]; t2 = tt[m][np.where(e[m] > 0.01 * em)[0][-1]]
    tau = (t2 - t1) / math.log(10)
    return ts, -vals["idd"], -vals["ids"], fin, tt[-1] - 1e-6, tau


def op_info(corner, temp, s, x):
    t = tech.measure(corner, temp)
    L = tb_lines(t, s, lambda j, k: f"{x[j] * k:.5e}")
    ctl = "op\n" + "\n".join(f"print {ME.format(j=j)}[gm]\nprint {ME.format(j=j)}[id]" for j in range(4)) + f"\nprint {CB}"
    vals, _, _ = sim.run("\n".join(L), ctl, corner, temp, blocks=["rt5w_softmax"])
    gm = np.array([vals[f"{ME.format(j=j)}[gm]".lower()] for j in range(4)])
    idd = np.array([vals[f"{ME.format(j=j)}[id]".lower()] for j in range(4)])
    return gm, idd, vals[CB.lower()]


def law_error(corner, temp, s):
    """DC share error vs softmax over the tb_softmax vectors, after one fitted score scale (what VBCAL / the
    chain calibration absorbs)."""
    t = tech.measure(corner, temp)
    vecs = S.VECTORS
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0"]
    R_C = S.RC_L * t["R_per_um"] / s
    I_SUM, nut = 4 * t["I_u"] * s, t["nUT_n"]
    for k, x in enumerate(vecs):
        L += [f"Vr{k} vr{k} 0 {t['vr']}", f"Vc{k} vc{k} 0 {t['vcas']}", f"Ib{k} vdd nb{k} {I_SUM / 4:.5e}",
              f"Ik{k} vdd kb{k} {S.KAPPA * I_SUM:.5e}"]
        L += [f"Ig{k}_{j} vdd g{k}_{j} {x[j] * nut / R_C:.5e}" for j in range(4)]
        L += [f"Vo{k}_{j} o{k}_{j} 0 {S.V_O}" for j in range(4)]
        L.append(sim.inst(f"Xs{k}", "rt5w_softmax", vdd="vdd", vss="vss", vr=f"vr{k}", vcas=f"vc{k}", nbias=f"nb{k}",
                          kbias=f"kb{k}", vb=f"vb{k}", **{f"g{j}": f"g{k}_{j}" for j in range(4)},
                          **{f"out{j}": f"o{k}_{j}" for j in range(4)}))
    ctl = "op\n" + "\n".join(f"print -i(Vo{k}_{j})" for k in range(len(vecs)) for j in range(4))
    vals, _, _ = sim.run("\n".join(L), ctl, corner, temp, blocks=["rt5w_softmax"])
    A = [np.array([-vals[f"-i(vo{k}_{j})"] for j in range(4)]) for k in range(len(vecs))]
    A = [a / a.sum() for a in A]
    best = min((max(float(np.abs(255 * (a - S.golden(np.array(x) * sc))).max()) for a, x in zip(A, vecs)), sc)
               for sc in np.arange(0.6, 1.5, 0.0025))
    return best[0], best[1]


def ic_from(gm, i, nut):
    """Inversion coefficient from the EKV interpolation gm/ID = 2 / (nU_T (1 + sqrt(1 + 4 IC)))."""
    r = (2.0 / (nut * gm / i)) - 1.0
    return max(0.0, (r * r - 1.0) / 4.0)


def main(corners=CORNERS, scales=SCALES):
    rows = []
    log(OUT, "SQ1 sky130 -- energy per softmax decision vs bias scale s (task 2026-12-08)")
    log(OUT, "Law: E_dec = V_DD I_tot T_s; slow node = losing PMOS diode at the keep-alive I_K; E0 = V_DD C_dp nU_T,p ln 2^9;")
    log(OUT, "kappa = E/E0 = (I_tot/I_K) * (T_s/(tau_K ln 2^9)).  Keep-alive = chip value I_u/25 per diode.")
    log(OUT, "s  I_tail[nA]  IC_max  gm/ID_max  C_B[pF]  Ts1[us] Ts2[us]  I_core[uA] I_score[uA]  E1[pJ] E2[pJ]  tauK[us] Cdp[pF] E0[pJ]  kappa1 kappa2  I/IK T/tau  eps_law[LSB] xscale")
    for corner, temp in corners:
        t = tech.measure(corner, temp)
        log(OUT, f"--- {corner} {temp:g} C: I_u {t['I_u']*1e9:.1f} nA, nU_T,n {t['nUT_n']*1e3:.2f} mV")
        for s in scales:
            nd = scaled_netlist_dir(s)
            with netlist_dir(nd):
                res = [settle(corner, temp, s, x0, x1) for x0, x1 in STEPS]
                gm, idd, cb = op_info(corner, temp, s, (18, 16, 0, 0))
                eps, sc = law_error(corner, temp, s)
            itail = 4 * t["I_u"] * s
            nut = t["nUT_n"]
            j = int(np.argmax(idd))
            ic = ic_from(gm[j], idd[j], nut)
            i_k = S.KAPPA * 4 * t["I_u"] * s                 # keep-alive per diode (the slow branch)
            tau = res[0][5]
            nut_p = t["nUT_p"]
            c_dp = tau * i_k / nut_p                            # effective capacitance of a losing diode node
            e0 = VDD * c_dp * nut_p * math.log(2 ** 9)          # dominant-node unit energy
            E = [VDD * (r[1] + r[2]) * r[0] for r in res]
            kap = [e / e0 for e in E]
            k_i = (res[0][1] + res[0][2]) / i_k                 # I_total / I_slow
            k_t = res[0][0] / (tau * math.log(2 ** 9))          # T_s / (tau_K ln 2^(B+1))
            sat = any(r[0] > 0.8 * r[4] for r in res)
            row = dict(corner=corner, temp=temp, s=s, I_tail=itail, I_K=i_k, tau_K=tau, C_dp=c_dp, IC=ic, gm_id=float(gm[j] / idd[j]), C_B=cb,
                       Ts=[r[0] for r in res], I_core=res[0][1], I_score=res[0][2], E=E, E0=e0, kappa=kap,
                       k_I=k_i, k_T=k_t, eps_law=eps, x_scale=sc, codes=[list(np.round(255 * r[3]).astype(int).tolist()) for r in res],
                       window_limited=sat)
            rows.append(row)
            log(OUT, f"{s:<6g} {itail*1e9:8.1f}  {ic:6.3f}  {gm[j]/idd[j]:6.2f}  {cb*1e12:6.3f}  "
                     f"{res[0][0]*1e6:6.2f} {res[1][0]*1e6:6.2f}  {res[0][1]*1e6:7.3f} {res[0][2]*1e6:7.3f}  "
                     f"{E[0]*1e12:7.1f} {E[1]*1e12:7.1f}  {tau*1e6:6.2f} {c_dp*1e12:6.3f} {e0*1e12:5.3f}  {kap[0]:6.1f} {kap[1]:6.1f}  "
                     f"{k_i:6.1f} {k_t:5.2f}  {eps:5.2f} {sc:.3f}{'  WINDOW-LIMITED' if sat else ''}")
            json.dump(rows, open(os.path.join(RES, "sq1_energy.json"), "w"), indent=1)
    return rows


if __name__ == "__main__":
    import sys
    sc = tuple(float(v) for v in sys.argv[1].split(",")) if len(sys.argv) > 1 else SCALES
    co = [c for c in CORNERS if len(sys.argv) < 3 or c[0] in sys.argv[2].split(",")]
    main(co, sc)
