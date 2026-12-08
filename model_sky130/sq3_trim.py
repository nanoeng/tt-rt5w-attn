"""SQ3 on sky130: row-trim cell (rt5w_trimcell) step per pump pulse, up/down asymmetry, pulse-to-pulse mismatch
(MC_MM_SWITCH = 1) and hold droop (BSIM leakage, gmin 1e-15) vs temperature.

Pump gate bias as on the chip: pg = PMOS diode of the pump geometry at I_u/34, ng = NMOS diode at I_u/34 (bias.py).
w is written to the column-line level (tech dcol, the key-write level) through vw, then the write gate opens.
Step per pulse = one clock (50 ns, register 0x0A = 1). The gain step of a row is eta = dw / nU_T,p(cell)."""
import json
import os
import re
import sys

import numpy as np

from common import RES, log, sim, tech
from bias import PUMP_P, PUMP_N

OUT = "sq3_trim.txt"
T_CLK = 50e-9


def bench(t, n, pulses, width=1):
    """n trim cells; first `pulses` up pulses then `pulses` down pulses, 1 us apart, after the write at 2 us."""
    i_p = t["I_u"] / 34
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0", f"Ipg pg 0 {i_p:.4e}", f"Ing vdd ng {i_p:.4e}",
         f"XMpg pg pg vdd vdd sky130_fd_pr__pfet_g5v0d10v5 L={PUMP_P['L']} W={PUMP_P['W']} nf=1 m=1",
         f"XMng ng ng vss vss sky130_fd_pr__nfet_g5v0d10v5 L={PUMP_N['L']} W={PUMP_N['W']} nf=1 m=1",
         f"Vmid vmid 0 {t['vmid']:.4f}", f"Vvw vw 0 {t['dcol']:.4f}",
         "Vsel wsel 0 PWL(0 3.3 2u 3.3 2.01u 0)"]
    up, dn = [], []
    for p in range(pulses):
        a = 3e-6 + p * 1e-6
        up += [f"{a:.4e} 0 {a + 1e-9:.4e} 3.3 {a + width * T_CLK:.4e} 3.3 {a + width * T_CLK + 1e-9:.4e} 0"]
        b = 3e-6 + (pulses + p) * 1e-6
        dn += [f"{b:.4e} 0 {b + 1e-9:.4e} 3.3 {b + width * T_CLK:.4e} 3.3 {b + width * T_CLK + 1e-9:.4e} 0"]
    L += [f"Vup up 0 PWL(0 0 {' '.join(up)})", f"Vdn dn 0 PWL(0 0 {' '.join(dn)})",
          "Bupb upb 0 V = 3.3 - v(up)", "Bdnb dnb 0 V = 3.3 - v(dn)"]
    for k in range(n):
        L.append(sim.inst(f"Xt{k}", "rt5w_trimcell", vw="vw", wsel="wsel", up_b="upb", up="up", dn="dn", dn_b="dnb",
                          pg="pg", ng="ng", vmid="vmid", w=f"w{k}", vdd="vdd", vss="vss"))
    return L


def steps(corner, temp, n=40, pulses=8, seed=21, width=1):
    t = tech.measure(corner, temp)
    L = bench(t, n, pulses, width)
    t_end = 3e-6 + 2 * pulses * 1e-6
    samp = [2.9e-6 + p * 1e-6 for p in range(2 * pulses + 1)]
    ctl = [f"tran 5n {t_end:.4e}"]
    for k in range(n):
        for m, ts in enumerate(samp):
            ctl.append(f"meas tran w{k}_{m} find v(w{k}) at={ts:.4e}")
    ctl += [f"print w{k}_{m}" for k in range(n) for m in range(len(samp))]
    vals, _, out = sim.run("\n".join(L), "\n".join(ctl), corner, temp, blocks=["rt5w_trimcell"], mc=True,
                           options=f"seed={seed}", timeout=7200)
    W = np.array([[vals[f"w{k}_{m}"] for m in range(len(samp))] for k in range(n)])
    d = np.diff(W, axis=1)
    up, dn = d[:, :pulses], -d[:, pulses:]
    return dict(up_mean=float(up.mean()), dn_mean=float(dn.mean()), up_sigma=float(up.mean(1).std(ddof=1)),
                dn_sigma=float(dn.mean(1).std(ddof=1)), asym=float(up.mean() / dn.mean() - 1),
                asym_sigma=float((up.mean(1) / dn.mean(1) - 1).std(ddof=1)), W0=W[:, 0].tolist())


