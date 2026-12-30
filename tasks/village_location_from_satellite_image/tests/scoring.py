import json
import re
import stat
from pathlib import Path

from ale_verify import CheckResult


MAX_ANSWER_BYTES = 64 * 1024
AXES = {"latitude": ("NS", 90), "longitude": ("EW", 180)}


class AnswerError(ValueError):
    pass


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise AnswerError("JSON contains a duplicate key.")
        result[key] = value
    return result


def reject_constant(value):
    raise AnswerError("JSON contains a nonstandard numeric constant.")


def parse_answer(payload):
    if len(payload) > MAX_ANSWER_BYTES:
        raise AnswerError("Answer exceeds the 64-KiB limit.")
    try:
        answer = json.loads(
            payload.decode("utf-8-sig"),
            object_pairs_hook=unique_object,
            parse_constant=reject_constant,
        )
    except AnswerError:
        raise
    except (ValueError, RecursionError) as error:
        raise AnswerError("Answer is not a valid UTF-8 JSON object.") from error
    if not isinstance(answer, dict) or set(answer) != set(AXES):
        raise AnswerError("Answer must contain exactly latitude and longitude.")
    if not all(isinstance(value, str) for value in answer.values()):
        raise AnswerError("Both coordinate values must be strings.")
    return answer


def normalize_coordinate(value, axis):
    hemispheres, maximum = AXES[axis]
    match = re.fullmatch(r"([0-9]+)\s*([NSEW])", value.strip().upper())
    if match is None or match[2] not in hemispheres:
        return None
    digits = match[1].lstrip("0") or "0"
    if len(digits) > 3:
        return None
    magnitude = int(digits)
    if magnitude > maximum or magnitude % 10:
        return None
    return f"{magnitude}{match[2]}"


def load_reference(reference_path):
    reference = parse_answer(Path(reference_path).read_bytes())
    normalized = {
        axis: normalize_coordinate(reference[axis], axis) for axis in AXES
    }
    if any(value is None for value in normalized.values()):
        raise ValueError("Protected reference is not a rounded coordinate pair.")
    return normalized


def score_answer(answer_path, reference):
    path = Path(answer_path)
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise AnswerError("Expected a JSON file at the requested path.")
        with path.open("rb") as stream:
            answer = parse_answer(stream.read(MAX_ANSWER_BYTES + 1))
    except (FileNotFoundError, NotADirectoryError):
        return {
            axis: CheckResult(0.0, "Required answer file is missing.")
            for axis in AXES
        }
    except AnswerError as error:
        return {axis: CheckResult(0.0, str(error)) for axis in AXES}

    results = {}
    for axis in AXES:
        observed = normalize_coordinate(answer[axis], axis)
        correct = observed is not None and observed == reference[axis]
        results[axis] = CheckResult(
            float(correct),
            "Correct rounded coordinate."
            if correct
            else "Coordinate has the wrong value, hemisphere, or format.",
            raw_value=observed,
        )
    return results
