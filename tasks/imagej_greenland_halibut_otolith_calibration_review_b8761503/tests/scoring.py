import csv
import io
import json
import math
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile
import zlib


def read_ages(path, specimens):
    try:
        content = path.read_bytes().decode('utf-8-sig')
    except FileNotFoundError:
        return {}, {'file': 'missing'}
    except IsADirectoryError:
        return {}, {'file': 'not a regular CSV file'}
    except UnicodeDecodeError:
        return {}, {'file': 'not UTF-8'}
    rows = {}
    hits = dict.fromkeys(specimens, 0)
    notes = {}
    try:
        reader = csv.DictReader(io.StringIO(content, newline=''), strict=True)
        if reader.fieldnames is None or any(reader.fieldnames.count(field) != 1
                                           for field in ['specimen', 'age_years']):
            return {}, {'file': 'expected unique specimen,age_years headers'}
        for row in reader:
            sample = row.get('specimen', '')
            if sample not in hits:
                continue
            hits[sample] += 1
            years = (row.get('age_years') or '').strip()
            if not re.fullmatch(r'[0-9]+', years):
                notes[sample] = 'not a nonnegative integer row'
                continue
            significant = years.lstrip('0') or '0'
            rows[sample] = int(significant) if len(significant) <= 18 else 10 ** 18
    except csv.Error:
        return {}, {'file': 'malformed CSV'}
    for sample, count in hits.items():
        if count != 1:
            rows.pop(sample, None)
            notes[sample] = 'missing' if count == 0 else 'duplicate rows'
    return rows, notes


def read_native(path, specimens, jar, source):
    notes = {}
    points = {}
    with tempfile.TemporaryDirectory(prefix='otolith-native-') as scratch:
        files = []
        try:
            archive = zipfile.ZipFile(path)
        except FileNotFoundError:
            archive = None
            notes['file'] = 'missing'
        except IsADirectoryError:
            archive = None
            notes['file'] = 'not a regular ZIP file'
        except zipfile.BadZipFile:
            archive = None
            notes['file'] = 'not a readable ZIP'
        if archive is not None:
            with archive:
                matches = {sample: [] for sample in specimens}
                for member in archive.infolist():
                    basename = member.filename.rsplit('/', 1)[-1]
                    sample = basename[:-4] if basename.endswith('.roi') else ''
                    if sample in matches and not member.is_dir():
                        matches[sample].append(member)
                for sample, members in matches.items():
                    if len(members) != 1:
                        notes[sample] = 'missing' if not members else 'duplicate ROI basenames'
                        continue
                    try:
                        payload = archive.read(members[0])
                    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, zlib.error) as malformed:
                        notes[sample] = 'unreadable ZIP member: ' + str(malformed)
                        continue
                    destination = Path(scratch) / (sample + '.roi')
                    destination.write_bytes(payload)
                    files.append(str(destination))
        result = subprocess.run(
            ['java', '-Xmx768m', '-Djava.awt.headless=true', '-cp', str(jar),
             str(source), *files], capture_output=True, text=True, check=True, timeout=90)
        lines = result.stdout.splitlines()
        if not lines or not lines[0].startswith('IMAGEJ\t'):
            raise RuntimeError('Native ImageJ reader did not complete its toolchain probe')
        seen = set()
        for line in lines[1:]:
            filename, status, *coordinates = line.split('\t')
            sample = filename[:-4]
            if sample not in specimens or sample in seen:
                raise RuntimeError('Unexpected native decoder response: ' + filename)
            seen.add(sample)
            if status == 'POINT':
                points[sample] = [tuple(map(float, coordinate.split(','))) for coordinate in coordinates]
                notes[sample] = 'readable PointRoi' if coordinates else 'empty PointRoi'
            elif status in {'INVALID', 'NOT_POINT'}:
                notes[sample] = status
            else:
                raise RuntimeError('Unknown native decoder status: ' + status)
        if seen != {Path(filename).stem for filename in files}:
            raise RuntimeError('Incomplete native decoder response')
        return points, notes, lines[0]


