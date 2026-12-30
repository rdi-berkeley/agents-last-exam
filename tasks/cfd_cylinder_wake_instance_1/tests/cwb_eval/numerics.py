import re

from .common import num
from .foam_values import dictionary_values, switch_value


def normalized_scheme(value):
    return " ".join(value.split()) if isinstance(value, str) else value


def case_numerics(read, declared=None):
    result = {key: normalized_scheme(read("system/fvSchemes", entry)) for key, entry in (
        ("ddt", "ddtSchemes/default"), ("div_U", "divSchemes/div(phi,U)"),
        ("laplacian", "laplacianSchemes/default"))}
    for key, entry in (("piso", "PISO"), ("p_solver", "solvers/p"),
                       ("p_final_solver", "solvers/pFinal"), ("U_solver", "solvers/U")):
        try:
            result[key] = dictionary_values(read("system/fvSolution", entry), (declared or {}).get(key))
        except (ValueError, RecursionError):
            result[key] = {}
    result["piso"].setdefault("momentumPredictor", True)
    final = num(read("system/fvSolution", "solvers/pFinal/tolerance"))
    result["p_solver"]["final_tolerance"] = final if final is not None else result["p_solver"].get("tolerance")
    return result


def numerical_errors(settings, literal_settings=True):
    errors = []
    if not isinstance(settings, dict) or any(not isinstance(settings.get(group), dict) for group in ("piso", "p_solver", "U_solver")):
        return ["numerical configuration must contain resolved solver and PISO mappings"]
    if normalized_scheme(settings.get("ddt")) != "backward" or normalized_scheme(settings.get("div_U")) not in ("Gauss linearUpwind grad(U)", "Gauss LUST grad(U)") or normalized_scheme(settings.get("laplacian")) != "Gauss linear corrected":
        errors.append("schemes outside the public protocol")
    for field, minimum in (("nCorrectors", 2), ("nNonOrthogonalCorrectors", 0)):
        value = settings["piso"].get(field, 0 if field == "nNonOrthogonalCorrectors" else None)
        count = num(value)
        if isinstance(value, bool) or count is None or count < minimum or not count.is_integer():
            errors.append(f"PISO {field} must be an integer >={minimum}")
    predictor = settings["piso"].get("momentumPredictor", True)
    if switch_value(predictor) is None:
        errors.append("momentumPredictor must be a boolean or OpenFOAM switch")
    final = settings.get("p_final_solver", {})
    if not isinstance(final, dict):
        return errors + ["p_final_solver must be a solver mapping"]
    tolerance_value = final.get("tolerance", settings["p_solver"].get("final_tolerance"))
    tolerance = num(tolerance_value)
    if isinstance(tolerance_value, bool) or tolerance is None or not 0 < tolerance <= 1e-6:
        errors.append("final pressure tolerance must be positive and <=1e-6")
    for group in ("piso", "p_solver", "p_final_solver", "U_solver"):
        if literal_settings and not literal_option(settings.get(group, {})):
            errors.append(f"{group} contains a nonliteral or nonfinite solver setting")
    if settings.get("write_format", "binary") not in ("ascii", "binary"):
        errors.append("invalid field write format")
    precision = num(settings.get("write_precision", 12))
    if isinstance(settings.get("write_precision"), bool) or precision is None or precision < 1 or not float(precision).is_integer():
        errors.append("invalid field write precision")
    return errors


def literal_option(value):
    if isinstance(value, dict):
        return all(isinstance(key, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", key)
                   and literal_option(item) for key, item in value.items())
    if isinstance(value, list):
        return all(not isinstance(item, dict) and literal_option(item) for item in value)
    if isinstance(value, (bool, int, float)):
        return num(value) is not None
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", value) or
        re.fullmatch(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", value) and num(value) is not None)
