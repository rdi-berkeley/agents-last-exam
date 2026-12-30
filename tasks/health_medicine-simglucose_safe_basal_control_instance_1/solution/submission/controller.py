from __future__ import annotations

"""Meal-unannounced basal-only glucose controller for SimGlucose.

Architecture overview:
1. Canonical physiological insulin-response kernels:
   - Normalized 3-minute step response g(t) = (t/tp)^a * exp(a*(1 - t/tp))
     calibrated on public training virtual patients (tp = 235 min, a = 2.20).
   - Boxcar-averaged downward velocity kernel dg_dt_24[k] for 24-minute dBG/dt
     prediction and remaining future-lowering kernel fut_rem[k] = max_{m>=k} g[m] - g[k]
     for exact non-stacking insulin-on-board (IOB) accounting.

2. Online Bayesian latent patient estimator:
   - Maintains a log-posterior over a 2D physiological hypothesis grid of
     (fasting basal rate in U/hr, insulin sensitivity factor ISF in mg/dL per U)
     with a log-normal physiological prior around basal_hr * ISF ~ 26 mg/dL/hr.
   - Asymmetric residual likelihood accounts for passive glucose effectiveness
     (-0.0052 * (G - 142) mg/dL/min), masks acute daytime meal rises so
     unannounced meals do not corrupt ISF estimates downward, and incorporates
     structural carb-reactivity and sustained-hyperglycemia cues.

3. Safety-gated Settle-BG Model Predictive Control (MPC):
   - Accounts for passive glucose effectiveness and renal excretion above ~148 mg/dL
     via a settle-glucose baseline to eliminate post-meal insulin stacking.
   - Detects unannounced meals via a non-decelerating two-step consecutive rise
     detector combined with a 60/90-minute descent noise-hump filter that rejects
     autocorrelated Dexcom sensor oscillations.
   - Uses nadir-floor constraints, pre-meal subcutaneous depot priming for
     high-reactivity pediatric dynamics, and overnight safety guards.
"""

from collections import deque
import math
from typing import Any

import numpy as np


