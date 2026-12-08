"""Supply power (6 us transient; one adc_lat pulse resolves the SR latch; I_DD averaged over 5..6 us) of the RT5W analog macro (sky130, 3.3 V VAPWR), task: camp-3 comparison, 2026-12-03.

Operating-point supply current of rt5w_analog (bias, IDACs, array, k-scale, softmax, readout incl. DAC and
comparator bias) for one attention vector, at tt/27, ss/-40, ff/125:
  * active: bias on, readout channel 0 selected, DAC at mid code (128), V_B probe off
  * active + V_B probe: as active, V_B buffer on (needed only for tile merging / VBCAL)
  * gated: bias_en = 0 (keep-alive only)
Softmax core alone: rt5w_softmax with its bias and score currents supplied from VDD (as tb_softmax.py).
Energy per decision = P_active x T_pass (settle window + 4 channels x 8 SAR bits x ADCT clocks at 20 MHz).
"""
import math

import numpy as np

import sim
import tech
import tb_chain as C
import tb_softmax as S

Q = [15, 8, 4, 0]
K = [[1, 0.2, 0.2, 1], [0.2, 1, 0.2, 1], [0.2, 0.2, 1, 1], [0.6, 0.6, 0.6, 1]]
KS = [15] * 4
T_CLK = 50e-9
SETTLE_CLK, ADCT = 1000, 16


def macro_current(corner, temp, bias_en=3.3, probe=0.0, ch=0, dac=128):
    nu = C.nut_p(corner, temp)
    w_ref = tech.measure(corner, temp)["dcol"]
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0", f"Vben bias_en 0 {bias_en}", f"Vvbp vb_probe_en 0 {probe}",
         "Vua2 ua2 0 2.0", "Vua0 ua0 0 1.0", "Vrst adc_rst 0 0", "Vlat adc_lat 0 PWL(0 0 1u 0 1.001u 3.3 1.1u 3.3 1.101u 0)"]
    for i in range(4):
        for b in range(4):
            L.append(f"Vq{i}_{b} q{i}_{b} 0 {3.3 * ((Q[i] >> b) & 1)}")
            L.append(f"Vk{i}_{b} k{i}_{b} 0 {3.3 * ((KS[i] >> b) & 1)}")
    L += [f"Vws{n} wsel{n} 0 0" for n in range(20)]
    L += [f"Vpu{j} pump_up{j} 0 0" for j in (1, 2, 3)] + [f"Vpd{j} pump_dn{j} 0 0" for j in (1, 2, 3)]
    L += [f"Vch{j} adc_ch{j} 0 {3.3 if j == ch else 0}" for j in range(4)]
    L += [f"Vd{kk} dac{kk} 0 {3.3 * ((dac >> kk) & 1)}" for kk in range(8)]
    L.append(sim.inst("Xa", "rt5w_analog", **{p: p for p in sim.ports("rt5w_analog")}))
    # one adc_lat pulse at 1 us resolves the NAND SR latch; without it the DC solution sits at the latch's metastable
    # mid-rail point and the NAND stages draw ~71 uA of crowbar current that silicon never sees
    for j in range(4):
        L.append(f"Vw{j} {C.node_w(j)} 0 {w_ref:.4f}")
        for i in range(4):
            h = (w_ref - nu * math.log(K[j][i]) + nu * math.log(C.G0(corner, temp))) if K[j][i] > 0 else 3.3
            L.append(f"Vh{j}{i} {C.node_h(j, i)} 0 {h:.5f}")
    vals, _, _ = sim.run("\n".join(L), "tran 20n 6u\nmeas tran idd avg i(Vdd) from=5u to=6u\nprint idd", corner, temp, blocks=C.BLOCKS, options="rshunt=1e12")
    return -vals["idd"]


def softmax_current(corner, temp):
    t = tech.measure(corner, temp)
    R_C = S.RC_L * t["R_per_um"]
    I_SUM, nut = 4 * t["I_u"], t["nUT_n"]
    x = [18, 16, 0, 0]
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0", f"Vr vr 0 {t['vr']}", f"Vc vcas 0 {t['vcas']}",
         f"Ib vdd nb {I_SUM / 4:.5e}", f"Ik vdd kb {S.KAPPA * I_SUM:.5e}"]
    L += [f"Ig{j} vdd g{j} {x[j] * nut / R_C:.5e}" for j in range(4)]
    L += [f"Vo{j} o{j} 0 {S.V_O}" for j in range(4)]
    L.append(sim.inst("Xs", "rt5w_softmax", vdd="vdd", vss="vss", vr="vr", vcas="vcas", nbias="nb", kbias="kb",
                      vb="vb", **{f"g{j}": f"g{j}" for j in range(4)}, **{f"out{j}": f"o{j}" for j in range(4)}))
    vals, _, _ = sim.run("\n".join(L), "op\nprint -i(Vdd)", corner, temp, blocks=["rt5w_softmax"])
    return vals["-i(vdd)"]


if __name__ == "__main__":
    T_pass = (SETTLE_CLK + 4 * 8 * ADCT) * T_CLK
    print(f"T_pass = {T_pass * 1e6:.1f} us (settle {SETTLE_CLK} clk + 4 ch x 8 bit x {ADCT} clk, 20 MHz)")
    for c, T in (("tt", 27), ("ss", -40), ("ff", 125)):
        ia = macro_current(c, T)
        ip = macro_current(c, T, probe=3.3)
        ig = macro_current(c, T, bias_en=0.0)
        isx = softmax_current(c, T)
        print(f"{c} {T:4d} C: macro active {ia * 1e6:7.3f} uA = {3.3 * ia * 1e6:6.2f} uW | +V_B probe {ip * 1e6:7.3f} uA | "
              f"gated {ig * 1e9:8.1f} nA | softmax core {isx * 1e6:6.3f} uA = {3.3 * isx * 1e6:5.2f} uW | "
              f"E/pass {3.3 * ia * T_pass * 1e9:6.2f} nJ | softmax core E over settle window {3.3 * isx * SETTLE_CLK * T_CLK * 1e9:5.3f} nJ")
