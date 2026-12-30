import csv
import json
import math
from itertools import islice
from pathlib import Path
import sqlite3
import sys
import tempfile

from dependencies import candidate_file


ABS_TOL = 1e-6
REL_TOL = 1e-9
MAX_DIFFERENCES = 6


class CandidateFormatError(ValueError):
    pass


def number(value):
    if isinstance(value, (bool, dict, list)) or value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def semantic_equal(first, second):
    if isinstance(first, dict) and isinstance(second, dict):
        return first.keys() == second.keys() and all(semantic_equal(first[key], second[key]) for key in first)
    if isinstance(first, list) and isinstance(second, list):
        return len(first) == len(second) and all(semantic_equal(left, right) for left, right in zip(first, second))
    if isinstance(first, bool) or isinstance(second, bool):
        return first == second
    left, right = number(first), number(second)
    if left is not None and right is not None:
        return math.isclose(left, right, abs_tol=ABS_TOL, rel_tol=REL_TOL)
    return first == second


def clipped(text, maximum=240):
    raw = text.encode('utf-8', errors='replace')
    return text if len(raw) <= maximum else raw[:maximum].decode('utf-8', errors='ignore') + ' [excerpt]'


def excerpt(value):
    if isinstance(value, str):
        return clipped(value)
    if isinstance(value, dict):
        return {'object_keys': [clipped(key, 60) for key in islice(value, 3)], 'key_count': len(value)}
    if isinstance(value, list):
        return {'array_length': len(value), 'first_values': [clipped(item, 60) if isinstance(item, str) else
                {'type': type(item).__name__, 'length': len(item)} if isinstance(item, (dict, list)) else excerpt(item) for item in value[:3]]}
    if isinstance(value, int) and value.bit_length() > 512:
        return {'large_integer_bits': value.bit_length(), 'sign': -1 if value < 0 else 1}
    return value


def difference(location, first, second):
    result = {'location': clipped(location[-600:]), 'original': excerpt(first), 'rebuilt': excerpt(second)}
    if isinstance(first, str) and isinstance(second, str) and first != second:
        offset = next((index for index, pair in enumerate(zip(first, second)) if pair[0] != pair[1]), min(len(first), len(second)))
        result.update(character_offset=offset, original=clipped(first[max(0, offset - 40):offset + 160], 320),
                      rebuilt=clipped(second[max(0, offset - 40):offset + 160], 320))
    return result


def json_differences(first, second):
    pending = [('$', first, second)]
    samples = []
    count = 0
    while pending:
        location, left, right = pending.pop()
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(left.keys() | right.keys()):
                child = location + '/' + str(key).replace('~', '~0').replace('/', '~1')
                if key not in left or key not in right:
                    count += 1
                    if len(samples) < MAX_DIFFERENCES:
                        samples.append(difference(child, left.get(key, {'missing_key': True}), right.get(key, {'missing_key': True})))
                else:
                    pending.append((child, left[key], right[key]))
        elif isinstance(left, list) and isinstance(right, list):
            if len(left) != len(right):
                count += 1
                if len(samples) < MAX_DIFFERENCES:
                    samples.append(difference(location + '/length', len(left), len(right)))
            pending.extend((location + '/' + str(index), pair[0], pair[1]) for index, pair in enumerate(zip(left, right)))
        elif not semantic_equal(left, right):
            count += 1
            if len(samples) < MAX_DIFFERENCES:
                samples.append(difference(location, left, right))
    return {'equal': count == 0, 'difference_count': count, 'differences': samples}


def parse_error(error):
    result = {'type': type(error).__name__, 'message': clipped(str(error))}
    if isinstance(error, json.JSONDecodeError):
        result.update(line=error.lineno, column=error.colno, character_offset=error.pos,
                      excerpt=clipped(error.doc[max(0, error.pos - 40):error.pos + 120]))
    return result


def compare_json(first, second, scratch):
    values = []
    errors = {}
    for side, path in (('original', first), ('rebuilt', second)):
        try:
            with path.open(encoding='utf-8-sig') as handle:
                values.append(json.load(handle))
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            errors[side] = parse_error(error)
    if errors:
        return {'equal': False, 'comparison_complete': False, 'parse_issues': errors}
    return {'comparison_complete': True, 'method': 'complete JSON structure; ordered arrays; numeric tolerance',
            **json_differences(*values)}


