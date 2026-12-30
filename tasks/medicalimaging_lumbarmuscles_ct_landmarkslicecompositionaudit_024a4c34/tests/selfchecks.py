from functools import partial
import gzip
import json
import shutil

from contract import CRITERIA, FILES


def delivery_failure_checks(reference_folder, ct, values, ct_path, reference, geo, directory, scorer, inspector):
    directory.mkdir(parents=True, exist_ok=False)
    damaged = directory / "damaged_candidate"
    damaged.mkdir()
    for filename in FILES:
        shutil.copyfile(reference_folder / filename, damaged / filename)
    (damaged / "scene.mrb").write_bytes(b"Confirmed malformed ZIP/MRB bytes")
    expected = {name: float(name not in ("scene", "standalone")) for name in CRITERIA}
    header = b"NRRD0005\ntype: uint8\ndimension: 3\nsizes: 2 3 4\nencoding: raw\n\n"
    malformed = {
        "confirmed_malformed_candidate": b"Confirmed malformed NRRD bytes",
        "valid_magic_missing_fields": b"NRRD0005\n\n",
        "truncated_raw_payload": header + bytes(23),
        "truncated_gzip_payload": header.replace(b"raw", b"gzip") + gzip.compress(bytes(24))[:-4],
        "invalid_dimensions": header.replace(b"sizes: 2 3 4", b"sizes: 2 -3 4") + bytes(24),
    }
    results = {}
    for name, content in malformed.items():
        (damaged / "final.seg.nrrd").write_bytes(content)
        scores, detail = scorer(damaged, ct, values, ct_path, reference, geo, directory / name)
        if scores != expected or detail["work_product_pass"]:
            raise RuntimeError("Malformed native files did not receive expected delivery failure: " + name)
        results[name] = {
            "expected": "scene/standalone zero; anatomy/reports one; work product false",
            "scores": scores, "work_product_pass": detail["work_product_pass"],
            "native": detail["native"], "passed": True,
        }
    for mode in ("read", "extract"):
        probe_directory = directory / mode
        runner = partial(inspector, probe=mode)
        try:
            scorer(reference_folder, ct, values, ct_path, reference, geo, probe_directory, native_runner=runner)
        except RuntimeError as error:
            receipt = json.loads((probe_directory / "candidate_native/native.json").read_text())
            if receipt.get("status") != "error" or "checks" in receipt or "Failed to load" not in receipt.get("traceback", ""):
                raise RuntimeError("Native failure probe did not exercise the wrapped Slicer load failure: " + mode) from error
            results[mode + "_failure"] = {
                "expected": "production score raises, without returning any rewards",
                "scores_returned": False, "native_receipt": receipt,
                "raised": str(error), "passed": True,
            }
        else:
            raise RuntimeError("Native I/O failure unexpectedly returned candidate scores: " + mode)
    (directory / "checks.json").write_text(json.dumps(results, indent=2, allow_nan=False))
    return results
