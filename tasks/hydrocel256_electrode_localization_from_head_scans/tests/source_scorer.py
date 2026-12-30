"""Score electrodes.csv against withheld photogrammetry positions, exactly as the dossier README states. NumPy only."""
import csv
import json
import math
import sys
from pathlib import Path
import numpy as np

N_EL, WITHIN_M, PASS_FRACTION = 256, 0.005, 0.55


def umeyama(src, dst):
    ms, md = src.mean(axis=0), dst.mean(axis=0)
    xs, xd = src - ms, dst - md
    u, sv, vt = np.linalg.svd(xd.T @ xs / len(src))
    d = np.eye(3)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        d[2, 2] = -1
    r = u @ d @ vt
    s = np.trace(np.diag(sv) @ d) / ((xs ** 2).sum() / len(src))
    return s, r, md - s * r @ ms


def score_participant(pred, truth):
    ok = np.all(np.isfinite(truth), axis=1)
    s, r, t = umeyama(pred[ok], truth[ok])
    err = np.linalg.norm((s * (r @ pred[ok].T)).T + t - truth[ok], axis=1)
    frac = float(np.mean(err <= WITHIN_M))
    return {'fraction_within_5mm': frac, 'median_error_mm': float(np.median(err) * 1000), 'scale': float(s),
            'measured_electrodes': int(ok.sum()), 'passed': bool(frac >= PASS_FRACTION)}


def score_file(csv_path, truth):
    rows = {p: {} for p in truth}
    bad, unknown, error = set(), set(), None
    try:
        with open(csv_path, newline='') as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames is None or not {'participant', 'electrode', 'x', 'y', 'z'} <= set(reader.fieldnames):
                raise ValueError('required columns participant,electrode,x,y,z missing')
            for row in reader:
                p = row['participant']
                if p not in rows:
                    unknown.add(p)
                    continue
                try:
                    e = int(row['electrode'])
                    xyz = [float(row[c]) for c in 'xyz']
                    if not 1 <= e <= N_EL or not all(math.isfinite(v) for v in xyz) or e in rows[p]:
                        raise ValueError
                    rows[p][e] = xyz
                except (TypeError, ValueError):
                    bad.add(p)
    except (OSError, ValueError, csv.Error) as exc:
        error = str(exc)
    per = {}
    for p, t in truth.items():
        if error or p in bad or len(rows[p]) != N_EL:
            per[p] = {'passed': False, 'note': error or ('invalid or duplicated row' if p in bad else f'{len(rows[p])} electrodes reported')}
        else:
            pred = np.array([rows[p][e] for e in range(1, N_EL + 1)], float)
            per[p] = score_participant(pred, np.asarray(t, float))
    passed = sum(v['passed'] for v in per.values())
    return {'task_score': 1.0 if passed == len(truth) else 0.0, 'participants_passed': passed, 'participants': len(truth),
            'file_error': error, 'unknown_participants': sorted(unknown), 'per_participant': per}


if __name__ == '__main__':
    truth = {k: np.array(v, float) for k, v in json.loads(Path(sys.argv[2]).read_text()).items()}
    result = score_file(sys.argv[1], truth)
    Path(sys.argv[3]).write_text(json.dumps(result, indent=2))
    print(json.dumps({k: v for k, v in result.items() if k != 'per_participant'}))
