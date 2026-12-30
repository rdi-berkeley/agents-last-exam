import hashlib
import json
from pathlib import Path
import stat

from dependencies import EvaluationDependencyError, required_file


PROTECTED_ROOTS = ('input', 'project', 'requirements.md')


class PreservationEvidenceError(RuntimeError):
    pass


def expected_inventory(canonical, manifest_path):
    manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    if manifest['schema_version'] != 1:
        raise EvaluationDependencyError('Unsupported preservation manifest')
    entries = manifest['roots']['case']
    inventory = {}
    scope_hashes = {root: set() for root in PROTECTED_ROOTS}
    for relative, digest in entries.items():
        parts = Path(relative).parts
        if not parts or parts[0] not in PROTECTED_ROOTS or '..' in parts:
            raise EvaluationDependencyError(f'Invalid protected manifest path: {relative}')
        hashes = scope_hashes[parts[0]]
        if digest in hashes:
            raise EvaluationDependencyError('Protected scope has duplicate content; normalized link types are ambiguous')
        hashes.add(digest)
        metadata = required_file(Path(canonical) / relative)
        inventory[relative] = {'kind': 'file', 'sha256': digest, 'size': metadata.st_size}
        for parent in Path(relative).parents:
            if str(parent) != '.':
                inventory[str(parent)] = {'kind': 'directory'}
    if not all(root in inventory for root in PROTECTED_ROOTS):
        raise EvaluationDependencyError('Incomplete protected manifest')
    return inventory


def inspect_preservation(terminal_case, canonical, manifest_path):
    terminal_case = Path(terminal_case)
    expected = expected_inventory(canonical, manifest_path)
    mismatches = []
    observed = set()

    def inspect(relative):
        path = terminal_case / relative
        metadata = path.lstat()
        observed.add(relative)
        wanted = expected.get(relative)
        if wanted is None:
            mismatches.append({'path': relative, 'problem': 'unexpected_member'})
            return
        kind = 'file' if stat.S_ISREG(metadata.st_mode) else 'directory' if stat.S_ISDIR(metadata.st_mode) else 'non_regular'
        if kind != wanted['kind']:
            mismatches.append({'path': relative, 'problem': 'type_changed', 'actual': kind, 'expected': wanted['kind']})
            return
        if kind == 'file':
            if metadata.st_size != wanted['size']:
                mismatches.append({'path': relative, 'problem': 'content_changed', 'actual_size': metadata.st_size})
                return
            with path.open('rb') as handle:
                content = handle.read(wanted['size'] + 1)
            digest = hashlib.sha256(content).hexdigest()
            if digest != wanted['sha256']:
                mismatches.append({'path': relative, 'problem': 'content_changed', 'actual_sha256': digest})
            return
        expected_children = {name for name in expected if str(Path(name).parent) == relative}
        unexpected = 0
        for child in path.iterdir():
            child_relative = str(child.relative_to(terminal_case))
            if child_relative in expected_children:
                inspect(child_relative)
            else:
                unexpected += 1
                if unexpected <= 8:
                    mismatches.append({'path': child_relative, 'problem': 'unexpected_member'})
        if unexpected > 8:
            mismatches.append({'path': relative, 'problem': 'additional_unexpected_members', 'count': unexpected - 8})

    try:
        for root in PROTECTED_ROOTS:
            try:
                (terminal_case / root).lstat()
            except FileNotFoundError as error:
                raise PreservationEvidenceError(f'Missing restored artifact root: {root}; capture/restoration is incomplete') from error
            inspect(root)
    except OSError as error:
        raise PreservationEvidenceError(f'Cannot inspect restored protected evidence: {error}') from error
    for relative in sorted(set(expected) - observed):
        mismatches.append({'path': relative, 'problem': 'missing_member'})
    return {
        'preserved': not mismatches,
        'protected_roots': list(PROTECTED_ROOTS),
        'expected_files': sum(item['kind'] == 'file' for item in expected.values()),
        'mismatches': sorted(mismatches, key=lambda item: (item['path'], item['problem'])),
        'type_evidence': 'ALE rejects artifact-root links and out-of-scope links; exact scope inventory and distinct original content detect materialized internal aliases.',
    }
