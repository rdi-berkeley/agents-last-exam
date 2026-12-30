import json
import re
from pathlib import Path

import numpy as np

from grade_las import GRID_ATOL, CandidateFormatError, grade, parse_candidate


UNITS = {"GR": "GAPI", "RD": "OHMM", "RS": "OHMM", "RMLL": "OHMM",
         "ZDEN": "G/C3", "CNC": "PU", "PE": "B/E"}
GRID = np.round(985.0 + np.arange(1401) * 0.15, 6)
CREDIT = "Source: NLOG.NL / TNO — Geological Survey of the Netherlands."
IDENTITY_FIELDS = {
    "WELL", "WELLNAME", "WELLID", "UWI", "API", "APIN", "APINUMBER",
    "LOC", "LOCATION", "LAT", "LATI", "LATITUDE", "LON", "LONG", "LONGITUDE",
    "XCOORD", "YCOORD", "XCOORDINATE", "YCOORDINATE", "EASTING", "NORTHING",
    "UTMX", "UTMY", "COMP", "COMPANY", "OPER", "OPERATOR", "FLD", "FIELD",
    "LEAS", "LEASE", "CNTY", "COUNTY", "PROV", "PROVINCE", "STAT", "STATE",
    "CTRY", "COUNTRY", "TOWN", "TOWNSHIP", "RANG", "SECT", "RIG",
    "PERSONNEL", "ENGI", "ENGINEER", "LOGGEDBY",
}


def normalize_credit(text):
    return re.sub(r"[^a-z0-9]", "", text.casefold())


def inspect_delivery(path):
    contract, candidate = _inspect_delivery(path)
    return contract


def _inspect_delivery(path):
    result = {"fatal_errors": [], "curve_errors": {}, "source_credit": False,
              "parseable": False, "samples": 0}
    if not path.is_file():
        result["fatal_errors"].append("Required LAS file is missing.")
        return result, None
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        candidate = parse_candidate(text)
    except CandidateFormatError as error:
        result["fatal_errors"].append(f"LAS parse failed: {type(error).__name__}: {error}")
        return result, None
    if not candidate.curves:
        result["fatal_errors"].append("LAS contains no curve definitions.")
        return result, candidate
    names = [curve.mnemonic.strip().upper() for curve in candidate.curves]
    data = np.asarray(candidate.data, dtype=float)
    result["parseable"] = True
    result["samples"] = int(data.shape[0])
    header_lines = []
    data_rows = []
    in_data = False
    delimiter = str(getattr(candidate.version.get("DLM"), "value", "SPACE")).strip().upper()
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("~"):
            in_data = stripped[1:2].upper() == "A"
            if not in_data:
                header_lines.append(line)
            continue
        if not in_data:
            header_lines.append(line)
        elif stripped and not stripped.startswith("#"):
            data_rows.append(stripped.split(",") if delimiter == "COMMA" else stripped.split())
        elif stripped.startswith("#"):
            header_lines.append(line)
    result["source_credit"] = normalize_credit(CREDIT) in normalize_credit("\n".join(header_lines))
    if len(data_rows) != 1401 or any(len(row) != len(names) for row in data_rows):
        result["fatal_errors"].append("Expected 1401 unwrapped sample records.")
    else:
        try:
            if not np.isfinite(np.array(data_rows, dtype=float)).all():
                result["fatal_errors"].append("Use the declared numeric null, not NaN or infinity.")
        except ValueError:
            result["fatal_errors"].append("Non-numeric ASCII data record.")
    try:
        if float(candidate.version["VERS"].value) != 2.0:
            result["fatal_errors"].append("LAS version must be 2.0.")
        if str(candidate.version["WRAP"].value).strip().upper() != "NO":
            result["fatal_errors"].append("LAS WRAP must be NO.")
        for key, expected in {"STRT": 985.0, "STOP": 1195.0, "STEP": 0.15,
                              "NULL": -999.25}.items():
            item = candidate.well[key]
            if not np.isclose(float(item.value), expected, rtol=0, atol=0.00001):
                result["fatal_errors"].append(f"Incorrect {key} header.")
            if key != "NULL" and item.unit.strip().upper() != "M":
                result["fatal_errors"].append(f"{key} unit must be M.")
    except (KeyError, TypeError, ValueError) as error:
        result["fatal_errors"].append(f"Required LAS header is missing or invalid: {error}")
    for section_name, section in (("Well", candidate.well), ("Parameter", candidate.params)):
        for item in section:
            name = re.sub(r"[^A-Z0-9]", "", item.mnemonic.split(":")[0].upper())
            if name in IDENTITY_FIELDS and item.value is not None and str(item.value).strip():
                result["fatal_errors"].append(
                    f"Well-identifying metadata must be blank: {section_name}.{item.mnemonic}")
    if not names or names[0] != "DEPT":
        result["fatal_errors"].append("First curve must be DEPT.")
    elif candidate.curves[0].unit.strip().upper() != "M":
        result["fatal_errors"].append("DEPT must use metres.")
    if data.shape[0] != 1401 or not names or not np.allclose(data[:, 0], GRID, rtol=0, atol=GRID_ATOL):
        result["fatal_errors"].append("Depth samples do not match the ascending requested grid.")
    if len(set(names)) != len(names) or set(names) - {"DEPT", *UNITS}:
        result["fatal_errors"].append("Unexpected or duplicate curve mnemonic.")
    for name, unit in UNITS.items():
        if name not in names:
            result["curve_errors"][name] = "Required curve is missing."
        elif candidate.curves[names.index(name)].unit.strip().upper() != unit:
            result["curve_errors"][name] = f"Expected {unit} units."
    return result, candidate