def row_keys(row):
    numeric = {key: number(value) for key, value in row.items()}
    signature = json.dumps([(key, ['number'] if numeric[key] is not None else ['text', row[key]])
                            for key in sorted(row)], ensure_ascii=False, separators=(',', ':'))
    pivot = next((numeric[key] for key in sorted(row) if numeric[key] is not None), 0.0)
    exact = json.dumps({key: numeric[key] if numeric[key] is not None else value for key, value in row.items()},
                       sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return signature, pivot, exact


def load_csv(database, table, path):
    database.execute(f'CREATE TABLE {table} (id INTEGER PRIMARY KEY, signature TEXT, pivot REAL, exact TEXT, payload TEXT, partner INTEGER)')
    count = 0
    with path.open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle, strict=True)
        headers = reader.fieldnames or []
        if any(not name for name in headers) or len(set(headers)) != len(headers):
            raise CandidateFormatError('CSV headers must be nonempty and unique')
        try:
            for count, row in enumerate(reader, 1):
                if None in row or any(value is None for value in row.values()):
                    raise CandidateFormatError(f'CSV record {count + 1} has a different field count from its header')
                signature, pivot, exact = row_keys(row)
                database.execute(f'INSERT INTO {table} VALUES (?, ?, ?, ?, ?, NULL)',
                                 (count, signature, pivot, exact, json.dumps(row, ensure_ascii=False, separators=(',', ':'))))
        except csv.Error as error:
            raise CandidateFormatError(f'CSV physical line {reader.line_num}: {error}') from error
    database.execute(f'CREATE INDEX {table}_range ON {table} (signature, pivot)')
    database.execute(f'CREATE INDEX {table}_exact ON {table} (exact, partner)')
    database.execute(f'CREATE INDEX {table}_free_range ON {table} (signature, partner, pivot)')
    database.commit()
    return headers, count


def candidate_rows(database, signature, lower, upper):
    yield from database.execute('SELECT id, payload, partner FROM rebuilt WHERE signature=? AND partner IS NULL AND pivot BETWEEN ? AND ? ORDER BY pivot, id',
                                (signature, lower, upper))
    yield from database.execute('SELECT id, payload, partner FROM rebuilt WHERE signature=? AND partner IS NOT NULL AND pivot BETWEEN ? AND ? ORDER BY id',
                                (signature, lower, upper))


def augment_match(database, original_id):
    pending = [original_id]
    parents = {original_id: None}
    visited = set()
    for current in pending:
        signature, pivot, payload = database.execute('SELECT signature, pivot, payload FROM original WHERE id=?', (current,)).fetchone()
        row = json.loads(payload)
        radius = (ABS_TOL + abs(pivot) * REL_TOL) / (1 - REL_TOL)
        lower = math.nextafter(pivot - radius, -math.inf)
        upper = math.nextafter(pivot + radius, math.inf)
        candidates = candidate_rows(database, signature, lower, upper)
        for rebuilt_id, rebuilt_payload, partner in candidates:
            if rebuilt_id in visited or not semantic_equal(row, json.loads(rebuilt_payload)):
                continue
            visited.add(rebuilt_id)
            if partner is None:
                while True:
                    database.execute('UPDATE original SET partner=? WHERE id=?', (rebuilt_id, current))
                    database.execute('UPDATE rebuilt SET partner=? WHERE id=?', (current, rebuilt_id))
                    if parents[current] is None:
                        return True
                    current, rebuilt_id = parents[current]
            if partner not in parents:
                parents[partner] = (current, rebuilt_id)
                pending.append(partner)
    return False


def csv_mismatch(database, original_id):
    signature, payload = database.execute('SELECT signature, payload FROM original WHERE id=?', (original_id,)).fetchone()
    row = json.loads(payload)
    candidates = database.execute('SELECT id, payload FROM rebuilt WHERE signature=? ORDER BY partner IS NOT NULL, id LIMIT 2', (signature,)).fetchall()
    if not candidates:
        candidates = database.execute('SELECT id, payload FROM rebuilt ORDER BY partner IS NOT NULL, id LIMIT 2').fetchall()
    paired = []
    for rebuilt_id, rebuilt_payload in candidates:
        details = json_differences(row, json.loads(rebuilt_payload))
        paired.append({'rebuilt_csv_record': rebuilt_id + 1, **details})
    return {'original_csv_record': original_id + 1, 'reason': 'No one-to-one row match within tolerance, including duplicate multiplicity.',
            'candidate_pairs': paired, 'original_row_summary': excerpt(row)}


