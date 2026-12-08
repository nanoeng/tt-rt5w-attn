"""SQ2/SQ3 on sky130: behavioural die model of the analog chain, carrying the sky130 block Monte Carlo
(sq2_blocks_tt.json, sq3_trim.json), validated against the full-chain transistor MC (sq2_chain_tt.json); then
key calibration, SS-SGD row trim (the RTL rule of rt5w_ctrl.v), the reachability bound and the area equivalent.

Die model (tt, 27 C; ln = natural-log gain error):
  key cell   I_cell = I_Q k^(n_nom/n_c) exp(delta)    delta per cell (bootstrapped from the 200 MC cells),
             n_c per cell (relative sigma from the MC slope fit)
  IDAC       per column: the transfer I(q) of one of the 50 MC instances (bootstrapped), normalised to I_LSB
  k-scale    per row: ln gain ~ N(mean, sigma(ks)) from the MC (ks = 15 here)
  softmax    per die: (beta_j, d_j) of one of the 60 MC dies (bootstrapped, per-row slope + offset refit);
             additive output offset per output ~ N(mean, sigma) LSB (near-zero shares in the MC)
  readout    code = floor(255 a + 0.5), clipped to 0..255 (the SAR's own error is +-1 LSB in tb_readout)
  x_j = 0.3 (ks_j/15) g_ks,j sum_i qeff_i k_ji^(n/n_c) exp(delta_ji) exp(tau_j),  tau_j = row trim (ln gain)

Calibration levels:
  S0  none (nominal key mapping, as sq2_chain.py)
  S1  per-cell key calibration: per column i, q_i = 15 alone, all keys written at k = 1 and k = 1/4; per row the
      absolute score x_j = ln a_j + LSE with a_j from the 8-bit codes and LSE from V_B (VBCAL, sigma 0.03 e-fold);
      two points per cell -> gain and slope; keys then written as k_w = (k / g)^(1/b)
  S2  SS-SGD row trim only (rows 1..3; row 0 pinned)
  S3  S1 then S2
Bound: continuous optimal row trims (rows 1..3) on the calibration set (least squares on codes) = what any per-row
trim can reach (the reachability bound of SQ3); SS-SGD is compared to it."""
import json
import math
import os
import sys

import numpy as np
from scipy.optimize import minimize

from common import RES, log

OUT = "sq3_sssgd.txt"
X_PER_QK = 0.3
SPEC = 7.65                         # C1 of the falsification set (max |code - model| per die)


def load(corner="tt"):
    b = json.load(open(os.path.join(RES, f"sq2_blocks_{corner}.json")))
    tr = json.load(open(os.path.join(RES, "sq3_trim.json")))
    kc = np.array(b["keycell"]["ln_gain"]).ravel()
    P = dict(cell=kc - kc.mean(), cell_mean=kc.mean(), slope_sigma=b["keycell"]["nut_sigma_rel"],
             idac=np.array(b["idac"]["I"]), ks_sigma=b["kscale"]["sigma"][0],
             B=np.array(b["softmax_fit"]["B"]), D=np.array(b["softmax_fit"]["D"]),
             off_mu=b["softmax_fit"]["out_offset_lsb_mean"], off_sd=b["softmax_fit"]["out_offset_lsb_sigma"],
             trim=tr[f"{corner}_27" if corner == "tt" else {"ss": "ss_-40", "ff": "ff_125"}[corner]])
    i_lsb = P["idac"][:, 15].mean() / 15
    P["idac"] = P["idac"] / i_lsb                 # q_eff(q), mean-normalised (common gain -> calibration)
    P["beta_nom"] = float(np.median(P["B"]))
    return P


