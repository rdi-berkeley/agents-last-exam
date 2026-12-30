import math


class DockProgress:
    def __init__(self):
        self.anchor = None

    def reset(self):
        self.anchor = None

    def stalled(self, now, position_x, position_y, yaw):
        if not all(math.isfinite(value) for value in (now, position_x, position_y, yaw)):
            raise ValueError('Dock progress requires finite time and pose.')
        if self.anchor is not None:
            stamp, anchor_x, anchor_y, anchor_yaw = self.anchor
            if now < stamp:
                raise ValueError('Dock progress clock moved backwards.')
            angle = math.atan2(math.sin(yaw - anchor_yaw), math.cos(yaw - anchor_yaw))
            if math.hypot(position_x - anchor_x, position_y - anchor_y) < 0.02 and abs(angle) < 0.10:
                return now - stamp >= 16.0
        self.anchor = (now, position_x, position_y, yaw)
        return False


def commanded_turn_speed(remaining, maximum):
    """Bound an observation turn using stopping distance and command latency."""
    if not math.isfinite(remaining) or not math.isfinite(maximum):
        raise ValueError('Turn angle and speed must be finite.')
    if not 0 < maximum <= 1.20:
        raise ValueError('Requested turn speed exceeds the factory envelope.')
    if remaining <= 0.04:
        return 0.0
    deceleration = 1.8
    latency = 0.15
    allowance = deceleration * latency
    braking_speed = math.sqrt(allowance * allowance + 2 * deceleration * (remaining - 0.04)) - allowance
    return min(maximum, max(0.12, braking_speed))
