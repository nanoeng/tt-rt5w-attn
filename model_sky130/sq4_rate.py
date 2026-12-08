"""SQ4 on sky130: decision-rate rule r* = (P_inc - P_off) / (E_dec + E_wake) with the measured macro powers
(results/camp3_power_settle_2026-12-03_UTC.txt: rt5w_analog transient with the real bias block, chip keep-alive),
the settling time of the losing branch at the chip keep-alive (sq1_energy.json, s = 1) and the controller timing
(rt5w_ctrl.v: settle window W clocks + 4 channels x 8 bits x ADCT 16 clocks at 20 MHz; wake-up after bias enable).
E_wake = P_active x t_wake, t_wake = 60 us (bias settled ~60 us after enable, RTL+SPICE co-sim cs03, tt).
Incumbents (Lite B): ADXL367 motion/step logic 1.78 uW; HM0360 always-on vision 500 uW (P_inc = what the host saves).
Only the 3.3 V analog macro is counted (the 1.8 V controller and the host are not)."""
import json
import os

from common import RES, log

OUT = "sq4_rate.txt"
MACRO = {"tt": (16.915e-6, 3.545e-6), "ss": (13.483e-6, 3.323e-6), "ff": (21.918e-6, 3.960e-6)}   # active, gated (A)
TCLK, SAR = 50e-9, 4 * 8 * 16
T_WAKE = 60e-6
INC = {"ADXL367 (1.78 uW)": 1.78e-6, "HM0360 (500 uW)": 500e-6}


def main():
    s1 = json.load(open(os.path.join(RES, "sq1_energy.json")))
    ts = {r["corner"]: max(r["Ts"]) for r in s1 if r["s"] == 1}
    out = {}
    log(OUT, "=== SQ4 decision-rate rule, sky130 macro (3.3 V analog only)")
    for c, (ia, ig) in MACRO.items():
        pa, pg = 3.3 * ia, 3.3 * ig
        for W_clk in (1000, int(round(1.25 * ts[c] / TCLK / 10) * 10)):
            t_pass = (W_clk + SAR) * TCLK
            e_dec = pa * t_pass
            e_wake = pa * T_WAKE
            r_max = 1 / (t_pass + T_WAKE)
            row = dict(corner=c, window_clk=W_clk, t_pass=t_pass, E_dec=e_dec, E_wake=e_wake, P_off=pg, r_max_gated=r_max,
                       r_max_on=1 / t_pass)
            txt = []
            for name, p in INC.items():
                r = (p - pg) / (e_dec + e_wake)
                row[name] = r
                txt.append(f"{name}: r* = {r:,.0f}/s" + (" (negative: standby alone exceeds the incumbent)" if r < 0 else
                                                          (f", capped by the pass rate {r_max:,.0f}/s" if r > r_max else "")))
            out[f"{c}_{W_clk}"] = row
            log(OUT, f"{c}: window {W_clk} clk ({W_clk*TCLK*1e6:.0f} us; T_s,max {ts[c]*1e6:.1f} us), pass {t_pass*1e6:.1f} us, "
                     f"E_dec {e_dec*1e9:.2f} nJ, E_wake {e_wake*1e9:.2f} nJ, P_off {pg*1e6:.1f} uW; " + "; ".join(txt))
    json.dump(out, open(os.path.join(RES, "sq4_rate.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
