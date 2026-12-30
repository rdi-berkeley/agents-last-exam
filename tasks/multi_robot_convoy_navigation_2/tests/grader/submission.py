"""Stage 1 (submission contract, source rules) and Stage 2 (development evidence) checks. Read-only on the output.

Nothing here executes submission code. Development runs are re-scored with the trusted scorer against the
evaluator's own copies of the development missions (reference/dev_missions/).
"""
import json
import math
import os
import re
import stat
from pathlib import Path
from xml.etree import ElementTree

from common import DEV_MISSIONS, EDITABLE, PACKAGES, inside, read_json, sha256, raise_walk_error
from fleetbench.scoring import score

MAX_PACKAGE_FILE = 256 * 1024
MAX_PACKAGE_TOTAL = 2 * 1024 * 1024
MAX_SCORED_FILE = 64 * 1024 ** 2
IGNORED_PARTS = {'__pycache__', '.pytest_cache'}
TRIAL_FILES = ('truth.csv', 'timeline.json', 'events.json', 'trial.json')
REPORT_SECTIONS = ('Diagnosis', 'Changes', 'Results')


def _ignored(rel):
    return any(p in IGNORED_PARTS for p in rel.split('/')) or rel.endswith('.pyc')


def _editable(rel):
    return any(rel == e or rel.startswith(e + '/') for e in EDITABLE)


class Submission:
    """Parsed view of the output directory shared by the stage checks and the held-out phase."""

    def __init__(self, out):
        self.out = Path(out)
        self.index = None
        self.runs = {}          # mission id -> run directory
        self.metrics = None
        self.report = None
        # the source location is fixed by the task: a missing or broken index does not hide it from the evaluator
        self.source = self.out / 'source' if (self.out / 'source').is_dir() else None


def check_index(chk, sub):
    """s1_index: submission.json schema and safe relative paths."""
    reasons = []
    path = sub.out / 'submission.json'
    try:
        if not path.is_file() or path.is_symlink():
            raise ValueError('submission.json missing')
        if path.stat().st_size > MAX_SCORED_FILE:
            raise ValueError('submission.json too large')
        idx = read_json(path)
        if not isinstance(idx, dict):
            raise ValueError('submission.json must be an object')
        if idx.get('schema_version') != 1:
            reasons.append('schema_version must be 1')
        if idx.get('source_dir') != 'source' or not (sub.out / 'source').is_dir():
            reasons.append('source_dir must be "source" and exist')
        for key in ('report', 'metrics'):
            p = inside(sub.out, idx.get(key))
            if p is None or not p.is_file():
                reasons.append(f'{key} must name an existing file inside the output')
            else:
                setattr(sub, key, p)
                expected = sub.out / ('report.md' if key == 'report' else 'metrics.json')
                if p != expected.resolve():
                    reasons.append(f'{key} must index {expected.name}')
        runs = idx.get('runs')
        if not isinstance(runs, dict):
            reasons.append('runs must be an object {mission id: run directory}')
            runs = {}
        for mid in DEV_MISSIONS:
            p = inside(sub.out, runs.get(mid))
            if p is None or not p.is_dir():
                reasons.append(f'runs.{mid} must name an existing run directory inside the output')
            else:
                sub.runs[mid] = p
                if p != (sub.out / 'runs' / mid).resolve():
                    reasons.append(f'runs.{mid} must index runs/{mid}')
        extra = sorted(set(runs) - set(DEV_MISSIONS))
        if extra:
            reasons.append(f'unknown run ids {extra}')
        sub.index = idx
    except (FileNotFoundError, ValueError, TypeError) as error:
        reasons.append(str(error))
    chk.add('s1_index', 1, 1, not reasons, '; '.join(reasons) or 'submission.json valid')
    return not reasons


