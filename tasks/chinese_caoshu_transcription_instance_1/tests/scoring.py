import hashlib
import json
import stat
import unicodedata
from pathlib import Path


FILENAMES = tuple(f"{index:03}.png" for index in range(1, 17))
MAX_OUTPUT_BYTES = 1_048_576


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate object key")
        result[key] = value
    return result


def reject_constant(value):
    raise ValueError("Non-JSON numeric constant")


def load_references(asset_directory):
    assets = Path(asset_directory)
    reference = json.loads((assets / "answers.json").read_text(encoding="utf-8"))
    items = reference["items"]
    answers = {item["image"]: item["answer"] for item in items}
    if len(items) != 16 or set(answers) != set(FILENAMES):
        raise ValueError("Protected reference must contain exactly the 16 images")
    if any(not isinstance(value, str) or len(value) != 1 for value in answers.values()):
        raise ValueError("Protected reference answers must be single characters")
    manifest = json.loads((assets / "input-manifest.json").read_text(encoding="utf-8"))
    if set(manifest) != set(FILENAMES):
        raise ValueError("Protected input manifest must contain exactly the 16 images")
    for entry in manifest.values():
        if not isinstance(entry["size"], int) or entry["size"] <= 0:
            raise ValueError("Invalid protected input size")
        if len(entry["sha256"]) != 64 or len(bytes.fromhex(entry["sha256"])) != 32:
            raise ValueError("Invalid protected input hash")
    return answers, manifest


def read_submission(output_path):
    output = Path(output_path)
    try:
        metadata = output.lstat()
    except FileNotFoundError:
        return {}, "predictions.json is missing"
    if not stat.S_ISREG(metadata.st_mode):
        return {}, "predictions.json is not a regular file"
    if metadata.st_size > MAX_OUTPUT_BYTES:
        return {}, "predictions.json exceeds 1 MiB"
    with output.open("rb") as handle:
        content = handle.read(MAX_OUTPUT_BYTES + 1)
    if len(content) > MAX_OUTPUT_BYTES:
        return {}, "predictions.json exceeds 1 MiB"
    try:
        document = json.loads(
            content.decode("utf-8-sig"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except (ValueError, RecursionError):
        return {}, "predictions.json is not a single valid UTF-8 JSON object with unique keys"
    if not isinstance(document, dict) or set(document) != set(FILENAMES):
        return {}, "Expected exactly the 16 required image filenames as object keys"
    return document, None


def input_is_unchanged(input_path, reference):
    path = Path(input_path)
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size != reference["size"]:
        return False
    with path.open("rb") as handle:
        content = handle.read(reference["size"] + 1)
    return (
        len(content) == reference["size"]
        and hashlib.sha256(content).hexdigest() == reference["sha256"]
    )


def evaluate(output_path, input_directory, answers, manifest):
    submission, error = read_submission(output_path)
    results = []
    for filename in FILENAMES:
        value = submission.get(filename)
        stripped = value.strip() if isinstance(value, str) else None
        normalized = (unicodedata.normalize("NFC", stripped)
                      if stripped is not None and len(stripped) == 1 else None)
        preserved = input_is_unchanged(Path(input_directory) / filename, manifest[filename])
        exact_match = normalized == unicodedata.normalize("NFC", answers[filename])
        correct = error is None and preserved and exact_match
        results.append({
            "filename": filename,
            "expected": answers[filename],
            "submitted_type": type(value).__name__,
            "submitted_json_preview": json.dumps(value[:80], ensure_ascii=True) if isinstance(value, str) else None,
            "submitted_length": len(value) if isinstance(value, str) else None,
            "normalized_json_preview": json.dumps(normalized[:80], ensure_ascii=True) if normalized is not None else None,
            "exact_match": exact_match,
            "input_unchanged": preserved,
            "structure_error": error,
            "correct": correct,
        })
    correct_count = sum(item["correct"] for item in results)
    return {
        "items": results,
        "structure_valid": error is None,
        "correct_count": correct_count,
        "accuracy_percent": 100 * correct_count / 16,
        "summary": f"{correct_count}/16 ({100 * correct_count / 16:.1f}%)",
    }