class Die:
    def __init__(self, P, rng, mm=1.0):
        """mm: mismatch scale (1 = sky130 as drawn; 1/sqrt(m) = m-times the gate area)."""
        self.delta = mm * rng.choice(P["cell"], size=(4, 4))
        self.slope = 1.0 + mm * rng.normal(0, P["slope_sigma"], size=(4, 4))          # n_nom / n_c
        idx = rng.integers(0, len(P["idac"]), 4)
        nominal = np.arange(16)
        self.qeff = nominal[None, :] + mm * (P["idac"][idx] - nominal[None, :])        # [col, q]
        self.gks = np.exp(mm * rng.normal(0, P["ks_sigma"], 4))
        k = rng.integers(0, len(P["B"]))
        bn = P["beta_nom"]
        # the chain's common score scale is set by design (R_c sized so that the full chain meets x = 0.3 q k,
        # tb_chain) and by VBCAL: the core's nominal slope is normalised out, its die-to-die and row spread is kept
        self.beta = np.exp(mm * np.log(P["B"][k] / bn))
        bn = 1.0
        self.d = mm * P["D"][k]
        self.off = P["off_mu"] + mm * rng.normal(0, P["off_sd"], 4)
        self.tau = np.zeros(4)
        self.kw = None                         # per-cell key-write map (S1): kw[j,i] = (g, b)
        self.trim = P["trim"]
        self.rng = rng
        self.bn = bn

    def write(self, k):
        """key actually realised when the firmware intends k (with or without the per-cell calibration)."""
        k = np.asarray(k, float)
        if self.kw is None:
            kw = k
        else:
            g, b = self.kw
            kw = np.where(k > 0, (np.maximum(k, 1e-9) / g) ** (1.0 / b), 0.0)
        return np.where(kw > 0, np.maximum(kw, 1e-12) ** self.slope * np.exp(self.delta), 0.0)

    def x(self, q, k, ks=(15, 15, 15, 15)):
        keff = self.write(k)
        qe = np.array([self.qeff[i, q[i]] for i in range(4)])
        return X_PER_QK * np.array(ks) / 15.0 * self.gks * np.exp(self.tau) * (keff @ qe)

    def codes(self, q, k, ks=(15, 15, 15, 15), lse_noise=0.0):
        x = self.x(q, k, ks)
        z = self.beta * x + self.d
        a = np.exp(z - z.max()); a /= a.sum()
        c = np.clip(np.floor(255 * a + self.off + 0.5), 0, 255)
        lse = (z.max() + math.log(np.exp(z - z.max()).sum())) / self.bn + self.rng.normal(0, lse_noise)
        return c, lse


def ideal(q, k, ks=(15, 15, 15, 15)):
    x = X_PER_QK * np.array(ks) / 15.0 * (np.array(k, float) @ np.array(q, float))
    e = np.exp(x - x.max()); a = e / e.sum()
    return np.minimum(255, np.floor(255 * a + 0.5))


def calibrate_cells(die, lse_sd=0.03):
    """S1: two-point per-cell calibration from codes + V_B (see module docstring)."""
    xhat = np.zeros((2, 4, 4))
    for n, kc in enumerate((1.0, 0.25)):
        for i in range(4):
            q = [0, 0, 0, 0]; q[i] = 15
            c, lse = die.codes(q, np.full((4, 4), kc), lse_noise=lse_sd)
            a = np.maximum(c, 0.5) / 255.0
            xhat[n, :, i] = (np.log(a) + lse)                # z_j / beta_nom ~ x_j
    xn = X_PER_QK * 15
    b = np.log(np.maximum(xhat[0], 1e-3) / np.maximum(xhat[1], 1e-3)) / math.log(4.0)
    g = np.maximum(xhat[0], 1e-3) / xn
    die.kw = (g, np.clip(b, 0.5, 1.5))


NUT_CELL = 0.0528        # in-cell nU_T,p at tt 27 C (tech_tt_27.json)
STEP = None              # (up, down) in volts per pulse; None = the measured width-1 step of sq3_trim.json
EARLY = True             # host protocol (docs/info.md): stop when the median code error on the cal set stops falling


