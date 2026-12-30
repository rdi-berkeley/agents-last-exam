import json
import re
import stat
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile


MAX_BYTES = 2_097_152
MAX_SPANS = 25
WORD_RE = re.compile(r"[^\W_]+(?:[’'\\-][^\W_]+)*", re.UNICODE)
REFERENCE_ROOT = "pisa_writing_fragmented_authorship_ale_20_v1/"


class SubmissionError(ValueError):
    pass


def load_reference(path):
    with ZipFile(path) as archive:
        cases = [json.loads(line) for line in archive.read(
            REFERENCE_ROOT + "participant/cases.jsonl"
        ).decode("utf-8").splitlines()]
        passages = [json.loads(line) for line in archive.read(
            REFERENCE_ROOT + "evaluator/gold_groups.jsonl"
        ).decode("utf-8").splitlines()]
    texts = {case["case_id"]: case["text"] for case in cases}
    grouped = defaultdict(list)
    for passage in passages:
        case_id = passage["case_id"]
        start, end = passage["char_start"], passage["char_end"]
        assert 0 <= start < end <= len(texts[case_id])
        assert texts[case_id][start:end] == passage["text"]
        grouped[case_id].append(passage)
    assert len(cases) == len(texts) == 20 and len(passages) == 81
    assert set(grouped) == set(texts)
    for case_id, groups in grouped.items():
        previous_end = -1
        words = list(WORD_RE.finditer(texts[case_id]))
        for group in sorted(groups, key=lambda row: row["char_start"]):
            assert previous_end <= group["char_start"]
            previous_end = group["char_end"]
            indices = {index for index, word in enumerate(words)
                       if word.start() < group["char_end"] and word.end() > group["char_start"]}
            assert indices == set(range(group["word_token_start"], group["word_token_end"]))
    return texts, dict(grouped)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise SubmissionError("Duplicate JSON object key")
        result[key] = value
    return result


def reject_constant(value):
    raise SubmissionError("Non-standard JSON numeric constant")


def bounded_integer(value):
    return int(value) if len(value) <= 20 else None


def parse_submission(path, texts):
    try:
        status = path.stat()
    except FileNotFoundError as error:
        raise SubmissionError("Submission is missing") from error
    if not stat.S_ISREG(status.st_mode):
        raise SubmissionError("Submission must be a regular file")
    try:
        with path.open("rb") as stream:
            payload = stream.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise SubmissionError("Submission exceeds 2 MiB")
        lines = payload.decode("utf-8-sig").split("\n")
        predictions = {}
        for line in lines:
            if not line.strip():
                continue
            row = json.loads(line, object_pairs_hook=unique_object,
                             parse_constant=reject_constant, parse_int=bounded_integer)
            if not isinstance(row, dict):
                raise SubmissionError("Each nonblank line must be an object")
            case_id = row.get("case_id")
            if not isinstance(case_id, str) or case_id not in texts:
                raise SubmissionError("Unknown or invalid case_id")
            if case_id in predictions:
                raise SubmissionError("Duplicate case_id")
            spans = row.get("ai_spans")
            if not isinstance(spans, list) or len(spans) > MAX_SPANS:
                raise SubmissionError("ai_spans must be a list of at most 25 spans")
            source = texts[case_id]
            for span in spans:
                if not isinstance(span, dict):
                    raise SubmissionError("Each span must be an object")
                start, end = span.get("char_start"), span.get("char_end")
                if type(start) is not int or type(end) is not int:
                    raise SubmissionError("Span offsets must be integers, not booleans")
                if not 0 <= start < end <= len(source):
                    raise SubmissionError("Span offsets outside valid range")
                if span.get("text") != source[start:end]:
                    raise SubmissionError("Span text differs from the exact source substring")
            ordered = sorted(spans, key=lambda span: (span["char_start"], span["char_end"]))
            if any(left["char_end"] > right["char_start"]
                   for left, right in zip(ordered, ordered[1:])):
                raise SubmissionError("Overlapping spans")
            predictions[case_id] = ordered
        if set(predictions) != set(texts):
            raise SubmissionError("Include every held-out case exactly once")
        return predictions
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise SubmissionError(f"Malformed submission: {type(error).__name__}") from error


def divide(numerator, denominator):
    return numerator / denominator if denominator else 0.0


def f1(true_positive, false_positive, false_negative):
    return divide(2 * true_positive, 2 * true_positive + false_positive + false_negative)


def covered_characters(spans):
    return {position for span in spans
            for position in range(span["char_start"], span["char_end"])}


