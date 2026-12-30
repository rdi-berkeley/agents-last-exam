import re
import posixpath
from collections import defaultdict
from pathlib import Path

from cwb_eval.common import load_json, safe_file, sha256_file
from cwb_eval.s1 import selected_case_names


CASE_INPUTS = (
    "0/U", "0/p", "constant/physicalProperties", "system/blockMeshDict",
    "system/controlDict", "system/fvSchemes", "system/fvSolution",
)


def required_inputs(output):
    names = sorted(set(selected_case_names(output / "stage1")) | {"re020_L1", "re100_L1"})
    required = [f"stage1/configs/{name}.yaml" for name in names]
    directories = [f"stage1/cases/{name}" for name in names]
    directories += [f"stage2/revalidation/{experiment}" for experiment in ("EXPA", "EXPB")]
    required.extend(f"{directory}/{relative}" for directory in directories for relative in CASE_INPUTS)
    return required


def check_manifest(output):
    manifest = load_json(output, "input_hashes.json") or {}
    normalized = defaultdict(list)
    for key, value in manifest.items():
        normalized[posixpath.normpath(key)].append(value)
    required = required_inputs(output)
    missing, invalid = [], []
    verified = []
    for relative in required:
        aliases = (relative, "output/" + relative)
        declarations = [value for key in aliases for value in normalized.get(key, [])]
        source = safe_file(output, relative)
        if source is None or not declarations:
            missing.append(relative)
        elif any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", value)
                 for value in declarations):
            invalid.append(relative)
        else:
            digest = sha256_file(source)
            if any(value.lower() != digest for value in declarations):
                invalid.append(relative)
            else:
                verified.append(relative)
    config = "configs/benchmark.yaml"
    aliases = (config, "starter/" + config, "input/" + config)
    expected = sha256_file(Path(__file__).resolve().parent / config)
    for key in aliases:
        if key in normalized:
            if any(not isinstance(value, str) or value.lower() != expected for value in normalized[key]):
                invalid.append(key)
            else:
                verified.append(key)
    recognized = set(aliases) | set(required) | {"output/" + relative for relative in required}
    detail = {"required_count": len(required), "verified": verified,
              "missing": missing, "invalid": invalid,
              "optional_entries_not_used_for_credit": sum(posixpath.normpath(key) not in recognized for key in manifest)}
    return not missing and not invalid, detail
