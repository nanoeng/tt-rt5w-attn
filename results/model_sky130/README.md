# RT5W scientific-question re-modelling on sky130 (2026-12-08 UTC)

All numbers come from ngspice on the taped-out sky130 schematics (`netlist/`). Models are open_pdks sky130A, with the PDK mismatch model (`MC_MM_SWITCH=1`) wherever mismatch matters. No gf180-era number is reused: this replaces the gf180 models behind SQ1–SQ4 and M.

Run each script with `./px pd sh -c 'cd model_sky130 && python <script>'`. Raw data is in the `*.json` files and the logs in the `*.txt` files in this folder.

| Script | Question | Output |
|---|---|---|
| `sq1_energy.py` | SQ1: energy per decision vs bias scale s (1/8..16), 3 corners | `sq1_energy.*` |
| `sq2_blocks.py` + `sq2_softmax_fit.py` | SQ2: block Monte Carlo (key cell, IDAC, k-scale, softmax) | `sq2_blocks.*` |
| `sq2_chain.py` | SQ2: full-chain transistor MC, 30 dies, uncalibrated | `sq2_chain.*` |
| `sq2_budget.py` | SQ2: chain error budget, source by source | `sq2_budget.*` |
| `sq3_trim.py` | SQ3: trim-cell pump step, asymmetry, pulse width, droop | `sq3_trim.*` |
| `sq3_sssgd.py` | SQ3: die model, per-cell calibration, SS-SGD, reachability bound, A_eq | `sq3_sssgd.*` |
| `temp_ptat.py` | Temperature: keys held vs re-written | `temp_ptat*.json`, `temp_ptat.txt` |
| `sq4_rate.py` | SQ4: decision-rate rule with the measured macro power | `sq4_rate.*` |
| `m_r7_vbbuf.py` | M: R7 limit for sky130 (V_B buffer range) | `m_requirements.txt` |
| `predictions_sky130_draft.json` | Draft pre-registration (to freeze at G0) | |

## Findings

### 1. Correction to the camp-3 energy (3 Dec 2026)

`tb_softmax.KAPPA = 0.04` gives each PMOS diode 4× the chip's keep-alive (`bias.py`: kbias = I_u/25). With the chip value:

| Corner | Settling T_s | Energy per 4-element decision |
|---|---|---|
| tt 27 °C | 26.6 / 31.4 µs | 326 / 335 pJ |
| ss −40 °C | 26.0 / 30.8 µs | 247 / 254 pJ |
| ff 125 °C | 26.9 / 31.7 µs | 439 / 451 pJ |

The earlier figures were 10.8–12.6 µs and 112–200 pJ. The macro power figures of 3 Dec are unaffected, because they used the real bias. The settling time is within the default 50 µs window (1.6× margin).

### 2. SQ1: the law holds, with a different slow node

The slow node is the losing branch's PMOS diode at the keep-alive current I_K, not V_B.

- Energy per decision: E = κ·V_DD·C_dp·nU_T,p·ln 2⁹, with κ ≈ (I_tot/I_K)·0.68 = 505–527.
- Effective C_dp is 0.50–0.57 pF.
- Energy is flat within −11/+7 % while the bias changes 128× (s = 1/8..16). The exponentiators stay in weak inversion (gm/ID 19–27 S/A).
- **Silicon test.** I_ref cannot be adjusted on the die: ua[0] is only an I_u monitor. The available levers are temperature (I_u is PTAT, 96→160 nA over −40..125 °C) and the settle window.

### 3. SQ2: the uncalibrated chain is mismatch-limited

**Full-chain MC (30 dies, keys at the nominal mapping):**
- MAE median 24.7 LSB.
- max|err| median 93 LSB.
- 0/30 dies within 7.65 LSB.

**Block sigmas:**

| Block | Sigma |
|---|---|
| Key cell, ln-gain per cell (DDA offset, 10 mV sized) | 22.8 % |
| Key cell, key-law slope | 10.8 % |
| IDAC gain | 2.8 % |
| k-scale | 3.4 % (ks 15) to 6.2 % (ks 1) |
| Softmax per-row slope | 0.51 % |
| Softmax per-row log offset | 3.0 % |
| Output offset | 0.15 ± 0.31 LSB |

The behavioural die model built from these sigmas gives MAE 24.2 LSB, against 24.7 LSB from the transistor MC, so it is validated.

**Budget (S0, sources taken one at a time):**
- cell gain 22.3 LSB;
- k-scale 6.1;
- cell slope 4.5;
- everything else ≤ 1.1.

**With per-cell two-point key calibration (codes + V_B):**
- MAE 1.75 LSB;
- max error 6 LSB on the standard vectors;
- 70 % of dies within 7.65 LSB;
- the residual is dominated by the softmax offset d_j.

An uncalibrated chain would need 64–256× the gate area to match this.

### 4. SQ3: what the on-die sign-sign SGD (SS-SGD) row trim can and cannot do

**Pump step at tt:**
- UP 0.80 mV, DOWN 0.57 mV (asymmetry +40 %);
- η = 1.5 % / 1.1 % per pulse.

**Pump step at the corners:**
- ss −40 °C: UP 1.35 mV, DOWN 0.30 mV.
- ff 125 °C: an UP pulse *lowers* w by 0.31 mV, so learning runs backwards. A 4-clock pulse restores the sign.

**Droop:**

| Temperature | Droop |
|---|---|
| 27 °C | −9 µV/ms |
| 85 °C | −0.84 mV/ms |
| 125 °C | −35 mV/ms |

**Learning results:**

| Case | MAE before → after (LSB) | Reachability bound (LSB) | Notes |
|---|---|---|---|
| Without cell calibration | 24.6 → 16.8 | 15.0 | 88.5 % of dies improve |
| After cell calibration | 1.73 → 1.50 | 0.97 | paired median gain 0, mean 0.18; 33 % of dies improve |

- Without the host's early stop, the pump asymmetry makes SS-SGD drift and degrade the result (1.68 → 2.14 LSB).
- A symmetric η = 0.5 % pump would give 1.33 LSB.

**Consequence for the statistics:** the "gain > 0 after calibration" test has 20 % power at 10 dies and 91 % at 20 dies. The "≥ 0.4 LSB" test has about 0 % power.

### 5. Temperature

The PTAT/R biasing cancels the score scale. The stored keys, however, flatten as ln k ∝ 1/T.

| Keys | Error at −40 / 27 / 85 / 125 °C |
|---|---|
| Held from 27 °C | 16 / 7 / 17 / 22 LSB |
| Re-written with nU_T,p(T), using ua[0] as the thermometer | 6–8 LSB at every T |

### 6. SQ4: standby rules out the low-power comparison

- Gated macro: 11.0–13.1 µW, dominated by the 2.2 µA reference divider.
- Against a 1.78 µW incumbent, r* < 0.
- Against a 500 µW camera, the limit is the pass rate (7.4–8.0 k/s), not energy.

### 7. M: the sky130 requirement set

The sky130 V_B buffer is linear from 0.60 to 2.50 V, so R7 holds.

| Status | Requirements |
|---|---|
| Hold | R2, R4, R5, R6, R7, C2 |
| Falsified | R1, R1t, R2t, R3, C1 |

R6 cannot be observed on this die.