def sssgd(die, cal, epochs=30, rng=None):
    """rt5w_ctrl.v S_UPD: rows 1..3, code < target -> UP, > -> DOWN, equal -> none; one pulse per pass.
    The host stops at the first epoch whose cal-set MAE is not lower than the previous one (EARLY)."""
    tr = die.trim
    u0, d0 = (tr["up_mean"], tr["dn_mean"]) if STEP is None else STEP
    up = u0 / NUT_CELL; dn = d0 / NUT_CELL
    up_r = up + rng.normal(0, tr["up_sigma"] / NUT_CELL, 4); dn_r = dn + rng.normal(0, tr["dn_sigma"] / NUT_CELL, 4)
    hist = [evaluate(die, cal)[0]]
    for ep in range(epochs):
        prev = die.tau.copy()
        for q, k, tgt in cal:
            c, _ = die.codes(q, k)
            for j in (1, 2, 3):
                if c[j] < tgt[j]:
                    die.tau[j] += up_r[j]
                elif c[j] > tgt[j]:
                    die.tau[j] -= dn_r[j]
        hist.append(evaluate(die, cal)[0])
        if EARLY and hist[-1] >= hist[-2]:
            die.tau[:] = prev            # the host keeps the previous state (it stops before this epoch's passes)
            hist[-1] = hist[-2]
            hist += [hist[-1]] * (epochs - ep - 1)
            break
    return hist


def bound(die, cal):
    """continuous optimum of the row trims (rows 1..3) on the calibration set: mean squared code error."""
    def f(t):
        die.tau[1:] = t
        e = 0.0
        for q, k, tgt in cal:
            x = die.x(q, k); z = die.beta * x + die.d
            a = np.exp(z - z.max()); a /= a.sum()
            e += float(((255 * a + die.off - tgt) ** 2).sum())
        return e
    t0 = die.tau[1:].copy()
    r = minimize(f, t0, method="Nelder-Mead", options=dict(xatol=1e-4, fatol=1e-3, maxiter=2000))
    die.tau[1:] = r.x


def evaluate(die, S):
    e = np.array([np.abs(die.codes(q, k)[0] - t) for q, k, t in S])
    return float(e.mean()), float(e.max())


def vec_set(rng, n):
    S = []
    for _ in range(n):
        q = list(rng.integers(0, 16, 4)); k = rng.uniform(0.05, 1.0, (4, 4))
        S.append((q, k, ideal(q, k)))
    return S


VECS = [([7, 7, 7, 7], [[1, 1, 1, 1]] * 4),
        ([15, 15, 15, 15], [[1] * 4, [16 / 18] * 4, [0.05] * 4, [0.05] * 4]),
        ([15, 8, 4, 0], [[1, 0.2, 0.2, 1], [0.2, 1, 0.2, 1], [0.2, 0.2, 1, 1], [0.6, 0.6, 0.6, 1]]),
        ([3, 3, 3, 3], [[1, 1, 1, 1], [0.5] * 4, [0.25] * 4, [0.1] * 4]),
        ([10, 5, 12, 2], [[0.3, 0.9, 0.5, 0.2], [0.8, 0.1, 0.4, 0.6], [0.5, 0.5, 0.5, 0.5], [0.2, 0.7, 0.9, 0.3]])]


