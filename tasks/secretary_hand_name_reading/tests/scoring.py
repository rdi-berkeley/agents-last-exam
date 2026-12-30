import json
import re
import stat
import unicodedata
from pathlib import Path


MAX_FILE_BYTES = 1024 * 1024
NON_LETTERS = re.compile(r"[^a-z]+")


class Rejected(ValueError):
    pass


def normalize(text):
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(character for character in decomposed
                       if not unicodedata.combining(character))
    folded = stripped.lower().replace("ſ", "s").replace("[", "").replace("]", "")
    words = NON_LETTERS.sub(" ", folded.replace("v", "u")).split()
    return " ".join(word[1:] if word.startswith("ff") else word for word in words)


def reject_constant(value):
    raise Rejected(f"Non-JSON numeric constant: {value}")


def load_answers(path):
    path = Path(path)
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        raise Rejected("Missing answers.json") from None
    if not stat.S_ISREG(metadata.st_mode):
        raise Rejected("answers.json must be a regular file, not a symbolic link")
    if metadata.st_size > MAX_FILE_BYTES:
        raise Rejected("answers.json exceeds 1,048,576 bytes")
    with path.open("rb") as stream:
        content = stream.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise Rejected("answers.json exceeds 1,048,576 bytes")
    try:
        answers = json.loads(content.decode("utf-8"), parse_constant=reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise Rejected(f"Invalid UTF-8 JSON: {type(error).__name__}") from None
    if not isinstance(answers, dict):
        raise Rejected("The top level must be a JSON object")
    return answers


def entry_names(value):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not value:
        raise Rejected("Entry must be a nonempty list of strings or a single string")
    if not all(isinstance(name, str) for name in value):
        raise Rejected("Every name must be a string")
    names = [normalize(name) for name in value]
    if not all(names):
        raise Rejected("A name has no letters after normalization")
    return names


def max_matching(answers, accepted):
    owners = {}

    def assign(name_index, visited):
        for answer_index, answer in enumerate(answers):
            if answer in accepted[name_index] and answer_index not in visited:
                visited.add(answer_index)
                if answer_index not in owners or assign(owners[answer_index], visited):
                    owners[answer_index] = name_index
                    return True
        return False

    return sum(assign(name_index, set()) for name_index in range(len(accepted)))


def edit_distance(left, right):
    previous = list(range(len(right) + 1))
    for row, left_character in enumerate(left, 1):
        current = [row]
        for column, right_character in enumerate(right, 1):
            current.append(min(previous[column] + 1, current[column - 1] + 1,
                               previous[column - 1] + (left_character != right_character)))
        previous = current
    return previous[-1]


def name_cer(answers, accepted):
    best = 1.0
    for reading in accepted:
        for answer in answers:
            if answer == reading:
                return 0.0
            if abs(len(answer) - len(reading)) >= len(reading) * best:
                continue
            best = min(best, edit_distance(answer, reading) / len(reading))
    return best


def evaluate_image(image_id, specification, answers, rejected=None):
    accepted = [{normalize(reading) for reading in readings}
                for readings in specification["names"]]
    result = {"image": image_id, "passed": False, "names": len(accepted),
              "names_matched": 0, "name_cers": [1.0] * len(accepted)}
    try:
        if rejected is not None:
            raise Rejected(rejected)
        if image_id not in answers:
            raise Rejected("Missing image entry")
        given = entry_names(answers[image_id])
    except Rejected as error:
        result["reason"] = str(error)
        return result
    matched = max_matching(given, accepted)
    unique_given = set(given)
    passed = len(given) == len(accepted) and matched == len(accepted)
    result.update(
        passed=passed,
        names_matched=matched,
        name_cers=[round(name_cer(unique_given, readings), 4) for readings in accepted],
        submitted_names=len(given),
        answers_preview=[answer[:160] for answer in given[:4]],
        reason="Complete one-to-one match" if passed else "Name content or count does not match",
    )
    return result


def evaluate_path(path, expected):
    rejected = None
    answers = None
    try:
        answers = load_answers(path)
        if any(image_id not in expected["images"] for image_id in answers):
            raise Rejected("answers.json contains an unexpected image ID")
    except Rejected as error:
        rejected = str(error)
    results = [evaluate_image(image_id, specification, answers, rejected)
               for image_id, specification in expected["images"].items()]
    name_cers = [value for result in results for value in result["name_cers"]]
    return {
        "images": results,
        "overall": sum(result["passed"] for result in results) / len(results),
        "stats": {
            "images_passed": sum(result["passed"] for result in results),
            "images_total": len(results),
            "names_matched": sum(result["names_matched"] for result in results),
            "names_total": len(name_cers),
            "mean_name_cer": round(sum(name_cers) / len(name_cers), 4),
            "names_cer_le_0_10": sum(value <= 0.10 for value in name_cers),
        },
    }
