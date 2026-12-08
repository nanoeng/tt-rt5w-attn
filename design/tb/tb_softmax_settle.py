"""Settling time and energy of the RT5W softmax core (sky130), task: camp-3 comparison, 2026-12-03.

Step response: score currents step at t = 1 us from x = (0,0,0,0) to x = (18,16,0,0) (and back-to-back
(12,12,12,12) -> (18,0,0,0)); settling time = last time any output share leaves +-0.5 LSB (1/510) of its final
value. Energy per decision = core supply power x settling time (bias and score currents supplied from VDD,
as tb_softmax.py / tb_power.py). Parasitics: schematic level (no PEX), so this is a lower bound.
"""
import numpy as np

import sim
import tech
import tb_softmax as S


def settle(corner, temp, x0, x1, t_end=40e-6):
    t = tech.measure(corner, temp)
    R_C = S.RC_L * t["R_per_um"]
    I_SUM, nut = 4 * t["I_u"], t["nUT_n"]
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0", f"Vr vr 0 {t['vr']}", f"Vc vcas 0 {t['vcas']}",
         f"Ib vdd nb {I_SUM / 4:.5e}", f"Ik vdd kb {S.KAPPA * I_SUM:.5e}"]
    for j in range(4):
        a, b = x0[j] * nut / R_C, x1[j] * nut / R_C
        L.append(f"Ig{j} vdd g{j} PWL(0 {a:.5e} 1u {a:.5e} 1.001u {b:.5e})")
    L += [f"Vo{j} o{j} 0 {S.V_O}" for j in range(4)]
    L.append(sim.inst("Xs", "rt5w_softmax", vdd="vdd", vss="vss", vr="vr", vcas="vcas", nbias="nb", kbias="kb",
                      vb="vb", **{f"g{j}": f"g{j}" for j in range(4)}, **{f"out{j}": f"o{j}" for j in range(4)}))
    ctl = (f"tran 20n {t_end:.3e}\n" + "set wr_singlescale\nwrdata /tmp/settle.txt " + " ".join(f"i(Vo{j})" for j in range(4)) + " i(Vdd)\n"
           + f"meas tran idd avg i(Vdd) from={t_end - 5e-6:.3e} to={t_end:.3e}\nprint idd")
    vals, _, _ = sim.run("\n".join(L), ctl, corner, temp, blocks=["rt5w_softmax"])
    d = np.loadtxt("/tmp/settle.txt")
    tt = d[:, 0]
    I = -np.stack([d[:, 1 + j] for j in range(4)], 1)
    a = I / I.sum(1, keepdims=True)
    fin = a[-1]
    bad = np.abs(a - fin).max(1) > 0.5 / 255
    after = tt > 1e-6
    idx = np.where(bad & after)[0]
    ts = (tt[idx[-1]] - 1e-6) if len(idx) else 0.0
    return ts, -vals["idd"], fin


if __name__ == "__main__":
    for c, T in (("tt", 27), ("ss", -40), ("ff", 125)):
        for x0, x1 in (((0, 0, 0, 0), (18, 16, 0, 0)), ((12, 12, 12, 12), (18, 0, 0, 0))):
            ts, idd, fin = settle(c, T, x0, x1)
            p = 3.3 * idd
            print(f"{c} {T:4d} C  {x0}->{x1}: settle(0.5 LSB) {ts * 1e6:6.2f} us  P {p * 1e6:5.2f} uW  "
                  f"E {p * ts * 1e12:7.1f} pJ ({p * ts * 1e12 / 4:6.1f} pJ/element)  codes {np.round(255 * fin).astype(int)}")