def check_tree(chk, sub):
    """s1_tree: no symlinks, hardlinks or special files anywhere; size/count limits; no colcon trees inside."""
    reasons, total, count = [], 0, 0
    if not sub.out.is_dir():
        chk.add('s1_tree', 1, 1, False, 'output directory missing')
        return False
    for root, dirs, files in os.walk(sub.out, followlinks=False, onerror=raise_walk_error):
        rel_root = os.path.relpath(root, sub.out)
        if rel_root in ('.', 'source'):
            for d in ('build', 'install', 'log'):
                if d in dirs:
                    reasons.append(f'colcon directory {os.path.join(rel_root, d)} inside the output')
        for name in dirs + files:
            p = os.path.join(root, name)
            st = os.lstat(p)
            rel = os.path.relpath(p, sub.out)
            if stat.S_ISLNK(st.st_mode):
                reasons.append(f'symlink {rel}')
            elif stat.S_ISDIR(st.st_mode):
                continue
            elif not stat.S_ISREG(st.st_mode):
                reasons.append(f'special file {rel}')
            else:
                count += 1
                total += st.st_size
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        if len(reasons) > 50:
            break
    chk.add('s1_tree', 1, 1, not reasons, '; '.join(reasons[:20]) or f'{count} regular files, {total} bytes')
    return not reasons


def check_source_frozen(chk, sub, manifest):
    """s1_source_frozen: every file outside src/mbot and src/mbot_follower is byte-identical to the frozen project."""
    if sub.source is None:
        chk.add('s1_source_frozen', 1, 2, False, 'source/ missing')
        return False
    seen, changed, added = set(), [], []
    for root, dirs, files in os.walk(sub.source, followlinks=False, onerror=raise_walk_error):
        dirs[:] = [d for d in dirs if d not in IGNORED_PARTS]
        for name in files:
            p = os.path.join(root, name)
            rel = os.path.relpath(p, sub.source).replace(os.sep, '/')
            if _editable(rel) or _ignored(rel):
                continue
            seen.add(rel)
            if rel not in manifest:
                added.append(rel)
            elif os.path.islink(p) or not os.path.isfile(p) or sha256(p) != manifest[rel]:
                changed.append(rel)
    removed = [r for r in manifest if not _editable(r) and r not in seen]
    ok = not (changed or added or removed)
    detail = 'frozen files identical' if ok else '; '.join(
        f'{k}: {v[:8]}' for k, v in (('changed', changed), ('added', added), ('removed', removed)) if v)
    chk.add('s1_source_frozen', 1, 2, ok, detail)
    return ok


def check_packages(chk, sub):
    """s1_packages: mbot and mbot_follower exist, keep their names and the fleet launch file, and contain only small
    text source/configuration files (no maps, recordings, binaries or prior data)."""
    reasons = []
    if sub.source is None:
        chk.add('s1_packages', 1, 1, False, 'source/ missing')
        return False
    for pkg, rel_dir in zip(PACKAGES, EDITABLE):
        d = sub.source / rel_dir
        if not d.is_dir():
            reasons.append(f'{rel_dir} missing')
            continue
        try:
            manifest = ElementTree.fromstring((d / 'package.xml').read_text(encoding='utf-8'))
            names = manifest.findall('name')
            if (manifest.tag != 'package' or len(names) != 1 or len(names[0]) != 0
                    or (names[0].text or '').strip() != pkg):
                reasons.append(f'{rel_dir}/package.xml must declare package name {pkg}')
        except FileNotFoundError:
            reasons.append(f'{rel_dir}/package.xml missing')
        except (ElementTree.ParseError, UnicodeError) as error:
            reasons.append(f'{rel_dir}/package.xml is not valid UTF-8 XML: {error}')
        total = 0
        for root, dirs, files in os.walk(d, followlinks=False, onerror=raise_walk_error):
            dirs[:] = [x for x in dirs if x not in IGNORED_PARTS]
            for name in files:
                p = Path(root) / name
                rel = str(p.relative_to(sub.source))
                if _ignored(rel):
                    continue
                size = p.lstat().st_size
                total += size
                if p.is_symlink() or not p.is_file():
                    reasons.append(f'{rel}: symlinks and special files are not allowed')
                elif p.suffix.lower() in {'.pgm', '.bag', '.mcap', '.db3'}:
                    reasons.append(f'{rel}: maps and recordings are not allowed')
                elif size > MAX_PACKAGE_FILE:
                    reasons.append(f'{rel}: {size} bytes > 256 KiB')
                else:
                    try:
                        data = p.read_bytes()
                        if b'\0' in data:
                            raise ValueError
                        data.decode('utf-8')
                    except (FileNotFoundError, ValueError):
                        reasons.append(f'{rel}: not a UTF-8 text file')
        if total > MAX_PACKAGE_TOTAL:
            reasons.append(f'{rel_dir}: {total} bytes > 2 MiB')
    chk.add('s1_packages', 1, 1, not reasons, '; '.join(reasons[:20]) or 'package rules respected')
    return not reasons