def match_indices(points, windows):
    if not points or not windows:
        return {}
    import heapq

    count = len(windows)
    selected = set()
    for window in windows:
        options = ((abs(distance - window['distance']), index)
                   for index, distance in enumerate(points)
                   if abs(distance - window['distance']) <= window['tolerance'])
        selected.update(index for _, index in heapq.nsmallest(count, options))
    indices = sorted(selected)
    if not indices:
        return {}
    penalty = 1000000.0
    costs = []
    for window in windows:
        costs.append([abs(points[index] - window['distance'])
                      if abs(points[index] - window['distance']) <= window['tolerance']
                      else 2 * penalty for index in indices] + [penalty] * count)
    width = len(costs[0])
    row_potential = [0.0] * (count + 1)
    col_potential = [0.0] * (width + 1)
    owners = [0] * (width + 1)
    previous = [0] * (width + 1)
    for row_index in range(1, count + 1):
        owners[0] = row_index
        column = 0
        minimum = [math.inf] * (width + 1)
        used = [False] * (width + 1)
        while True:
            used[column] = True
            active = owners[column]
            delta = math.inf
            next_column = 0
            for candidate in range(1, width + 1):
                if used[candidate]:
                    continue
                reduced = costs[active - 1][candidate - 1] - row_potential[active] - col_potential[candidate]
                if reduced < minimum[candidate]:
                    minimum[candidate] = reduced
                    previous[candidate] = column
                if minimum[candidate] < delta:
                    delta = minimum[candidate]
                    next_column = candidate
            for candidate in range(width + 1):
                if used[candidate]:
                    row_potential[owners[candidate]] += delta
                    col_potential[candidate] -= delta
                else:
                    minimum[candidate] -= delta
            column = next_column
            if owners[column] == 0:
                break
        while column:
            previous_column = previous[column]
            owners[column] = owners[previous_column]
            column = previous_column
    return {indices[column - 1]: owners[column] - 1
            for column in range(1, len(indices) + 1)
            if owners[column] and costs[owners[column] - 1][column - 1] < penalty}


def annotate_one(reference, reported, native):
    lower, upper = reference['age_interval']
    error = None if reported is None else max(lower - reported, reported - upper, 0)
    age_credit = 1.0 if error == 0 else 0.5 if error == 1 else 0.0
    start_x, start_y, end_x, end_y = reference['axis']
    delta_x, delta_y = end_x - start_x, end_y - start_y
    width, height = reference['native_shape']
    length = math.hypot(delta_x, delta_y)
    valid = []
    off_axis = 0
    for coord_x, coord_y in native or []:
        local_x, local_y = coord_x - start_x, coord_y - start_y
        distance = (local_x * delta_x + local_y * delta_y) / length
        cross = abs(local_x * delta_y - local_y * delta_x) / length
        if (0 <= coord_x < width and 0 <= coord_y < height
                and -2 <= distance <= length + 2 and cross <= 8):
            valid.append(distance)
        else:
            off_axis += 1
    valid.sort()
    secure = match_indices(valid, reference['reference'])
    residual = [point for index, point in enumerate(valid) if index not in secure]
    neutral = match_indices(residual, reference['neutral'])
    return {'specimen': reference['specimen'], 'submitted_age': reported,
            'age_interval': [lower, upper], 'age_distance': error, 'age_credit': age_credit,
            'native_read': bool(native), 'point_count': len(native or []), 'off_axis': off_axis,
            'tp': len(secure), 'fp': len(residual) - len(neutral) + off_axis,
            'fn': len(reference['reference']) - len(secure), 'neutral': len(neutral),
            'positive_matches': secure, 'neutral_matches': neutral}


def score_content(references, ages, points):
    objects = [annotate_one(row, ages.get(row['specimen']), points.get(row['specimen']))
               for row in references]
    true_positive = sum(row['tp'] for row in objects)
    false_positive = sum(row['fp'] for row in objects)
    false_negative = sum(row['fn'] for row in objects)
    f1 = 2 * true_positive / (2 * true_positive + false_positive + false_negative) if true_positive else 0.0
    rewards = {'landmark_f1': f1,
               'age_agreement': sum(row['age_credit'] for row in objects) / len(objects),
               'native_rois': sum(row['native_read'] for row in objects) / len(objects)}
    rewards['overall'] = (70 * f1 + 20 * rewards['age_agreement'] + 10 * rewards['native_rois']) / 100
    return {'rewards': rewards, 'tp': true_positive, 'fp': false_positive, 'fn': false_negative,
            'neutral': sum(row['neutral'] for row in objects), 'per_specimen': objects}


def evaluate(output, reference_path, jar, source):
    references = json.loads(reference_path.read_text())
    if len(references) != 16 or sum(len(row['reference']) for row in references) != 99:
        raise ValueError('Evaluator reference inventory is damaged')
    specimens = [row['specimen'] for row in references]
    ages, age_notes = read_ages(output / 'ages.csv', specimens)
    points, native_notes, version = read_native(output / 'winter_zones.zip', specimens, jar, source)
    result = score_content(references, ages, points)
    result.update(age_notes=age_notes, native_notes=native_notes, imagej=version)
    return result
