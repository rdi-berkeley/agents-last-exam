import json
from pathlib import Path
import re
from typing import TextIO

from ale_verify import CheckResult


FIELDS = (
    "n_subunits",
    "n_barrel_strands",
    "hairpin_first_residue",
    "hairpin_last_residue",
)
WRAPPER = re.compile(r" *<EVAL_ANSWER> *(\{.*\}) *</EVAL_ANSWER> *", re.DOTALL)


class InvalidAnswer(ValueError):
    pass


def normalize_whitespace(stream: TextIO) -> str:
    output = []
    in_string = False
    escaped = False
    previous_space = False
    while chunk := stream.read(65536):
        for character in chunk:
            if not in_string and character in " \t\r\n":
                if not previous_space:
                    output.append(" ")
                previous_space = True
                continue
            output.append(character)
            previous_space = False
            if escaped:
                escaped = False
            elif in_string and character == "\\":
                escaped = True
            elif character == '"':
                in_string = not in_string
            if len(output) > 4096:
                raise InvalidAnswer("Answer is not a compact four-integer object.")
    return "".join(output)


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidAnswer("Duplicate JSON keys are not allowed.")
        result[key] = value
    return result


def parse_answer(stream: TextIO) -> dict[str, int]:
    normalized = normalize_whitespace(stream)
    match = WRAPPER.fullmatch(normalized)
    if match is None:
        raise InvalidAnswer("Expected exactly one EVAL_ANSWER-wrapped JSON object.")
    try:
        answer = json.loads(match.group(1), object_pairs_hook=unique_object)
    except (ValueError, RecursionError) as error:
        raise InvalidAnswer("Invalid JSON object: " + str(error)[:160]) from error
    if set(answer) != set(FIELDS):
        raise InvalidAnswer("The JSON object must have exactly the four requested keys.")
    if any(type(answer[field]) is not int for field in FIELDS):
        raise InvalidAnswer("Every answer value must be a JSON integer.")
    return answer


def evaluate_answer(path: Path, reference: dict) -> dict[str, CheckResult]:
    expected = reference["config"]["ground_truth"]
    tolerances = reference["config"]["tolerances"]
    if reference["type"] != "numeric_tolerance" or set(expected) != set(FIELDS) or set(tolerances) != set(FIELDS):
        raise ValueError("Invalid private grading configuration.")
    for field in FIELDS:
        if type(expected[field]) is not int or tolerances[field]["type"] != "absolute":
            raise ValueError("Invalid private grading configuration.")
        if not isinstance(tolerances[field]["value"], (int, float)) or tolerances[field]["value"] < 0:
            raise ValueError("Invalid private tolerance.")
    try:
        with path.open(encoding="utf-8") as stream:
            answer = parse_answer(stream)
    except (FileNotFoundError, IsADirectoryError, UnicodeError, InvalidAnswer) as error:
        diagnostic = f"No valid submitted answer: {error}"
        return {name: CheckResult(0.0, diagnostic) for name in ("answer_format", *FIELDS)}

    results = {"answer_format": CheckResult(1.0, "One tagged JSON object with exactly four integer fields.")}
    for field in FIELDS:
        error = abs(answer[field] - expected[field])
        tolerance = tolerances[field]["value"]
        results[field] = CheckResult(
            float(error <= tolerance),
            "Compared the submitted integer to the supplied expert reference.",
            {"actual": answer[field], "expected": expected[field], "absolute_error": error, "tolerance": tolerance},
        )
    return results