def tolerant_matches(gold, predicted):
    adjacency = []
    for target in gold:
        neighbors = []
        for index, candidate in enumerate(predicted):
            shared = len(target & candidate)
            if divide(shared, len(target)) >= 0.5 and divide(shared, len(candidate)) >= 0.5:
                neighbors.append(index)
        adjacency.append(neighbors)
    assigned = {}

    def augment(gold_index, visited):
        for predicted_index in adjacency[gold_index]:
            if predicted_index in visited:
                continue
            visited.add(predicted_index)
            if predicted_index not in assigned or augment(assigned[predicted_index], visited):
                assigned[predicted_index] = gold_index
                return True
        return False

    return sum(augment(index, set()) for index in range(len(gold)))


def score_predictions(predictions, texts, grouped):
    exact_tp = exact_fp = exact_fn = 0
    ai_tp = ai_fp = ai_fn = 0
    human_tp = human_fp = human_fn = 0
    tolerant_tp = tolerant_fp = tolerant_fn = 0
    share_error = 0.0
    per_case = []
    for case_id, source in texts.items():
        gold = grouped[case_id]
        predicted = predictions[case_id]
        expected_pairs = {(span["char_start"], span["char_end"]) for span in gold}
        actual_pairs = {(span["char_start"], span["char_end"]) for span in predicted}
        exact_tp += len(expected_pairs & actual_pairs)
        exact_fp += len(actual_pairs - expected_pairs)
        exact_fn += len(expected_pairs - actual_pairs)
        words = list(WORD_RE.finditer(source))
        word_characters = {position for word in words for position in range(word.start(), word.end())}
        expected_characters = covered_characters(gold) & word_characters
        actual_characters = covered_characters(predicted) & word_characters
        per_case.append({
            "case_id": case_id,
            "correct": actual_characters == expected_characters,
            "missing_ai_characters": len(expected_characters - actual_characters),
            "extra_ai_characters": len(actual_characters - expected_characters),
        })
        all_words = set(range(len(words)))
        gold_words = [set(range(span["word_token_start"], span["word_token_end"])) for span in gold]
        predicted_words = [
            {index for index, word in enumerate(words)
             if word.start() < span["char_end"] and word.end() > span["char_start"]}
            for span in predicted
        ]
        gold_ai = set().union(*gold_words)
        predicted_ai = set().union(*predicted_words)
        ai_tp += len(gold_ai & predicted_ai)
        ai_fp += len(predicted_ai - gold_ai)
        ai_fn += len(gold_ai - predicted_ai)
        gold_human, predicted_human = all_words - gold_ai, all_words - predicted_ai
        human_tp += len(gold_human & predicted_human)
        human_fp += len(predicted_human - gold_human)
        human_fn += len(gold_human - predicted_human)
        matched = tolerant_matches(gold_words, predicted_words)
        tolerant_tp += matched
        tolerant_fp += len(predicted_words) - matched
        tolerant_fn += len(gold_words) - matched
        share_error += abs(divide(len(predicted_ai), len(words)) - divide(len(gold_ai), len(words)))
    correct = sum(case["correct"] for case in per_case)
    return {
        "score": correct / len(texts),
        "details": {"submission_valid": True, "comparison": "exact_word_character_attribution",
                    "per_case": per_case},
        "stats": {
            "submission_valid": 1,
            "correct_documents": correct,
            "evaluated_documents": len(texts),
            "gold_passages": sum(len(groups) for groups in grouped.values()),
            "strict_passage_precision": divide(exact_tp, exact_tp + exact_fp),
            "strict_passage_recall": divide(exact_tp, exact_tp + exact_fn),
            "strict_passage_f1": f1(exact_tp, exact_fp, exact_fn),
            "ai_word_f1": f1(ai_tp, ai_fp, ai_fn),
            "human_word_f1": f1(human_tp, human_fp, human_fn),
            "tolerant_passage_f1": f1(tolerant_tp, tolerant_fp, tolerant_fn),
            "ai_share_mean_absolute_percentage_point_error": 100 * share_error / len(texts),
        },
    }


def evaluate_submission(path, texts, grouped):
    try:
        predictions = parse_submission(Path(path), texts)
    except SubmissionError as error:
        return {"score": 0.0, "details": {"submission_valid": False, "error": str(error)},
                "stats": {"submission_valid": 0, "correct_documents": 0, "evaluated_documents": len(texts)}}
    return score_predictions(predictions, texts, grouped)
