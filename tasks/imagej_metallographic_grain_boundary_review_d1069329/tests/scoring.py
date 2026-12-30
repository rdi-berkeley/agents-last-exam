from collections import Counter
from pathlib import Path
import json
import subprocess
import tempfile

from geometry import TOLERANCE_PIXELS, contour_quality, raster_geometry


FIELDS = ("G01", "G02")
REPRESENTATIONS = ("thin", "thick")


def included(pixels):
    return len(pixels) >= 48 and all(
        0 < index // 256 < 255 and 0 < index % 256 < 255 for index in pixels
    )


def reference_objects(path):
    from PIL import Image

    with Image.open(path) as image:
        if image.size != (256, 256) or image.mode not in ("I;16", "I;16L", "I;16B", "I"):
            raise ValueError(f"Invalid evaluator label image: {path}")
        labels = list(image.getdata())
    groups = {}
    for index, label in enumerate(labels):
        if label < 0:
            raise ValueError(f"Negative evaluator label: {path}")
        if label:
            groups.setdefault(label, []).append(index)
    return [{"label": label, "pixels": pixels} for label, pixels in sorted(groups.items())]


def reference_identities(representations):
    identities = []
    lookup = {}
    for representation in REPRESENTATIONS:
        seen = set()
        for object_ in representations[representation]:
            overlaps = {lookup[pixel] for pixel in object_["pixels"] if pixel in lookup}
            if len(overlaps) > 1:
                raise ValueError("Evaluator representations have ambiguous grain correspondence")
            identity_index = next(iter(overlaps)) if overlaps else len(identities)
            if identity_index in seen:
                raise ValueError("Evaluator representation splits a protected grain identity")
            seen.add(identity_index)
            if identity_index == len(identities):
                identities.append({"alternatives": []})
            identities[identity_index]["alternatives"].append({
                "representation": representation, **object_,
            })
            for pixel in object_["pixels"]:
                lookup[pixel] = identity_index
    result = []
    for identity in identities:
        alternatives = [item for item in identity["alternatives"] if included(item["pixels"])]
        if alternatives:
            result.append({"alternatives": alternatives, "required": len(alternatives) == len(REPRESENTATIONS)})
    return result


