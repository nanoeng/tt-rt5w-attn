"""M (falsification set) on sky130: the R7 limit. R7 was 'V_B within the probe amplifier range' with the gf180
range (1.3 V). On sky130 the requirement is the V_B buffer's linear range: sweep the buffer input (V_B) from 0.6 to
2.5 V at the three corners, residual of ua[1] - V_B after a straight-line fit (VBCAL) over 1.2..2.3 V; the R7 limit
is the V_B range where that residual stays within 3 mV."""
import json
import os

import numpy as np

from common import RES, log, sim, tech

OUT = "m_requirements.txt"


def sweep(corner, temp):
    L = ["Vdd vdd 0 3.3", "Vss vss 0 0", f"Vvbn vbn 0 {tech.measure(corner, temp)['vbn']:.4f}", "Ven en 0 3.3",
         "Vvb vb 0 1.3", "Rp pad 0 1Meg", "Cp pad 0 10p", sim.inst("Xb", "rt5w_vbbuf", **{p: p for p in sim.ports("rt5w_vbbuf")})]
    ctl = "dc Vvb 0.6 2.5 0.01\nwrdata __DATA__ v(pad)"
    _, tab, _ = sim.run("\n".join(L), ctl, corner, temp, blocks=["rt5w_vbbuf"])
    vb, pad = tab[:, 0], tab[:, 1]
    m = (vb >= 1.2) & (vb <= 2.3)
    fit = np.polyfit(vb[m], pad[m], 1)
    r = 1e3 * (pad - np.polyval(fit, vb))
    ok = np.abs(r) <= 3.0
    # contiguous range around 1.75 V
    i0 = int(np.argmin(np.abs(vb - 1.75)))
    lo = i0
    while lo > 0 and ok[lo - 1]:
        lo -= 1
    hi = i0
    while hi < len(vb) - 1 and ok[hi + 1]:
        hi += 1
    return dict(lo=float(vb[lo]), hi=float(vb[hi]), slope=float(fit[0]), resid_at_09=float(np.interp(0.91, vb, r)))


def main():
    out = {}
    for c, T in (("tt", 27.0), ("ss", -40.0), ("ff", 125.0)):
        r = sweep(c, T); out[c] = r
        log(OUT, f"V_B buffer {c} {T:5.0f} C: linear (<= 3 mV after VBCAL) for V_B in {r['lo']:.2f}..{r['hi']:.2f} V; slope {r['slope']:.4f}; "
                 f"residual at V_B = 0.91 V: {r['resid_at_09']:+.1f} mV")
    lo = max(r["lo"] for r in out.values()); hi = min(r["hi"] for r in out.values())
    log(OUT, f"R7 (sky130) := V_B within {lo:.2f}..{hi:.2f} V (all corners). Falsification record (2026-11-21): V_B 0.91..1.73 V.")
    json.dump(out, open(os.path.join(RES, "m_r7_vbbuf.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