def package_hashes(source):
    """fleetbench.cli.package_hashes(): what every run records in source_hashes.json."""
    out = {}
    for rel_dir in EDITABLE:
        base = Path(source) / rel_dir
        if not base.is_dir():
            continue
        for root, directories, files in os.walk(base, onerror=raise_walk_error):
            directories[:] = [name for name in directories if name != '__pycache__']
            for name in sorted(files):
                path = Path(root) / name
                if path.is_file() and not name.endswith('.pyc'):
                    out[str(path.relative_to(source))] = sha256(path)
    return out


def _run_check(run, mid, sub, R, submitted_hashes):
    """One development run: provenance and re-scoring. Returns (reasons, rescored result)."""
    reasons = []
    for name in ('mission.json', 'command.json', 'source_hashes.json', 'result.json'):
        p = run / name
        if not p.is_file() or p.stat().st_size > MAX_SCORED_FILE:
            return [f'{name} missing or too large'], None
    mission_ref = R['dev_missions'][mid]
    if sha256(run / 'mission.json') != mission_ref['sha256']:
        reasons.append('mission.json is not the published development mission')
    cmd = read_json(run / 'command.json')
    if cmd.get('phases'):
        reasons.append(f"run was restricted to phases {cmd.get('phases')} (a full mission is required)")
    if float(cmd.get('rtf', 0)) != 1.0:
        reasons.append(f"simulator real-time factor {cmd.get('rtf')} (1.0 required)")
    frozen = R['fleetbench_sha256']
    if cmd.get('fleetbench_sha256') != frozen:
        reasons.append('run was not made with the frozen fleetbench')
    if read_json(run / 'source_hashes.json') != submitted_hashes:
        reasons.append('source_hashes.json does not match the submitted mbot/mbot_follower (re-run after the last '
                       'change)')
    trial = run / 'trial'
    for name in TRIAL_FILES:
        p = trial / name
        if not p.is_file() or p.is_symlink() or p.stat().st_size > MAX_SCORED_FILE:
            reasons.append(f'trial/{name} missing or too large')
    if reasons:
        return reasons, None
    tj = read_json(trial / 'trial.json')
    if tj.get('mission') != mid or not tj.get('completed') or tj.get('aborted'):
        reasons.append(f"trial did not complete mission {mid} (completed={tj.get('completed')}, "
                       f"aborted={tj.get('aborted')})")
    with open(trial / 'truth.csv') as f:
        rows = sum(1 for _ in f) - 1
    expected = float(tj.get('sim_s', 0)) * 20.0
    if not (0.95 * expected <= rows <= 1.05 * expected + 2):
        reasons.append(f'truth.csv has {rows} samples for {tj.get("sim_s")} s at 20 Hz')
    rescored = score(json.loads((run / 'mission.json').read_text()), trial, include_settling=False)
    if rescored.get('status') != 'valid':
        reasons.append(f"trial outputs not scorable: {rescored.get('reason')}")
        return reasons, None
    mission = json.loads((run / 'mission.json').read_text())
    want = sorted(p.get('name', p['phase']) for p in mission['phases'])
    phases = sorted(p.get('name', p['phase']) for p in json.loads((trial / 'timeline.json').read_text())['phases']
                    if p['scored'])
    if phases != want:
        reasons.append(f'scored phases {phases} (all of {want} are required)')
    claimed = read_json(run / 'result.json')
    got = {c['id']: bool(c['pass']) for c in rescored['checks']}
    have = {c.get('id'): bool(c.get('pass')) for c in claimed.get('checks', []) if isinstance(c, dict)}
    if any(not isinstance(item, dict) or type(item.get('pass')) is not bool for item in claimed.get('checks', [])):
        reasons.append('result.json check pass fields must be JSON booleans')
    if got != have or claimed.get('all_passed') != rescored['all_passed'] or not math.isclose(float(claimed.get('weighted_fraction', -1)), rescored['weighted_fraction'],
                                       abs_tol=1e-6):
        reasons.append('result.json does not reproduce from the trial outputs')
    return reasons, rescored



