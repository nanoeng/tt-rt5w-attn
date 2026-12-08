"""Refit of the softmax-core MC (sq2_blocks_<corner>.json): per-row slope beta_j (R_c mismatch: multiplicative on
x_j) and per-row additive log-share offset d_j (V_T of Me, output-mirror ratio), from
    ln a_j - ln a_0 = beta_j x_j - beta_0 x_0 + d_j - d_0      (pairs with both shares >= 0.5 LSB)."""
import json
import math
import os
import sys

import numpy as np

from common import RES, log


def golden(x):
    e = np.exp(x - x.max())
    return e / e.sum()


def fit(corner="tt"):
    d = json.load(open(os.path.join(RES, f"sq2_blocks_{corner}.json")))
    s = d["softmax"]
    A = np.array(s["A"]); X = np.array(s["vecs"], float)
    n = A.shape[1]
    B = np.zeros((n, 4)); D = np.zeros((n, 4)); res = np.zeros(n); res_b = np.zeros(n); res_d = np.zeros(n)
    for k in range(n):
        rows, rhs = [], []
        for v in range(len(X)):
            for j in (1, 2, 3):
                if min(A[v, k, j], A[v, k, 0]) < 0.02:      # >= 5 LSB: below, additive output offsets dominate
                    continue
                r = np.zeros(7); r[j] = X[v, j]; r[0] = -X[v, 0]; r[3 + j] = 1.0
                rows.append(r); rhs.append(math.log(A[v, k, j] / A[v, k, 0]))
        sol = np.linalg.lstsq(np.array(rows), np.array(rhs), rcond=None)[0]
        B[k] = sol[:4]; D[k, 1:] = sol[4:]
        model = np.array([golden(B[k] * X[v] + D[k]) for v in range(len(X))])
        res[k] = 255 * np.abs(A[:, k, :] - model).max()
    # additive output offset (LSB) on shares predicted below 0.5 LSB (keep-alive give-back mismatch)
    off = []
    for k in range(n):
        for v in range(len(X)):
            m = golden(B[k] * X[v] + D[k])
            off += list(255 * (A[v, k, m < 2e-3] - m[m < 2e-3]))
    bm = np.median(B)
    lnB = np.log(B / bm)
    Dc = D - D.mean(1, keepdims=True)
    out = dict(beta_median=float(bm), sigma_lnbeta_row=float((lnB - lnB.mean(1, keepdims=True)).std(ddof=1) * math.sqrt(4 / 3)),
               sigma_lnbeta_common=float(lnB.mean(1).std(ddof=1)), sigma_d=float(Dc.std(ddof=1) * math.sqrt(4 / 3)),
               fit_resid_median=float(np.median(res)), fit_resid_max=float(res.max()),
               out_offset_lsb_sigma=float(np.std(off, ddof=1)), out_offset_lsb_mean=float(np.mean(off)))
    # contribution of each term to the max share error per die (others removed)
    def err(Bk, Dk, k):
        return 255 * np.abs(A[:, k, :] - np.array([golden(Bk * X[v] + Dk) for v in range(len(X))])).max()
    e_all = np.array([err(np.full(4, bm), np.zeros(4), k) for k in range(n)])
    e_noB = np.array([err(B[k], np.zeros(4), k) for k in range(n)])          # slopes known, d left
    e_noD = np.array([err(np.full(4, bm) * np.exp(lnB[k].mean()), D[k], k) for k in range(n)])   # d known, row slopes left
    out.update(err_raw=[float(np.median(e_all)), float(np.percentile(e_all, 90)), float(e_all.max())],
               err_if_beta_trimmed=[float(np.median(e_noB)), float(np.percentile(e_noB, 90)), float(e_noB.max())],
               err_if_d_removed=[float(np.median(e_noD)), float(np.percentile(e_noD, 90)), float(e_noD.max())],
               B=B.tolist(), D=D.tolist())
    log("sq2_blocks.txt", f"softmax refit {corner} (per-row slope + offset): beta median {bm:.4f}; sigma ln beta per row {out['sigma_lnbeta_row']*100:.2f} %, "
        f"common {out['sigma_lnbeta_common']*100:.2f} %; sigma d_j {out['sigma_d']*100:.2f} %; fit residual median {out['fit_resid_median']:.2f} LSB (max {out['fit_resid_max']:.2f}); "
        f"additive output offset on near-zero shares {out['out_offset_lsb_mean']:+.2f} +- {out['out_offset_lsb_sigma']:.2f} LSB; "
        f"max share error per die [median/p90/max]: raw {out['err_raw'][0]:.1f}/{out['err_raw'][1]:.1f}/{out['err_raw'][2]:.1f}, "
        f"with per-row slope trimmed (only d_j left) {out['err_if_beta_trimmed'][0]:.1f}/{out['err_if_beta_trimmed'][1]:.1f}/{out['err_if_beta_trimmed'][2]:.1f}, "
        f"with d_j removed (only row slopes left) {out['err_if_d_removed'][0]:.1f}/{out['err_if_d_removed'][1]:.1f}/{out['err_if_d_removed'][2]:.1f} LSB")
    d["softmax_fit"] = out
    json.dump(d, open(os.path.join(RES, f"sq2_blocks_{corner}.json"), "w"))
    return out


if __name__ == "__main__":
    fit(sys.argv[1] if len(sys.argv) > 1 else "tt")
