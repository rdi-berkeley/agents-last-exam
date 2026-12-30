import csv
from collections import Counter
from decimal import Decimal, InvalidOperation
import io
from pathlib import Path
import re
import stat


MAX_BYTES = 1_048_576
EXPECTED_IDS = tuple(f'MOF_{index:03d}' for index in range(1, 101))
REQUIRED_COLUMNS = {'mof_id', 'water_stability_class', 'rationale'}


def read_reference(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as handle:
        rows = list(csv.DictReader(handle))
    reference = {row['mof_id']: int(row['burtch']) for row in rows}
    if len(rows) != 100 or set(reference) != set(EXPECTED_IDS):
        raise ValueError('Private reference must contain each expected ID exactly once')
    if any(value not in (1, 2, 3, 4) for value in reference.values()):
        raise ValueError('Private reference contains an invalid class')
    return reference


def parse_class(token):
    token = token.strip()
    if re.fullmatch(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?', token) is None:
        return None
    try:
        number = Decimal(token)
    except InvalidOperation:
        return None
    if number.is_finite() and number in (1, 2, 3, 4):
        return int(number)
    return None


def summarize(reference, predictions, errors, row_count, counts, long_ids, unknown, bad_shape_ids):
    cases = []
    confusion = Counter()
    per_class = {str(value): {'correct': 0, 'total': 0} for value in range(1, 5)}
    correct = 0
    compliant_correct = 0
    within_one = 0
    for mof_id in EXPECTED_IDS:
        truth = reference[mof_id]
        prediction = predictions.get(mof_id) if counts[mof_id] == 1 else None
        hit = prediction == truth
        delivery_compliant = prediction is not None and mof_id not in long_ids and mof_id not in bad_shape_ids
        correct += hit
        compliant_correct += hit and delivery_compliant
        within_one += prediction is not None and abs(prediction - truth) <= 1
        per_class[str(truth)]['correct'] += hit
        per_class[str(truth)]['total'] += 1
        confusion[f'{truth}->{prediction}'] += 1
        cases.append({
            'mof_id': mof_id, 'reference': truth, 'prediction': prediction,
            'correct': hit, 'delivery_compliant': delivery_compliant,
        })
    missing_or_invalid = [case['mof_id'] for case in cases if case['prediction'] is None]
    duplicates = [mof_id for mof_id in EXPECTED_IDS if counts[mof_id] > 1]
    if row_count != 100:
        errors.append(f'Expected 100 data rows; received {row_count}')
    if missing_or_invalid:
        errors.append('Missing, duplicate, or invalid predictions')
    if unknown:
        errors.append('Unexpected IDs were submitted')
    if long_ids:
        errors.append('Some rationales exceed 30 words')
    return {
        'accuracy': correct / 100,
        'delivery_adjusted_accuracy': compliant_correct / max(100, row_count),
        'compliant_correct_count': compliant_correct,
        'delivery_denominator': max(100, row_count),
        'within_one': within_one / 100,
        'complete_valid_submission': not errors,
        'row_count': row_count,
        'errors': errors,
        'missing_or_invalid_ids': missing_or_invalid,
        'duplicate_ids': duplicates,
        'long_rationale_ids': sorted(long_ids),
        'bad_shape_ids': sorted(bad_shape_ids),
        'unexpected_id_examples': sorted(unknown),
        'per_class': per_class,
        'confusion': dict(sorted(confusion.items())),
        'cases': cases,
    }


def evaluate(path, reference):
    path = Path(path)
    counts = Counter()
    predictions = {}
    errors = []
    long_ids = set()
    bad_shape_ids = set()
    unknown = set()
    row_count = 0

    def failure(message):
        return summarize(reference, {}, [message], 0, Counter(), set(), set(), set())

    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return failure('Prediction CSV is missing')
    except OSError as exc:
        exc.add_note(f'While inspecting prediction CSV metadata: {path}')
        raise
    if not stat.S_ISREG(metadata.st_mode):
        return failure('Prediction path must be a regular file, not a symbolic link')
    if metadata.st_size > MAX_BYTES:
        return failure('Prediction CSV exceeds the 1 MiB limit')
    try:
        with path.open('rb') as handle:
            payload = handle.read(MAX_BYTES + 1)
    except OSError as exc:
        exc.add_note(f'While opening, reading, or closing prediction CSV: {path}')
        raise
    if len(payload) > MAX_BYTES:
        return failure('Prediction CSV exceeds the 1 MiB limit')
    try:
        text = payload.decode('utf-8-sig')
        csv.field_size_limit(MAX_BYTES)
        reader = csv.reader(io.StringIO(text, newline=''), strict=True)
        header = [value.strip() for value in next(reader, [])]
        if not REQUIRED_COLUMNS.issubset(header) or len(header) != len(set(header)):
            return failure('CSV must have unique column names including all required columns')
        positions = {name: header.index(name) for name in REQUIRED_COLUMNS}
        for row in reader:
            if not row:
                continue
            row_count += 1
            if len(row) > len(header) and 'Rows contain unheaded fields' not in errors:
                errors.append('Rows contain unheaded fields')
            values = {name: row[index] if index < len(row) else '' for name, index in positions.items()}
            mof_id = values['mof_id'].strip()
            if mof_id not in reference:
                if len(unknown) < 10:
                    unknown.add(mof_id[:160])
                continue
            counts[mof_id] += 1
            if len(row) > len(header):
                bad_shape_ids.add(mof_id)
            if counts[mof_id] == 1:
                prediction = parse_class(values['water_stability_class'])
                if prediction is not None:
                    predictions[mof_id] = prediction
            if len(values['rationale'].split()) > 30:
                long_ids.add(mof_id)
    except (UnicodeError, csv.Error) as exc:
        return failure(f'Prediction CSV cannot be parsed: {type(exc).__name__}')
    return summarize(reference, predictions, errors, row_count, counts, long_ids, unknown, bad_shape_ids)