def evaluate(path, assets):
    manifest = json.loads((assets / "manifest.json").read_text())
    for name in ("reference.las", "hard_zones.json"):
        if not (assets / name).is_file():
            raise FileNotFoundError(f"Missing protected verification asset: {name}")
    contract, candidate = _inspect_delivery(path)
    report = None
    if not contract["fatal_errors"]:
        report = grade(path, assets / "reference.las", assets / "manifest.json",
                       assets / "hard_zones.json", candidate=candidate)
        if report["gate"] not in (None, "no_required_curves_found"):
            raise RuntimeError(f"Unexpected numerical grading gate: {report['gate']}")
        for spec in manifest["required_curves"]:
            name = spec["output_mnemonic"]
            if name not in report["curves"] or "score" not in report["curves"][name]:
                raise RuntimeError(f"Missing numerical result for {name}")
            score = report["curves"][name]["score"]
            if not isinstance(score, (int, float)) or not np.isfinite(score) or not 0 <= score <= 1:
                raise RuntimeError(f"Invalid numerical score for {name}: {score!r}")
    accepted_contract = not contract["fatal_errors"] and not contract["curve_errors"]
    criteria = {
        "las_contract": {"score": float(accepted_contract), "details": contract},
        "source_credit": {"score": float(contract["source_credit"]),
                          "details": {"present_in_las": contract["source_credit"]}},
    }
    for spec in manifest["required_curves"]:
        name = spec["output_mnemonic"]
        details = report["curves"][name] if report is not None else {
            "score": 0.0, "delivery_errors": contract["fatal_errors"]}
        eligible = (not contract["fatal_errors"] and contract["source_credit"]
                    and name not in contract["curve_errors"])
        criteria[name] = {"score": float(details["score"]) if eligible else 0.0,
                          "weight": float(spec["weight"]), "details": details,
                          "delivery_eligible": eligible}
    overall = sum(criteria[name]["score"] * criteria[name]["weight"] for name in UNITS) / 10.0
    return {"criteria": criteria, "overall": overall, "numerical_report": report}


def record_results(result, verification):
    from ale_verify import CheckResult

    for name, item in result["criteria"].items():
        verification.check(name, CheckResult(item["score"], f"{name} deliverable assessment", item),
                           weight=item.get("weight", 1.0))
    verification.aggregate("overall", inputs=list(UNITS))
    verification.write()


def main():
    from ale_verify import Verification

    result = evaluate(Path("/home/user/output/well_digitized.las"), Path("assets"))
    record_results(result, Verification())


if __name__ == "__main__":
    main()
