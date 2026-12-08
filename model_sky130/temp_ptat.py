"""Temperature on sky130 (nominal tt models, full chain rt5w_analog with the real bias block):
keys written once at 27 C (storage voltages h fixed, as on silicon), then the die is taken to T.
Reported per T: I_u, the fitted score scale x_spice / x_model (1 = no drift), max code error vs the 27 C ideal codes.
Prediction (law): scores x = I R_c / nU_T,n with I ~ PTAT/R cancel to first order; the stored keys k = exp(-V_w/nU_T,p)
flatten as 1/T (ln k(T) = ln k(27 C) * 300.15/(273.15 + T)), so vectors that rely on small keys drift."""
import json
import math
import os

import numpy as np

from common import RES, log, sim, tech
import tb_chain as C

OUT = "temp_ptat.txt"
VECS = [([15, 8, 4, 0], [[1, 0.2, 0.2, 1], [0.2, 1, 0.2, 1], [0.2, 0.2, 1, 1], [0.6, 0.6, 0.6, 1]], [15] * 4),
        ([15, 15, 15, 15], [[1] * 4, [16 / 18] * 4, [0.05] * 4, [0.05] * 4], [15] * 4),
        ([7, 7, 7, 7], [[1, 1, 1, 1], [0.8] * 4, [0.6] * 4, [0.4] * 4], [15] * 4)]


def shares_at(T, vec, h27, w27):
    q, k, ks = vec
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0", "Vben bias_en 0 3.3", "Vvbp vb_probe_en 0 0", "Vua2 ua2 0 2.0",
         "Vua0 ua0 0 1.0", "Vrst adc_rst 0 3.3", "Vlat adc_lat 0 0"]
    for i in range(4):
        for b in range(4):
            L += [f"Vq{i}_{b} q{i}_{b} 0 {3.3 * ((q[i] >> b) & 1)}", f"Vk{i}_{b} k{i}_{b} 0 {3.3 * ((ks[i] >> b) & 1)}"]
    L += [f"Vws{n} wsel{n} 0 0" for n in range(20)]
    L += [f"Vpu{j} pump_up{j} 0 0" for j in (1, 2, 3)] + [f"Vpd{j} pump_dn{j} 0 0" for j in (1, 2, 3)]
    L += [f"Vch{j} adc_ch{j} 0 0" for j in range(4)] + [f"Vd{kk} dac{kk} 0 0" for kk in range(8)]
    L.append(sim.inst("Xa", "rt5w_analog", **{p: p for p in sim.ports("rt5w_analog")}))
    for j in range(4):
        L.append(f"Vw{j} {C.node_w(j)} 0 {w27:.4f}")
        L += [f"Vh{j}{i} {C.node_h(j, i)} 0 {h27[j][i]:.5f}" for i in range(4)]
    ctl = "op\n" + "\n".join(f"print @m.xa.xsm.xmo{j}.msky130_fd_pr__pfet_g5v0d10v5[id]\nprint @m.xa.xsm.xmr{j}.msky130_fd_pr__nfet_g5v0d10v5[id]" for j in range(4)) \
        + "\nprint v(xa.ua0)\nprint i(Vua0)\nprint v(xa.vb)"
    vals, _, _ = sim.run("\n".join(L), ctl, "tt", T, blocks=C.BLOCKS, options="rshunt=1e12")
    I = np.array([abs(vals[f"@m.xa.xsm.xmo{j}.msky130_fd_pr__pfet_g5v0d10v5[id]"]) - abs(vals[f"@m.xa.xsm.xmr{j}.msky130_fd_pr__nfet_g5v0d10v5[id]"]) for j in range(4)])
    return np.clip(I, 0, None) / np.clip(I, 0, None).sum(), abs(vals["i(vua0)"]), vals["v(xa.vb)"]


def main_rewrite():
    """keys re-written at each T with the key law at that T (nU_T,p(T), column level dcol(T)): on silicon the host
    reads I_u on ua[0] (PTAT) as the thermometer and rescales V_w = -nU_T,p(T) ln k."""
    log(OUT, "=== temperature (tt models), keys RE-WRITTEN at each T (V_w scaled with nU_T,p(T)); codes vs ideal")
    out = []
    for T in (-40.0, 0.0, 27.0, 60.0, 85.0, 125.0):
        nu = C.nut_p("tt", T); w = tech.measure("tt", T)["dcol"]; g0 = C.G0("tt", T)
        row = dict(T=T, vec=[])
        for v in VECS:
            q, k, ks = v
            h = [[(w - nu * math.log(k[j][i]) + nu * math.log(g0)) for i in range(4)] for j in range(4)]
            a, iu, vb = shares_at(T, v, h, w)
            want, x = C.model_codes(q, k, ks)
            codes = np.minimum(255, np.floor(255 * a + 0.5))
            row["vec"].append(dict(codes=codes.tolist(), want=want, err=float(np.abs(codes - np.array(want)).max())))
        out.append(row)
        log(OUT, f"T {T:6.1f} C (re-written): " + "; ".join(f"codes {[int(c) for c in r['codes']]} err {r['err']:.0f} LSB" for r in row["vec"]))
        json.dump(out, open(os.path.join(RES, "temp_ptat_rewrite.json"), "w"), indent=1)


def main():
    nu = C.nut_p("tt", 27.0); w27 = tech.measure("tt", 27.0)["dcol"]; g0 = C.G0("tt", 27.0)
    log(OUT, "=== temperature (tt models), keys written at 27 C and held; codes vs the 27 C ideal codes")
    out = []
    for T in (-40.0, 0.0, 27.0, 60.0, 85.0, 125.0):
        row = dict(T=T, vec=[])
        for v in VECS:
            q, k, ks = v
            h27 = [[(w27 - nu * math.log(k[j][i]) + nu * math.log(g0)) for i in range(4)] for j in range(4)]
            a, iu, vb = shares_at(T, v, h27, w27)
            want, x = C.model_codes(q, k, ks)
            xm = 0.3 * np.array(ks) / 15 * (np.array(k) @ np.array(q, float))
            best = min((float(np.abs(a - np.exp(sc * xm - (sc * xm).max()) / np.exp(sc * xm - (sc * xm).max()).sum()).max()), sc)
                       for sc in np.arange(0.5, 1.6, 0.0025))
            codes = np.minimum(255, np.floor(255 * a + 0.5))
            row["vec"].append(dict(codes=codes.tolist(), want=want, err=float(np.abs(codes - np.array(want)).max()), scale=best[1], vb=vb))
            row["I_u_monitor"] = iu
        out.append(row)
        log(OUT, f"T {T:6.1f} C: I_u monitor {row['I_u_monitor']*1e9:6.1f} nA; " + "; ".join(
            f"codes {[int(c) for c in r['codes']]} (ideal {r['want']}) err {r['err']:.0f} LSB, x-scale {r['scale']:.3f}" for r in row["vec"]))
        json.dump(out, open(os.path.join(RES, "temp_ptat.json"), "w"), indent=1)


if __name__ == "__main__":
    import sys
    main_rewrite() if len(sys.argv) > 1 else main()
