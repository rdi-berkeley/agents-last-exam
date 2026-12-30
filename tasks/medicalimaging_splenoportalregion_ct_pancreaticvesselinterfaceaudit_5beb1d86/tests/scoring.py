import math


WEIGHTS = {"pancreas_dice": 15, "pancreas_surface": 9, "spleen_dice": 5, "spleen_surface": 3,
           "portal_vein_and_splenic_vein_dice": 30, "portal_vein_and_splenic_vein_surface": 18,
           "native_scene": 10, "standalone_segmentation": 4, "reports": 6}
ANATOMY_LIMITS = {"dice": (0.78, 0.90), "surface": (0.65, 0.85)}


def continuous_reward(value, zero, full):
    if not all(math.isfinite(number) for number in (value, zero, full)) or zero >= full:
        raise ValueError("Anatomical scoring requires finite values and increasing limits")
    if value <= zero:
        return 0.0
    if value >= full:
        return 1.0
    return (value - zero) / (full - zero)


def rewards(metrics, native_scene, standalone, reports):
    scores = {"native_scene": float(native_scene), "standalone_segmentation": float(standalone), "reports": float(reports)}
    acceptance_points = sum(scores[name] * WEIGHTS[name] for name in scores)
    for name, item in metrics.items():
        for metric, (lower, full) in ANATOMY_LIMITS.items():
            criterion = name + "_" + metric
            value = item[metric]
            scores[criterion] = continuous_reward(value, lower, full)
            acceptance_points += WEIGHTS[criterion] * (int(value >= lower) + int(value >= full)) / 2
    reward_points = sum(scores[name] * weight for name, weight in WEIGHTS.items())
    accepted = acceptance_points >= 85 and native_scene and standalone and reports and all(item["count"] > 0 and item["dice"] >= 0.85 and item["surface"] >= 0.70 for item in metrics.values())
    return scores, bool(accepted), reward_points, acceptance_points