def compare_csv(first, second, scratch):
    errors = {}
    metadata = {}
    with tempfile.TemporaryDirectory(prefix='csv-', dir=scratch) as work:
        database = sqlite3.connect(str(Path(work) / 'rows.sqlite'))
        try:
            database.execute('PRAGMA cache_size=-8192')
            database.execute('PRAGMA temp_store=MEMORY')
            database.execute('PRAGMA journal_mode=OFF')
            for side, path in (('original', first), ('rebuilt', second)):
                try:
                    metadata[side] = load_csv(database, side, path)
                except (CandidateFormatError, csv.Error, UnicodeDecodeError) as error:
                    errors[side] = parse_error(error)
            if errors:
                return {'equal': False, 'comparison_complete': False, 'parse_issues': errors}
            left_headers, left_count = metadata['original']
            right_headers, right_count = metadata['rebuilt']
            result = {'comparison_complete': True, 'equal': True, 'row_counts': [left_count, right_count],
                      'method': 'complete disk-backed CSV multiset; row/column order free; numeric tolerance; duplicate multiplicity', 'differences': []}
            if set(left_headers) != set(right_headers):
                result.update(equal=False, differences=[difference('CSV unmatched headers', sorted(set(left_headers) - set(right_headers)),
                                                                  sorted(set(right_headers) - set(left_headers)))])
            elif left_count != right_count:
                result.update(equal=False, differences=[difference('CSV record count', left_count, right_count)])
            else:
                for original_id, exact in database.execute('SELECT id, exact FROM original ORDER BY id'):
                    match = database.execute('SELECT id FROM rebuilt WHERE exact=? AND partner IS NULL ORDER BY id LIMIT 1', (exact,)).fetchone()
                    if match is not None:
                        database.execute('UPDATE original SET partner=? WHERE id=?', (match[0], original_id))
                        database.execute('UPDATE rebuilt SET partner=? WHERE id=?', (original_id, match[0]))
                    elif not augment_match(database, original_id):
                        result.update(equal=False, differences=[csv_mismatch(database, original_id)])
                        break
            return result
        finally:
            database.close()


def compare_text(first, second, scratch):
    samples = []
    errors = {}
    counts = [0, 0]
    differing_chunks = 0
    with first.open(encoding='utf-8-sig') as left, second.open(encoding='utf-8-sig') as right:
        while True:
            chunks = []
            for side, handle in (('original', left), ('rebuilt', right)):
                try:
                    chunks.append(handle.read(65536))
                except UnicodeDecodeError as error:
                    errors[side] = parse_error(error)
                    chunks.append('')
            if errors:
                return {'equal': False, 'comparison_complete': False, 'parse_issues': errors}
            if not any(chunks):
                break
            if chunks[0] != chunks[1]:
                differing_chunks += 1
                if len(samples) < MAX_DIFFERENCES:
                    samples.append(difference(f'text chunk at character {counts[0]} / {counts[1]}', *chunks))
            counts = [count + len(chunk) for count, chunk in zip(counts, chunks)]
    return {'comparison_complete': True, 'equal': differing_chunks == 0,
            'method': 'complete streamed UTF-8 text; wording differences require semantic Judge review',
            'character_counts': counts, 'differing_chunks': differing_chunks, 'differences': samples}


def compare_files(first, second, scratch):
    present = [candidate_file(first), candidate_file(second)]
    if not all(present):
        return {'both_present': False, 'present': present, 'comparison_complete': False, 'equal': False}
    method = {'.json': compare_json, '.csv': compare_csv}.get(first.suffix, compare_text)
    return {'both_present': True, 'bytes': [first.stat().st_size, second.stat().st_size],
            **method(first, second, scratch)}


def main():
    csv.field_size_limit(sys.maxsize)
    sys.set_int_max_str_digits(0)
    request = json.load(sys.stdin)
    original, rebuilt, scratch = map(Path, (request['original'], request['rebuilt'], request['scratch']))
    result = {name: compare_files(original / name, rebuilt / name, scratch) for name in request['names']}
    json.dump(result, sys.stdout, ensure_ascii=False)


if __name__ == '__main__':
    main()