def _build_physiological_kernels(
    n_steps: int = 160, tp_min: float = 235.0, a: float = 2.20
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    t = np.arange(n_steps, dtype=float) * 3.0
    g = np.where(t > 0.0, ((t / tp_min) ** a) * np.exp(a * (1.0 - t / tp_min)), 0.0)
    dg_dt = np.zeros(n_steps, dtype=float)
    dg_dt[1:] = (g[1:] - g[:-1]) / 3.0
    dg_dt_24 = np.zeros(n_steps, dtype=float)
    for k in range(1, n_steps):
        k0 = max(1, k - 7)
        dg_dt_24[k] = float(np.mean(dg_dt[k0 : k + 1]))
    fut_rem = np.array(
        [max(0.0, float(np.max(g[k:])) - float(g[k])) for k in range(n_steps)],
        dtype=float,
    )
    return g, dg_dt_24, fut_rem


_G_CURVE, _DG_DT_24, _FUT_REM = _build_physiological_kernels(160, 235.0, 2.20)

_BASAL_HR_GRID = np.array(
    [0.30, 0.36, 0.44, 0.54, 0.68, 0.86, 1.10, 1.40, 1.75], dtype=float
)
_ISF_GRID = np.array(
    [10.0, 14.0, 20.0, 28.0, 40.0, 56.0, 76.0, 110.0, 175.0], dtype=float
)


def _build_prior_models() -> tuple[np.ndarray, np.ndarray]:
    models = []
    priors = []
    for b_hr in _BASAL_HR_GRID:
        for isf in _ISF_GRID:
            prod = b_hr * isf
            if prod < 8.5 or prod > 110.0:
                continue
            log_dist = (math.log(prod / 26.0)) ** 2
            prior_w = math.exp(-0.5 * log_dist / (0.78 ** 2))
            models.append((b_hr / 60.0, isf))
            priors.append(prior_w)
    arr_m = np.array(models, dtype=float)
    arr_p = np.array(priors, dtype=float)
    arr_p /= arr_p.sum()
    return arr_m, np.log(arr_p)


_MODELS, _LOG_PRIORS = _build_prior_models()


class SubmissionController:
    """Adaptive Bayesian Settle-BG MPC controller for meal-unannounced basal control."""

    def __init__(self, params: dict[str, Any] | None = None) -> None:
        p = params or {}
        self.basal_q_init = float(p.get("basal_q_init", 0.36))
        self.basal_q_late = float(p.get("basal_q_late", 0.52))
        self.isf_q_init = float(p.get("isf_q_init", 0.74))
        self.isf_q_late = float(p.get("isf_q_late", 0.55))
        self.ll_gain = float(p.get("ll_gain", 0.16))
        self.ll_forget = float(p.get("ll_forget", 0.9965))

        self.target = float(p.get("target", 115.0))
        self.suspend_cgm = float(p.get("suspend_cgm", 106.0))
        self.suspend_pred = float(p.get("suspend_pred", 101.0))
        self.nadir_floor_base = float(p.get("nadir_floor_base", 102.0))
        self.nadir_floor_rocket = float(p.get("nadir_floor_rocket", 70.0))

        self.reset()

    def reset(self) -> None:
        self.step_idx = 0
        self.ema: float | None = None
        self.cgm_hist: list[float] = []
        self.ema_hist: list[float] = []
        self.u_hist: deque[float] = deque(maxlen=160)
        self.log_lik = np.zeros(len(_MODELS), dtype=float)
        self.last_surge_step = -999
        self.max_roc_today = 0.0
        self.meal_mask_steps = 0
        self.hypo_isf_floor = 0.0
        self.hyper_steps = 0
        self.ta200 = 0
        self.ta180 = 0
        self.min_ema_seen = 999.0

    @staticmethod
    def _weighted_quantile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
        idx = np.argsort(values)
        sv = values[idx]
        sw = weights[idx]
        cdf = np.cumsum(sw)
        cdf /= cdf[-1]
        return float(np.interp(q, cdf, sv))

    def _estimate_patient(
        self, c: float, ema: float, roc24: float, consec_up: bool, mins: int
    ) -> tuple[float, float]:
        is_day = 305 <= mins <= 1380
        if is_day and ((consec_up and roc24 > 0.65) or roc24 > 1.2):
            self.meal_mask_steps = 30
        elif self.meal_mask_steps > 0:
            self.meal_mask_steps -= 1

        if ema > 180.0 and roc24 > -0.25 and self.meal_mask_steps == 0:
            self.hyper_steps += 1
        elif ema < 155.0 or roc24 < -0.60:
            self.hyper_steps = max(0, self.hyper_steps - 1)

        if ema > 200.0:
            self.ta200 += 1
        if ema > 180.0:
            self.ta180 += 1

        if self.step_idx > 12:
            self.min_ema_seen = min(self.min_ema_seen, ema)

        if c < 65.0 and self.step_idx > 12:
            self.hypo_isf_floor = max(self.hypo_isf_floor, 52.0)
        if c < 46.0 and self.step_idx > 12:
            self.hypo_isf_floor = max(self.hypo_isf_floor, 70.0)

        if len(self.u_hist) >= 10 and 72.0 < ema < 575.0 and c > 62.0:
            u_arr = np.array(self.u_hist, dtype=float)[::-1]
            k_max = min(len(u_arr), len(_DG_DT_24) - 1)
            dg_slice = _DG_DT_24[1 : k_max + 1]
            sum_u_dg = float(np.dot(u_arr[:k_max], dg_slice)) * 3.0
            sum_dg = float(np.sum(dg_slice)) * 3.0

            b_vec = _MODELS[:, 0]
            isf_vec = _MODELS[:, 1]
            passive_roc = -0.0052 * (ema - 142.0)
            pred_roc = passive_roc - isf_vec * (sum_u_dg - b_vec * sum_dg)

            res = roc24 - pred_roc

            neg_z = np.minimum(0.0, res) / 0.42
            neg_loss = np.where(
                np.abs(neg_z) < 2.5, 0.5 * neg_z ** 2, 2.5 * np.abs(neg_z) - 3.125
            )

            if self.meal_mask_steps == 0:
                sigma_pos = 0.65 if is_day else 0.45
                pos_z = np.maximum(0.0, res) / sigma_pos
                if is_day:
                    pos_loss = np.where(
                        pos_z < 1.7, 0.5 * pos_z ** 2, 1.7 * pos_z - 1.445
                    )
                else:
                    pos_loss = np.where(
                        pos_z < 2.3, 0.5 * pos_z ** 2, 2.3 * pos_z - 2.645
                    )
            else:
                pos_loss = 0.0

            self.log_lik = self.ll_forget * self.log_lik - self.ll_gain * (
                neg_loss + pos_loss
            )

        carb_log_pen = np.zeros(len(_MODELS), dtype=float)
        b_hr_vec = _MODELS[:, 0] * 60.0
        isf_vec = _MODELS[:, 1]

        is_proven_resistant = (
            self.ta200 > 80
            and self.step_idx > 110
            and self.min_ema_seen > 106.0
            and self.hypo_isf_floor == 0.0
            and self.max_roc_today < 6.8
        )
        if self.max_roc_today > 4.6 and not is_proven_resistant:
            carb_log_pen -= 4.5 * np.maximum(0.0, b_hr_vec - 0.54)
            carb_log_pen -= 25.0 * np.maximum(0.0, 55.5 - isf_vec)
            if (ema > 340.0 and roc24 > -0.6) or (
                self.max_roc_today > 7.5 and self.min_ema_seen > 45.0
            ):
                carb_log_pen -= 4.0 * np.maximum(0.0, isf_vec - 66.0) / 15.0
        elif is_proven_resistant:
            scale = min(3.2, (self.ta200 - 80) / 50.0)
            carb_log_pen -= scale * 2.5 * np.maximum(0.0, isf_vec - 28.0) / 18.0
            carb_log_pen -= 12.0 * np.maximum(0.0, 18.0 - isf_vec)
            if self.max_roc_today < 3.5:
                carb_log_pen -= scale * 2.2 * np.maximum(0.0, 0.90 - b_hr_vec)
            else:
                carb_log_pen -= scale * 1.8 * np.maximum(0.0, 0.68 - b_hr_vec)
        elif self.max_roc_today > 3.2:
            carb_log_pen -= 2.2 * np.maximum(0.0, b_hr_vec - 0.95)
            carb_log_pen -= 6.0 * np.maximum(0.0, 16.0 - isf_vec)
        elif (
            self.hyper_steps > 28
            and self.min_ema_seen > 104.0
            and self.hypo_isf_floor == 0.0
        ):
            scale = min(3.0, (self.hyper_steps - 28) / 35.0)
            carb_log_pen -= scale * 2.0 * np.maximum(0.0, isf_vec - 32.0) / 22.0
            carb_log_pen -= scale * 2.2 * np.maximum(0.0, 0.92 - b_hr_vec)

        log_post = _LOG_PRIORS + self.log_lik + carb_log_pen
        log_post -= np.max(log_post)
        w = np.exp(log_post)
        w /= np.sum(w)

        prog = min(1.0, self.step_idx / 40.0)
        resist_boost = (
            min(1.0, (self.ta200 - 80) / 55.0)
            if is_proven_resistant
            else (
                min(0.85, (self.hyper_steps - 28) / 45.0)
                if (
                    self.hyper_steps > 28
                    and self.min_ema_seen > 104.0
                    and self.hypo_isf_floor == 0.0
                    and self.max_roc_today <= 3.2
                )
                else 0.0
            )
        )
        bq = self.basal_q_init + prog * (
            (self.basal_q_late + 0.14 * resist_boost) - self.basal_q_init
        )
        iq = self.isf_q_init + prog * (
            (self.isf_q_late - 0.14 * resist_boost) - self.isf_q_init
        )

        tb_est = self._weighted_quantile(_MODELS[:, 0], w, bq)
        isf_est = max(
            self.hypo_isf_floor, self._weighted_quantile(_MODELS[:, 1], w, iq)
        )
        return tb_est, isf_est

    def act(self, obs: Any) -> float:
        c = float(obs.cgm_mgdl)
        if not math.isfinite(c):
            c = self.ema if self.ema is not None else 140.0
        mins = int(obs.minutes_since_midnight) % 1440
        act_min = float(obs.action_min_u_per_min)
        act_max = float(obs.action_max_u_per_min)

        self.cgm_hist.append(c)
        is_main_meal_time = 306 <= mins <= 1230

        consec_up = (
            is_main_meal_time
            and len(self.cgm_hist) >= 3
            and (self.cgm_hist[-1] - self.cgm_hist[-2] > 4.5)
            and (self.cgm_hist[-2] - self.cgm_hist[-3] > 4.5)
            and (self.cgm_hist[-1] - self.cgm_hist[-3] > 14.0)
            and (
                (self.cgm_hist[-1] - self.cgm_hist[-2])
                >= 0.78 * (self.cgm_hist[-2] - self.cgm_hist[-3]) - 1.5
            )
        )
        if self.ema is None:
            self.ema = c
        else:
            clip = 90.0 if consec_up else 22.0
            delta = max(-28.0, min(clip, c - self.ema))
            alpha = 0.60 if consec_up else 0.35
            self.ema = alpha * (self.ema + delta) + (1.0 - alpha) * self.ema

        ema = self.ema
        self.ema_hist.append(ema)

        roc9 = (
            (self.ema_hist[-1] - self.ema_hist[-4]) / 9.0
            if len(self.ema_hist) >= 4
            else 0.0
        )
        roc15 = (
            (self.ema_hist[-1] - self.ema_hist[-6]) / 15.0
            if len(self.ema_hist) >= 6
            else roc9
        )
        roc24 = (
            (self.ema_hist[-1] - self.ema_hist[-9]) / 24.0
            if len(self.ema_hist) >= 9
            else roc15
        )
        roc60 = (
            (self.ema_hist[-1] - self.ema_hist[-21]) / 60.0
            if len(self.ema_hist) >= 21
            else roc24
        )
        roc90 = (
            (self.ema_hist[-1] - self.ema_hist[-31]) / 90.0
            if len(self.ema_hist) >= 31
            else roc60
        )
        raw_roc6 = (
            (c - self.cgm_hist[-3]) / 6.0 if len(self.cgm_hist) >= 3 else 0.0
        )
        eff_c = min(c, ema) if c < 130.0 else ema

        raw_jump9 = (c - self.cgm_hist[-4]) if len(self.cgm_hist) >= 4 else 0.0
        is_noise_hump_on_descent = (
            (roc60 < -0.15 or roc90 < -0.20) and raw_jump9 < 42.0 and c < 255.0
        )
        if is_noise_hump_on_descent:
            consec_up = False

        if (
            roc9 > 2.0
            and ema > 150.0
            and consec_up
            and (self.step_idx - self.last_surge_step > 45)
        ):
            self.last_surge_step = self.step_idx
        if consec_up and ema > 115.0:
            self.max_roc_today = max(self.max_roc_today, roc9)

        tb, isf = self._estimate_patient(c, ema, roc24, consec_up, mins)

        if self.u_hist:
            ua = np.array(self.u_hist, dtype=float)[::-1]
            k = min(len(ua), len(_FUT_REM) - 1)
            ex = (ua[:k] - tb) * 3.0
            fut_drop = float(np.dot(ex, _FUT_REM[1 : k + 1])) * isf
        else:
            fut_drop = 0.0

        settle_bg = 148.0 + 0.30 * (ema - 148.0) if ema > 148.0 else ema
        is_proven_res = (
            self.ta200 > 80
            and self.step_idx > 110
            and self.min_ema_seen > 106.0
            and self.hypo_isf_floor == 0.0
            and self.max_roc_today < 6.8
        ) or (
            self.hyper_steps > 28
            and self.min_ema_seen > 104.0
            and self.hypo_isf_floor == 0.0
            and self.max_roc_today <= 3.2
        )
        if ema > 170.0 and is_proven_res and roc24 > -0.40:
            persist_w = min(
                0.42, max((self.ta200 - 80) / 90.0, (self.hyper_steps - 28) / 60.0)
            )
            settle_bg = settle_bg + persist_w * (ema - settle_bg)

        if is_main_meal_time and not is_noise_hump_on_descent and roc9 > 2.0 and ema < 355.0:
            taper = max(0.0, min(1.0, (355.0 - ema) / 95.0))
            rocket_bonus = taper * min(176.0, max(0.0, (roc9 - 2.0) * 26.0))
        else:
            rocket_bonus = 0.0

        eff_fut_drop = max(-35.0, fut_drop)

        pred_short = eff_c + 50.0 * min(0.0, roc15, 0.7 * raw_roc6)
        safe_nadir = (
            settle_bg
            + rocket_bonus
            + min(25.0, max(-85.0, 15.0 * roc15))
            - (eff_fut_drop * 1.15 if eff_fut_drop > 0 else eff_fut_drop * 0.6)
        )
        pred_ctrl = (
            settle_bg
            + rocket_bonus
            + (min(45.0, 18.0 * roc9) if roc9 >= 0 else 25.0 * roc15)
            - (eff_fut_drop if eff_fut_drop > 0 else eff_fut_drop * 0.6)
        )

        is_rocket_onset = (
            (not is_noise_hump_on_descent)
            and c >= 65.0
            and consec_up
            and (roc9 > 0.7 or raw_roc6 > 1.4)
        )
        in_main_meal_win = (
            (600 <= mins <= 840) or (960 <= mins <= 1230) or (306 <= mins <= 540)
        )

        is_dinner_prime = (
            (930 <= mins <= 1140)
            and (self.step_idx - self.last_surge_step > 60)
            and roc15 >= -0.50
            and roc24 >= -0.60
            and raw_roc6 >= -0.65
        )
        is_lunch_prime = (
            (585 <= mins <= 795)
            and self.max_roc_today > 4.6
            and (self.step_idx - self.last_surge_step > 28)
            and (
                ema > 195.0
                or (self.max_roc_today > 5.0 and ema >= 96.0 and roc15 >= -0.25)
            )
            and roc15 >= -0.85
        )

        if (
            (is_dinner_prime or is_lunch_prime)
            and ema >= 54.0
            and c >= 50.0
            and not is_rocket_onset
            and c < 340.0
            and (ema + 30.0 * min(0.0, roc15) >= 50.0)
        ):
            if is_lunch_prime:
                if ema > 195.0:
                    allow_drop = min(135.0, max(55.0, 0.72 * (ema - 95.0)))
                else:
                    allow_drop = min(38.0, max(18.0, ema - 62.0))
            elif self.max_roc_today > 4.5:
                allow_drop = min(72.0, max(38.0, ema - 10.0))
            else:
                allow_drop = (
                    max(0.0, min(14.0, ema - 110.0))
                    if self.min_ema_seen > 105.0
                    else 0.0
                )
            if fut_drop < allow_drop:
                room_u = (allow_drop - fut_drop) / isf
                u = tb + min(tb * 9.5, room_u * 0.88 / 3.0)
            else:
                u = tb * 1.15 if c >= 95.0 else 0.0
        elif (
            (c < self.suspend_cgm and not is_rocket_onset)
            or pred_short < self.suspend_pred
            or (
                safe_nadir < self.suspend_pred
                and not (is_rocket_onset and safe_nadir >= self.nadir_floor_rocket)
            )
            or (ema < 245.0 and roc15 < -1.2)
        ):
            if (
                in_main_meal_win
                and fut_drop < -3.0
                and c >= 74.0
                and roc15 >= -0.05
                and raw_roc6 >= -0.15
                and c < self.suspend_cgm
            ):
                u = min(tb * 1.5, tb + (-fut_drop / isf) * 0.25 / 3.0)
            else:
                u = 0.0
        elif eff_c < 132.0 and not is_rocket_onset and roc9 <= 0.65:
            if (
                in_main_meal_win
                and eff_c >= self.suspend_cgm
                and roc15 >= -0.15
                and fut_drop <= 5.0
            ):
                u = tb * 1.25
            else:
                u = tb * max(0.0, (eff_c - self.suspend_cgm) / 27.0)
        else:
            is_deep_night = (mins >= 1380) or (mins < 306)
            nadir_floor = (
                self.nadir_floor_rocket
                if is_rocket_onset
                else (112.0 if is_deep_night else self.nadir_floor_base)
            )
            if pred_ctrl > self.target and safe_nadir > nadir_floor:
                isf_bolus = (
                    max(isf, 75.0)
                    if (is_deep_night and self.hyper_steps < 55)
                    else isf
                )
                max_safe_u = (safe_nadir - nadir_floor) / (isf_bolus * 1.15)
                need_u = min(
                    (pred_ctrl - self.target) / (isf_bolus * 1.05), max_safe_u
                )
                if (
                    is_main_meal_time
                    and consec_up
                    and roc9 > 9.5
                    and c > 340.0
                    and fut_drop < 210.0
                ):
                    need_u = max(need_u, (210.0 - fut_drop) / isf_bolus)
                if is_rocket_onset or (
                    is_main_meal_time
                    and not is_noise_hump_on_descent
                    and roc9 > 1.6
                    and ema > 95.0
                ):
                    frac = 0.95
                elif (
                    is_main_meal_time
                    and not is_noise_hump_on_descent
                    and roc9 > 0.65
                    and ema > 110.0
                ):
                    frac = 0.65
                elif (
                    not is_noise_hump_on_descent
                    and roc15 > 0.3
                    and ema > 145.0
                    and ema < 350.0
                ):
                    frac = 0.32 if is_main_meal_time else 0.10
                elif (
                    not is_noise_hump_on_descent
                    and roc15 > -0.1
                    and ema > 165.0
                    and ema < 310.0
                ):
                    frac = 0.12 if is_main_meal_time else 0.05
                elif (
                    not is_noise_hump_on_descent
                    and is_proven_res
                    and roc24 > -0.40
                    and ema > 170.0
                ):
                    frac = 0.24 if is_main_meal_time else 0.10
                else:
                    frac = 0.0
                u = tb + min(need_u * frac, tb * 60.0 * 9.5) / 3.0
            else:
                u = max(0.0, tb - max(0.0, self.target - pred_ctrl) / (isf * 40.0))

        if not math.isfinite(u):
            u = 0.0
        u = float(max(act_min, min(act_max, u)))
        self.u_hist.append(u)
        self.step_idx += 1
        return u


def build_controller() -> SubmissionController:
    return SubmissionController()