def run(n_dies=200, corner="tt", seed=1, mm=1.0, quiet=False):
    P = load(corner)
    rng = np.random.default_rng(seed)
    cal = vec_set(np.random.default_rng(1000), 32)
    test = vec_set(np.random.default_rng(2000), 200)
    std = [(q, np.array(k, float), ideal(q, k)) for q, k in VECS]
    res = {s: dict(mae=[], mx=[], mxstd=[]) for s in ("S0", "S1", "S2", "S3", "B2", "B3")}
    conv = []
    for d in range(n_dies):
        die = Die(P, rng, mm)
        def rec(tag):
            m, x = evaluate(die, test); _, xs = evaluate(die, std)
            res[tag]["mae"].append(m); res[tag]["mx"].append(x); res[tag]["mxstd"].append(xs)
        rec("S0")
        st = die.tau.copy()
        sssgd(die, cal, rng=rng); rec("S2")
        bound(die, cal); rec("B2")
        die.tau[:] = 0
        calibrate_cells(die); rec("S1")
        h = sssgd(die, cal, rng=rng); rec("S3"); conv.append(h)
        bound(die, cal); rec("B3")
    out = {}
    for s, r in res.items():
        mae, mx, ms = map(np.array, (r["mae"], r["mx"], r["mxstd"]))
        out[s] = dict(mae_median=float(np.median(mae)), mae_p90=float(np.percentile(mae, 90)), max_median=float(np.median(mx)),
                      std_max_median=float(np.median(ms)), yield_std=float((ms <= SPEC).mean()), yield_test=float((mx <= SPEC).mean()),
                      mae=mae.tolist(), mxstd=ms.tolist())
    out["conv_median"] = np.median(np.array(conv), 0).tolist()
    return out


def table(o, tag):
    names = dict(S0="S0 none", S1="S1 per-cell key cal", S2="S2 SS-SGD only", S3="S3 cell cal + SS-SGD",
                 B2="bound, row trim only", B3="bound, cell cal + row trim")
    log(OUT, f"--- {tag}")
    for s in ("S0", "S1", "S2", "B2", "S3", "B3"):
        r = o[s]
        log(OUT, f"{names[s]:28s} MAE median {r['mae_median']:6.2f} (p90 {r['mae_p90']:6.2f}) LSB; max|err| (200 random) median {r['max_median']:6.1f}; "
                 f"max|err| on the 5 standard vectors median {r['std_max_median']:6.1f}; yield (std, <= {SPEC}) {r['yield_std']*100:5.1f} %, (random) {r['yield_test']*100:5.1f} %")
    log(OUT, "SS-SGD after S1, median cal-set MAE per epoch: " + " ".join(f"{v:.2f}" for v in o["conv_median"][:12]))


def main():
    global STEP, EARLY
    P = load("tt")
    tr = P["trim"]
    log(OUT, f"=== sky130 die model + calibration + SS-SGD (tt 27 C), 200 dies; spec max|err| <= {SPEC} LSB")
    res = {}
    for tag, step, early in (("width-1 pump as drawn (up 0.803 / down 0.572 mV), host early stop", None, True),
                             ("width-1 pump, no early stop (30 epochs)", None, False),
                             ("width-2 pump (up 1.447 / down 1.205 mV), early stop", (1.447e-3, 1.205e-3), True),
                             ("width-4 pump (up 2.535 / down 2.543 mV), early stop", (2.535e-3, 2.543e-3), True),
                             ("reference: symmetric 0.264 mV (eta 0.5 %), early stop", (0.264e-3, 0.264e-3), True),
                             ("reference: symmetric 0.264 mV, no early stop", (0.264e-3, 0.264e-3), False)):
        STEP, EARLY = step, early
        o = run()
        table(o, tag)
        res[tag] = o
    json.dump(res, open(os.path.join(RES, "sq3_sssgd.json"), "w"))
    STEP, EARLY = None, True
    # area equivalent of the per-cell key calibration (S0 -> S1) and of cal + trim (S0 -> best S3/B3)
    tgt1 = res[list(res)[0]]["S1"]["mae_median"]
    for m in (4, 16, 64, 256, 1024):
        r = run(60, mm=1 / math.sqrt(m), seed=7)
        log(OUT, f"area x{m:<5d} (all mismatch / {math.sqrt(m):5.1f}): S0 MAE median {r['S0']['mae_median']:.2f} LSB, max|err| std median {r['S0']['std_max_median']:.1f} "
                 f"(S1 at x1: {tgt1:.2f})")
        if r["S0"]["mae_median"] <= tgt1:
            log(OUT, f"A_eq/A (uncalibrated chain matching the per-cell-calibrated one): between {m // 4} and {m}")
            break


if __name__ == "__main__":
    main()
