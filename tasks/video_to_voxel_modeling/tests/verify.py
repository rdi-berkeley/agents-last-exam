import json
import time
from collections import Counter
from pathlib import Path

from geometry import Rejected, best_alignment, canonical, constrained_alternatives, parse_state, with_stair_geometry
from schematic import load_schematic


BUILDINGS = ("b02", "b03", "b06", "b07", "b08", "b10", "b14", "b15", "b17", "b18", "b19", "b20")


def evaluate_building(building, spec, output_dir, defaults, catalog):
    reference = with_stair_geometry({tuple(block[:3]): canonical(block[3], defaults)
                                     for block in spec["blocks"]})
    accepted = constrained_alternatives(reference, spec.get("accepted", {}), defaults)
    reference_materials = Counter(parse_state(state)[0] for state in reference.values())
    box = tuple(spec["size"])
    result = {"building": building, "passed": False, "score": 0.0,
              "reference_blocks": len(reference)}
    try:
        candidate = load_schematic(output_dir / f"{building}.schem", defaults, catalog, box)
        output_materials = Counter(parse_state(state)[0] for state in candidate.values())
        output = with_stair_geometry(candidate)
        score, offset, correct = best_alignment(reference, output, box, accepted)
    except Rejected as error:
        return dict(result, rejected=str(error)[:500])
    material_difference = {
        name: {"expected": reference_materials[name], "actual": output_materials[name]}
        for name in sorted(reference_materials.keys() | output_materials.keys())
        if reference_materials[name] != output_materials[name]
    }
    result.update(score=score, passed=score == 1.0 and not material_difference,
                  material_difference=material_difference, offset=list(offset),
                  output_blocks=len(output), correct=correct,
                  missing=len(reference) - correct, extra_or_wrong=len(output) - correct)
    return result


def evaluate_all(output_dir, assets):
    expected = json.loads((assets / "expected.json").read_text())
    defaults = json.loads((assets / "block_defaults.json").read_text())
    catalog = json.loads((assets / "blocks.json").read_text())["blocks"]
    if set(expected["buildings"]) != set(BUILDINGS):
        raise RuntimeError("protected reference does not contain the required twelve buildings")
    return [evaluate_building(building, expected["buildings"][building], output_dir,
                              defaults, catalog) for building in BUILDINGS]


def main():
    from ale_verify import CheckResult, Verification

    started = time.monotonic()
    results = evaluate_all(Path("/home/user/output"), Path("assets"))
    verification = Verification()
    for result in results:
        verification.check(result["building"] + "_exact", CheckResult(
            float(result["passed"]),
            "Exact building match" if result["passed"] else "Building does not match",
            result,
        ))
        verification.stat(result["building"] + "_iou", result["score"])
    verification.stat("near_perfect_count", sum(result["score"] >= 0.95 for result in results))
    verification.stat("mean_iou", sum(result["score"] for result in results) / len(results))
    verification.stat("elapsed_seconds", time.monotonic() - started)
    verification.aggregate("overall")
    verification.write()


if __name__ == "__main__":
    main()
