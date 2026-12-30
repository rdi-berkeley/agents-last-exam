from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Observation:
    """Public controller observation at one control step."""
    cgm_mgdl: float
    minutes_since_midnight: int
    sample_time_minutes: int = 3
    action_min_u_per_min: float = 0.0
    action_max_u_per_min: float = 30.0


class Controller(Protocol):
    """Controller protocol for benchmark submissions."""
    def reset(self) -> None:
        ...
    def act(self, obs: Observation) -> float:
        """Return a basal insulin command in U/min."""
        ...