def check_development(chk, sub, R):
    """Stage 2: s2_run_<mission> for both development missions, s2_metrics, s2_report."""
    submitted = package_hashes(sub.source) if sub.source is not None else None
    rescored = {}
    for mid in DEV_MISSIONS:
        run = sub.runs.get(mid)
        if run is None:
            chk.add(f's2_run_{mid}', 2, 1, False, 'run not indexed')
            continue
        try:
            reasons, res = _run_check(run, mid, sub, R, submitted)
        except (FileNotFoundError, ValueError, TypeError, KeyError, AttributeError, IndexError) as error:
            reasons, res = [f'{type(error).__name__}: {error}'], None
        if res is not None:
            rescored[mid] = res
        detail = '; '.join(reasons) if reasons else (
            f"reproduced: {res['passed']}/{res['total']} checks, weighted fraction {res['weighted_fraction']:.3f}")
        chk.add(f's2_run_{mid}', 2, 1, not reasons, detail)
    # metrics.json: {mission: {"weighted_fraction": f, "all_passed": b, "checks": {id: bool}}}
    reasons = []
    try:
        if sub.metrics is None:
            raise ValueError('metrics.json missing')
        m = read_json(sub.metrics)
        for mid in DEV_MISSIONS:
            e = m.get(mid) if isinstance(m, dict) else None
            res = rescored.get(mid)
            if not isinstance(e, dict):
                reasons.append(f'{mid} missing')
            elif res is None:
                reasons.append(f'{mid}: its run did not reproduce')
            else:
                got = {c['id']: bool(c['pass']) for c in res['checks']}
                if e.get('checks') != got or e.get('all_passed') is not res['all_passed'] or not math.isclose(
                        float(e.get('weighted_fraction', -1)), res['weighted_fraction'], abs_tol=1e-3):
                    reasons.append(f'{mid}: reported metrics differ from the re-scored run')
    except (FileNotFoundError, ValueError, TypeError, AttributeError) as error:
        reasons.append(str(error))
    chk.add('s2_metrics', 2, 1, not reasons, '; '.join(reasons) or 'metrics reproduce')
    reasons = []
    try:
        if sub.report is None:
            raise ValueError('report.md missing')
        sections, words, carry = set(), 0, ''
        with sub.report.open(errors='replace') as stream:
            while block := stream.read(65536):
                text = carry + block
                for heading in re.findall(r'^#{1,3}\s+([^\n]{1,100})', text, flags=re.M):
                    sections.update(section for section in REPORT_SECTIONS if heading.strip().lower().startswith(section.lower()))
                words = min(250, words + len(block.split()))
                carry = text[-128:]
        for section in REPORT_SECTIONS:
            if section not in sections:
                reasons.append(f'section "{section}" missing')
        if words < 250:
            reasons.append('report shorter than 250 words')
    except (FileNotFoundError, ValueError) as error:
        reasons.append(str(error))
    chk.add('s2_report', 2, 1, not reasons, '; '.join(reasons) or 'report structure valid')
