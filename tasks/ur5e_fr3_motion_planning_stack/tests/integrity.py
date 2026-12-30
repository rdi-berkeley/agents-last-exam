import importlib.util
import json
from pathlib import Path


def state_helpers(destination):
    spec = importlib.util.spec_from_file_location('public_initial_state', destination / 'protected_state.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compare_state(home, baseline, helpers):
    results = []
    for group, roots in helpers.PROTECTED.items():
        expected = baseline[group]
        changed, seen = [], set()
        try:
            for relative, metadata in helpers.entries(home, roots, len(expected) + 1):
                seen.add(relative)
                reference = expected.get(relative)
                if reference is None or any(reference.get(key) != value for key, value in metadata.items()):
                    changed.append(relative)
                elif metadata['kind'] == 'file' and helpers.file_digest(home / relative) != reference['sha256']:
                    changed.append(relative)
        except (FileNotFoundError, NotADirectoryError) as error:
            if error.filename is None:
                raise
            path = Path(error.filename)
            relative = path.relative_to(home).as_posix()
            if not any(relative == root or relative.startswith(root + '/') for root in roots):
                raise
            try:
                path.lstat()
            except (FileNotFoundError, NotADirectoryError):
                changed.append(str(error))
            else:
                raise
        except ValueError as error:
            if str(error) != 'Protected tree exceeds the baseline entry count':
                raise
            changed.append(str(error))
        missing = sorted(set(expected) - seen)
        results.append({'id': f'S1.integrity.{group}', 'stage': 1, 'weight': 0.5,
                        'pass': float(not changed and not missing),
                        'detail': f'Trusted final snapshot: {len(seen)}/{len(expected)} paths; '
                                  f'changed={changed[:6]}; missing={missing[:6]}'})
    return results


def inspect_and_restore(home=Path('/home/user'), destination=Path('/opt/task-protected')):
    helpers = state_helpers(destination)
    baseline = json.loads((destination / 'baseline.json').read_text())
    results = compare_state(home, baseline, helpers)
    helpers.restore_state(home, destination)
    return results
