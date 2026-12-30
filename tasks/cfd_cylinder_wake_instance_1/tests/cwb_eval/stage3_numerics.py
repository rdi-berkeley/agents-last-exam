from cwbench.config import deep_merge

from .common import load_json, num
from .numerics import numerical_errors
from .foam_values import switch_value


def declared_numerics(output, scenario, cfg):
    metrics = load_json(output / "stage3", "per_case_metrics.json") or {}
    scenarios = metrics.get("scenarios", {})
    record = scenarios.get(scenario, {}) if isinstance(scenarios, dict) else {}
    settings = deep_merge(cfg["numerics"], {})
    sources, errors = [], []
    for label, container in (("numerics", metrics), (f"scenarios.{scenario}.numerics", record)):
        if not isinstance(container, dict) or "numerics" not in container:
            continue
        declared = container["numerics"]
        sources.append(label)
        if not isinstance(declared, dict):
            errors.append(f"{label} must be a numerical settings object")
            continue
        unknown = set(declared) - set(cfg["numerics"]) - {"p_final_solver"}
        if unknown:
            errors.append(f"{label}: unknown numerical settings: {sorted(unknown)}")
        settings = deep_merge(settings, declared)
    errors.extend(numerical_errors(settings))
    level = "L2" if scenario == "D1_L2" else "L1"
    delta = settings.get("dt")
    if delta is not None and (isinstance(delta, bool) or num(delta) != cfg["mesh"]["levels"][level]["dt"]):
        errors.append("Stage 3 timestep must equal the scenario's public level timestep")
    if not errors:
        for field in ("nCorrectors", "nNonOrthogonalCorrectors"):
            settings["piso"][field] = int(num(settings["piso"][field]))
        settings["piso"]["momentumPredictor"] = switch_value(settings["piso"]["momentumPredictor"])
        settings["write_precision"] = int(num(settings["write_precision"]))
    return {"settings": settings, "source": "per_case_metrics.json: " + ", ".join(sources)
            if sources else "documented public numerical defaults", "errors": errors}