def match_objects(identities, submissions):
    import numpy as np
    from scipy.optimize import linear_sum_assignment

    geometries = [[raster_geometry(alternative["pixels"]) for alternative in identity["alternatives"]]
                  for identity in identities]
    pair_quality = {}
    scope_violations = []
    for submission_index, pixels in enumerate(submissions):
        if not included(pixels):
            scope_violations.append({
                "submission_index": submission_index,
                "area": len(pixels),
                "below_minimum_area": len(pixels) < 48,
                "edge_contact": any(not (0 < pixel // 256 < 255 and 0 < pixel % 256 < 255) for pixel in pixels),
            })
            continue
        submission = raster_geometry(pixels)
        for reference_index, alternatives in enumerate(geometries):
            for alternative_index, reference in enumerate(alternatives):
                if not (reference["envelope"] & submission["mask"]):
                    continue
                intersection = (reference["mask"] & submission["mask"]).bit_count()
                union = reference["area"] + submission["area"] - intersection
                quality = contour_quality(reference, submission)
                if 2 * intersection < union and quality["score"] != 1.0:
                    continue
                alternative = identities[reference_index]["alternatives"][alternative_index]
                quality.update({"iou": intersection / union, "representation": alternative["representation"],
                                "label": alternative["label"]})
                pair = (reference_index, submission_index)
                previous = pair_quality.get(pair)
                if previous is None or (quality["score"], quality["iou"]) > (previous["score"], previous["iou"]):
                    pair_quality[pair] = quality
    match_bonus = len(identities) + 1
    weights = np.zeros((len(identities), len(submissions) + len(identities)))
    for (reference_index, submission_index), quality in pair_quality.items():
        required_bonus = match_bonus ** 2 if identities[reference_index]["required"] else 0
        weights[reference_index, submission_index] = required_bonus + match_bonus + quality["score"]
    reference_indices, submission_indices = linear_sum_assignment(weights, maximize=True)
    owners = {int(submission): int(reference) for reference, submission in zip(reference_indices, submission_indices)
              if (reference, submission) in pair_quality}
    true_positive = len(owners)
    matched = set(owners.values())
    return {
        "TP": true_positive,
        "quality_TP": sum(pair_quality[reference, submission]["score"] for submission, reference in owners.items()),
        "FP": len(submissions) - true_positive,
        "FN": sum(identity["required"] and index not in matched for index, identity in enumerate(identities)),
        "optional_omitted": [index for index, identity in enumerate(identities) if not identity["required"] and index not in matched],
        "scope_violations": scope_violations,
        "identities": [
            {"required": identity["required"], "alternatives": [
                {"representation": item["representation"], "label": item["label"], "area": len(item["pixels"])}
                for item in identity["alternatives"]
            ]} for identity in identities
        ],
        "pairs": [
            [reference_index, submission_index, pair_quality[reference_index, submission_index]["iou"]]
            for submission_index, reference_index in sorted(owners.items())
        ],
        "geometry": [
            {"reference_index": reference_index, "submission_index": submission_index,
             **pair_quality[reference_index, submission_index]}
            for submission_index, reference_index in sorted(owners.items())
        ],
    }


def native_checks(report):
    objects = report["objects"]
    names = [object_["name"] for object_ in objects]
    unique_names = all(isinstance(name, str) and name.strip() for name in names) and len(set(names)) == len(names)
    occupied = set()
    nonoverlap = True
    for object_ in objects:
        pixels = set(object_["pixels"])
        if occupied.intersection(pixels):
            nonoverlap = False
        occupied.update(pixels)
    archive_pass = bool(report["archive_complete"] and objects and unique_names and nonoverlap)

    def signatures(items):
        return Counter((item["name"], tuple(item["pixels"])) for item in items)

    overlay_pass = bool(
        report["archive_complete"] and objects and report["pixels_preserved"]
        and report["overlay_complete"]
        and signatures(objects) == signatures(report["overlay_objects"])
    )
    return archive_pass, overlay_pass


def grade(reports, references):
    fields = {
        field: match_objects(
            reference_identities({representation: references[representation][field] for representation in REPRESENTATIONS}),
            [item["pixels"] for item in reports[field]["objects"]],
        )
        for field in FIELDS
    }
    totals = {key: sum(value[key] for value in fields.values()) for key in ("TP", "FP", "FN")}
    denominator = 2 * totals["TP"] + totals["FP"] + totals["FN"]
    quality_tp = sum(value["quality_TP"] for value in fields.values())
    recovery = 2 * quality_tp / denominator if denominator else 0.0
    instance_score = 2 * totals["TP"] / denominator if denominator else 0.0
    native = {field: native_checks(reports[field]) for field in FIELDS}
    rewards = {
        "boundary_recovery": recovery,
        "roi_archives": float(all(result[0] for result in native.values())),
        "overlay_tiffs": float(all(result[1] for result in native.values())),
    }
    rewards["overall"] = (90 * rewards["boundary_recovery"] + 5 * rewards["roi_archives"] + 5 * rewards["overlay_tiffs"]) / 100
    return rewards, {"recovery": {"score": recovery, "instance_score": instance_score,
                                "quality_TP": quality_tp, "tolerance_pixels": TOLERANCE_PIXELS,
                                **totals, "fields": fields},
                     "native": native, "diagnostics": {field: reports[field]["diagnostics"] for field in FIELDS}}


def inspect_field(source, archive, overlay, evidence, classes, jar, java="java"):
    result = subprocess.run(
        [java, "-Xmx512m", "-Djava.awt.headless=true", "-cp", f"{jar}:{classes}",
         "InspectGrains", str(source), str(archive), str(overlay), str(evidence)],
        check=True, text=True, capture_output=True, timeout=45,
    )
    report = json.loads(Path(evidence).read_text())
    report["native_stdout"] = result.stdout
    report["native_stderr"] = result.stderr
    return report


def evaluate(submission, assets, source_code, jar, java="java", javac="javac"):
    references = {
        representation: {
            field: reference_objects(assets / "private" / f"{field}_{representation}.tif")
            for field in FIELDS
        }
        for representation in REPRESENTATIONS
    }
    if not all(any(included(item["pixels"]) for item in references[representation][field])
               for representation in REPRESENTATIONS for field in FIELDS):
        raise ValueError("Evaluator reference unexpectedly has no included grains")
    with tempfile.TemporaryDirectory(prefix="grain-verify-") as temporary:
        work = Path(temporary)
        subprocess.run([javac, "-cp", str(jar), "-d", str(work), str(source_code)], check=True, capture_output=True, text=True, timeout=45)
        control = assets / "provenance" / "reference" / "submission"
        controls = {
            field: inspect_field(assets / "fields" / f"{field}_field.png", control / f"{field}_rois.zip",
                                 control / f"{field}_overlay.tif", work / f"control_{field}.json", work, jar, java)
            for field in FIELDS
        }
        control_rewards, _ = grade(controls, references)
        if any(value != 1.0 for value in control_rewards.values()):
            raise RuntimeError(f"Evaluator native reference control failed: {control_rewards}")
        reports = {
            field: inspect_field(assets / "fields" / f"{field}_field.png", submission / f"{field}_rois.zip",
                                 submission / f"{field}_overlay.tif", work / f"candidate_{field}.json", work, jar, java)
            for field in FIELDS
        }
        return grade(reports, references)
