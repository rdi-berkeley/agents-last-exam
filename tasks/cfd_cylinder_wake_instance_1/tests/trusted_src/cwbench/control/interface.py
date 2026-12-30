"""Public controller interface (Stage 3).

A submitted controller is a directory with `controller.py` defining

    class Controller:
        def __init__(self, spec: dict): ...
        def act(self, obs: dict) -> float: ...

`spec` (identical for every scenario, public):
    U_ref, D, rho, span               physical constants [SI]
    period_s, period_star             control period T_c (seconds and t*)
    alpha_max, rate_max               actuator bounds: |alpha| <= alpha_max,
                                      |d alpha/d t*| <= rate_max
    velocity_probes  [[x, y], ...]    positions of the velocity sensors [m]
    tap_angles_deg   [..]             angles of the surface pressure taps
    t_start                           time [s] of the first control instant
    controller_dir                    absolute path of the submitted directory (read-only)

`obs` (one per control instant k, causal):
    k        control index (0, 1, ...)
    t        current time [s];  t_star = t U_ref / D
    alpha    actuation alpha applied at time t (exact actuator state)
    u        [[u_x, u_y], ...] velocity sensor readings [m/s]   (noisy, possibly delayed)
    p        [p_1, ...] surface pressure tap readings [Pa]       (noisy, possibly delayed)

The returned command alpha_cmd is reached by a linear ramp over the next control period.
Commands outside the actuator bounds are clipped by the actuator and recorded as violations.
The controller never receives the Reynolds number, the noise level, the delay, forces,
or any evaluator data; it may keep internal state between calls.
"""
from __future__ import annotations


class Controller:  # pragma: no cover - documentation template
    def __init__(self, spec: dict):
        self.spec = spec

    def act(self, obs: dict) -> float:
        return 0.0
