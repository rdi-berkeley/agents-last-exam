import json
import subprocess
import sys
import time
from pathlib import Path

from ale_verify import CheckResult, Verification

from scoring import score_geometry, score_native


def imagej_inspect(public, submitted, source, native):
    expected = [f"{item['plate']}_{suffix}" for item in native
                for kind, suffix in [('rgb', 'rgb.tif'), ('alpha', 'alpha.tif'), ('preview', 'preview.png')]
                if item[kind]]
    command = [
        'java', '-Xmx2g', '-Djava.awt.headless=true', '-cp', str(public / 'tools/ij.jar'),
        str(source), str(submitted), str(public / 'inputs/plate_01/S01A_outer.png'),
        *expected,
    ]
    result = subprocess.run(command, text=True, capture_output=True, timeout=150, check=True)
    records = {}
    for line in result.stdout.splitlines():
        fields = line.split('\t')
        if fields[0] != 'ALE_NATIVE':
            continue
        name = fields[1]
        if fields[2] == 'unreadable':
            records[name] = None
        else:
            records[name] = {
                'depth': int(fields[2]), 'width': int(fields[3]), 'height': int(fields[4]),
                'slices': int(fields[5]), 'labels': fields[6].split(','),
            }
    if set(records) != set(expected):
        raise RuntimeError(f'Incomplete ImageJ inspection: {result.stdout}\n{result.stderr}')
    return records


def apply_native_reopening(native, inputs, reopened):
    for status in native:
        plate = status['plate']
        labels = list(inputs[plate])
        for kind, suffix, depth in [('rgb', 'rgb.tif', 24), ('alpha', 'alpha.tif', 8),
                                    ('preview', 'preview.png', None)]:
            item = reopened.get(f'{plate}_{suffix}')
            valid = item is not None
            if valid and depth is not None:
                valid = (item['depth'] == depth and item['slices'] == len(labels)
                         and item['labels'] == labels)
            if valid and status.get('shared_canvas_alignment') and status[kind]:
                alignment = status['shared_canvas_alignment']
                valid = item['width'] == alignment['width'] and item['height'] == alignment['height']
            status[kind] = bool(status[kind] and valid)
        status['imagej'] = {kind: reopened.get(f'{plate}_{suffix}') for kind, suffix in
                            [('rgb', 'rgb.tif'), ('alpha', 'alpha.tif'), ('preview', 'preview.png')]}
    return native


def main():
    started = time.monotonic()
    public = Path('/home/user/case')
    submitted = Path('/home/user/output')
    stage = Path(__file__).resolve().parent
    sys.path.insert(0, str(public))
    reference = json.loads((stage / 'assets/expert/reference.json').read_text())
    if len(reference) != 13:
        raise ValueError('Protected physical-join reference is incomplete')
    inputs, layouts, geometry = score_geometry(public, reference, submitted)
    if sum(map(len, inputs.values())) != 12:
        raise ValueError('Public source photographs are incomplete')
    native = score_native(inputs, layouts, submitted)
    reopened = imagej_inspect(public, submitted, stage / 'InspectNative.java', native)
    apply_native_reopening(native, inputs, reopened)
    hits = sum(item['accepted'] for item in geometry)
    files = sum(int(item[kind]) for item in native for kind in ('rgb', 'alpha', 'preview'))
    verification = Verification()
    verification.check('physical_joins', CheckResult(hits / 13,
        diagnostic=f'{hits}/13 physical joins meet an admissible pose: 50 px, 10 degrees, IoU >= 0.70.',
        raw_value=geometry), weight=90)
    verification.check('native_delivery', CheckResult(files / 9,
        diagnostic=f'{files}/9 native outputs preserve the CSV layout, source pixels, labels and common grid.',
        raw_value=native), weight=10)
    verification.stat('elapsed_seconds', time.monotonic() - started)
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