def droop(corner, temp, hold=1e-3):
    """Nominal cell, written at dcol, pumps idle, hold for `hold`; also with w 0.3 V above / below dcol."""
    t = tech.measure(corner, temp)
    L = bench(t, 1, 1)
    L = [l for l in L if not l.startswith(("Vup", "Vdn"))] + ["Vup up 0 0", "Vdn dn 0 0"]
    res = {}
    for dv in (0.0, 0.3, -0.3):
        L2 = [l if not l.startswith("Vvw") else f"Vvw vw 0 {t['dcol'] + dv:.4f}" for l in L]
        ctl = (f"tran 1u {hold + 3e-6:.4e} 0 1u\nmeas tran wa find v(w0) at=3e-6\nmeas tran wb find v(w0) at={hold + 3e-6:.4e}\n"
               "print wa\nprint wb")
        vals, _, _ = sim.run("\n".join(L2), ctl, corner, temp, blocks=["rt5w_trimcell"], timeout=3600)
        res[dv] = (vals["wb"] - vals["wa"]) / hold        # V/s
    return res


def main():
    out = {}
    for c, T in (("tt", 27.0), ("ss", -40.0), ("ff", 125.0)):
        t = tech.measure(c, T)
        st = steps(c, T)
        nut = t.get("nUT_p_cell", t["nUT_p"])
        st["eta"] = st["up_mean"] / nut
        out[f"{c}_{int(T)}"] = st
        log(OUT, f"{c} {T:5.0f} C: step up {st['up_mean']*1e3:.3f} mV (sigma over cells {st['up_sigma']*1e3:.3f} mV), "
                 f"down {st['dn_mean']*1e3:.3f} mV (sigma {st['dn_sigma']*1e3:.3f}); asymmetry {st['asym']*100:+.2f} % "
                 f"(sigma {st['asym_sigma']*100:.2f} %); eta = dw/nU_T,p = {st['eta']*100:.3f} % per pulse")
    for c, T in (("tt", 27.0), ("tt", 85.0), ("ff", 125.0), ("ss", -40.0)):
        d = droop(c, T)
        out[f"droop_{c}_{int(T)}"] = d
        log(OUT, f"droop {c} {T:5.0f} C (1 ms hold, gmin 1e-15): " + ", ".join(f"w-dcol {dv:+.1f} V: {v*1e3:+.3f} mV/ms" if False else f"w-dcol {dv:+.1f} V: {v*1e-3*1e6:+.2f} uV/ms" for dv, v in d.items()))
    json.dump({k: (v if not isinstance(v, dict) else {str(a): b for a, b in v.items()}) for k, v in out.items()},
              open(os.path.join(RES, "sq3_trim.json"), "w"), indent=1)


def widths():
    for c, T in (("tt", 27.0), ("ss", -40.0), ("ff", 125.0), ("tt", 85.0)):
        for w in (1, 2, 4, 8):
            st = steps(c, T, n=10, pulses=4, width=w)
            log(OUT, f"width {w} clocks, {c} {T:5.0f} C: up {st['up_mean']*1e3:+.3f} mV, down {st['dn_mean']*1e3:+.3f} mV (10 cells)")


if __name__ == "__main__":
    import sys
    widths() if len(sys.argv) > 1 and sys.argv[1] == "widths" else main()
