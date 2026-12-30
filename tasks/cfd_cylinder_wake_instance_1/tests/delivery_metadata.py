import json
import re

from cwb_eval.common import num, safe_file, strict_json_loads


def load_metadata(root, relative):
    path = safe_file(root, relative)
    if path is None:
        return None
    try:
        return strict_json_loads(path.read_text())
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return None


def normalized(value):
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def leaves(value, path=()):
    if isinstance(value, dict):
        identity = next((item for key, item in value.items()
                         if normalized(key) in {"name", "package", "software", "tool"}
                         and isinstance(item, str)), None)
        if identity:
            path = (*path, identity)
        for key, item in value.items():
            yield from leaves(item, (*path, str(key)))
    elif isinstance(value, list):
        for item in value:
            yield from leaves(item, path)
    else:
        yield path, value


def mesh_report_ok(record, cells):
    if not isinstance(record, dict):
        return False
    if "mesh_ok" in record and "n_cells" in record:
        count = record["n_cells"]
        if isinstance(record["mesh_ok"], bool) and isinstance(count, (int, float)):
            return record["mesh_ok"] and not isinstance(count, bool) and count > 0 and count == cells
    statuses, counts = [], []
    for path, value in leaves(record):
        key = normalized(path[-1]) if path else ""
        if key in {"cells", "ncells", "numcells", "cellcount", "numberofcells", "totalcells"}:
            counts.append(num(value) if not isinstance(value, bool) else None)
        if key in {"meshok", "meshvalid", "checkmeshok", "success", "passed", "valid", "status", "result"}:
            if isinstance(value, bool):
                statuses.append(value)
            elif isinstance(value, (int, float)):
                statuses.append(value == 1)
            elif isinstance(value, str):
                statuses.append(normalized(value) in {"ok", "meshok", "pass", "passed", "success", "valid", "true", "1"})
        if isinstance(value, str) and re.search(r"\bMesh\s+OK\s*[.!]?", value, re.I):
            statuses.append(True)
            counts.extend(float(match) for match in re.findall(r"\bcells\s*:\s*(\d+)\b", value, re.I))
    return bool(statuses) and all(statuses) and bool(counts) and all(value == cells for value in counts)
