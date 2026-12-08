"""SQ2 chain error budget on sky130: each mismatch source of the validated die model (sq3_sssgd.Die) alone, then all
together; uncalibrated (S0) and after the per-cell key calibration (S1). Metric: median over 200 dies of the MAE
(LSB) over 200 random vectors, and of the max |err| over the 5 standard vectors. Plus the nominal (no mismatch)
floor: 8-bit quantisation + the softmax law residual are not in the behavioural model, so the transistor-level
nominal chain error (tb_chain, 0..8 LSB) is quoted beside it."""
import json
import os

import numpy as np

from common import RES, log
import sq3_sssgd as M

OUT = "sq2_budget.txt"
SOURCES = ("cell gain", "cell slope", "IDAC", "k-scale", "softmax row slope", "softmax offset d", "output offset")


def die_only(P, rng, keep):
    d = M.Die(P, rng)
    if "cell gain" not in keep: d.delta[:] = 0
    if "cell slope" not in keep: d.slope[:] = 1
    if "IDAC" not in keep: d.qeff = np.tile(np.arange(16.0), (4, 1))
    if "k-scale" not in keep: d.gks[:] = 1
    if "softmax row slope" not in keep: d.beta[:] = d.bn
    if "softmax offset d" not in keep: d.d[:] = 0
    if "output offset" not in keep: d.off[:] = 0
    return d


def stats(P, keep, n=200, seed=5):
    rng = np.random.default_rng(seed)
    test = M.vec_set(np.random.default_rng(2000), 200)
    std = [(q, np.array(k, float), M.ideal(q, k)) for q, k in M.VECS]
    r = {"S0": [], "S1": []}
    for _ in range(n):
        d = die_only(P, rng, keep)
        r["S0"].append((M.evaluate(d, test)[0], M.evaluate(d, std)[1]))
        M.calibrate_cells(d)
        r["S1"].append((M.evaluate(d, test)[0], M.evaluate(d, std)[1]))
    return {k: (float(np.median([a for a, _ in v])), float(np.median([b for _, b in v]))) for k, v in r.items()}


def main():
    P = M.load("tt")
    log(OUT, "=== chain error budget (behavioural die model carrying the sky130 block MC, tt 27 C, 200 dies)")
    log(OUT, f"{'source alone':22s}  S0: MAE / max(std)     S1 (per-cell key cal): MAE / max(std)   [LSB, medians]")
    out = {}
    s = stats(P, ())
    out["none"] = s
    log(OUT, f"{'none (quantisation)':22s}  {s['S0'][0]:6.2f} / {s['S0'][1]:5.1f}            {s['S1'][0]:6.2f} / {s['S1'][1]:5.1f}")
    for src in SOURCES:
        s = stats(P, (src,)); out[src] = s
        log(OUT, f"{src:22s}  {s['S0'][0]:6.2f} / {s['S0'][1]:5.1f}            {s['S1'][0]:6.2f} / {s['S1'][1]:5.1f}")
    s = stats(P, SOURCES); out["all"] = s
    log(OUT, f"{'all':22s}  {s['S0'][0]:6.2f} / {s['S0'][1]:5.1f}            {s['S1'][0]:6.2f} / {s['S1'][1]:5.1f}")
    ch = json.load(open(os.path.join(RES, "sq2_chain_tt.json")))
    log(OUT, f"transistor-level full-chain MC (30 dies, S0, 6 vectors): MAE median {np.median([c['mae'] for c in ch]):.2f}, "
             f"max|err| median {np.median([c['max_err'] for c in ch]):.0f} LSB  (behavioural S0, all sources: {out['all']['S0'][0]:.2f} / {out['all']['S0'][1]:.0f})")
    json.dump(out, open(os.path.join(RES, "sq2_budget.json"), "w"), indent=1)


if __name__ == "__main__":
    main()
