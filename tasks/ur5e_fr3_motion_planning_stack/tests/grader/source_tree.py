"""Compare delivered source bytes with the public pinned Git trees."""
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import stat

from common import EvaluationError, _git_argv, _git_env, run


def mirror_git(mirror, *args):
    code, output, error = run(_git_argv(str(mirror), list(args)), 60, env=_git_env())
    if code != 0:
        raise EvaluationError(f'Public source mirror inspection failed (exit {code}): {error[-1500:]}')
    return output


def blob_hash(path):
    with path.open('rb') as handle:
        size = os.fstat(handle.fileno()).st_size
        digest = hashlib.sha1(f'blob {size}\0'.encode())
        while block := handle.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def source_tree_errors(path, mirror, commit, submodules=None):
    root = Path(path)
    entries = {}
    for item in mirror_git(mirror, 'ls-tree', '-rz', '--full-tree', commit).split('\0'):
        if item:
            metadata, relative = item.split('\t', 1)
            mode, kind, object_id = metadata.split()
            entries[relative] = (mode, kind, object_id)
    if not entries:
        raise EvaluationError(f'Public pinned tree is empty: {mirror} {commit}')
    errors = []
    for relative, (mode, kind, object_id) in entries.items():
        candidate = root / relative
        try:
            actual_mode = candidate.lstat().st_mode
            if kind == 'commit':
                submirror = (submodules or {}).get(relative)
                if submirror is None:
                    raise EvaluationError(f'No public mirror configured for source submodule {relative}')
                errors.extend(f'{relative}/{error}' for error in source_tree_errors(candidate, submirror, object_id))
                continue
            if mode == '120000':
                target = mirror_git(mirror, 'cat-file', 'blob', object_id)
                if stat.S_ISLNK(actual_mode):
                    if os.readlink(candidate) != target:
                        errors.append(f'{relative}: changed symlink target')
                        continue
                elif not stat.S_ISREG(actual_mode):
                    errors.append(f'{relative}: not a regular file or materialized symlink')
                    continue
                resolved = os.path.normpath(str(PurePosixPath(relative).parent / target))
                seen = {relative}
                while resolved in entries and entries[resolved][0] == '120000':
                    if resolved in seen:
                        raise EvaluationError(f'Cycle in public pinned symlinks: {relative}')
                    seen.add(resolved)
                    link = mirror_git(mirror, 'cat-file', 'blob', entries[resolved][2])
                    resolved = os.path.normpath(str(PurePosixPath(resolved).parent / link))
                expected = entries.get(resolved)
                if expected is None or expected[1] != 'blob':
                    raise EvaluationError(f'Unresolved public pinned symlink: {relative}')
                object_id = expected[2]
            elif not stat.S_ISREG(actual_mode):
                errors.append(f'{relative}: tracked source is not a regular file')
                continue
            if blob_hash(candidate) != object_id:
                errors.append(f'{relative}: source bytes differ from the public pinned tree')
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            errors.append(f'{relative}: missing tracked source')
    return errors


def apt_dependency_records(manifest, package):
    deb_name = 'ros-humble-' + package.replace('_', '-')
    records = []
    for section in ('ros', 'moveit'):
        versions = manifest.get(section, {}).get('apt_versions', {})
        if deb_name in versions:
            records.append((deb_name, versions[deb_name]))
    for record in manifest.get('robot_packages', []):
        if record.get('name') == package and record.get('source') == 'apt':
            records.append((record.get('deb') or deb_name, record.get('version')))
    return records


def repository_errors(manifest, expected, output, sources, apt_version_check):
    repositories = manifest.get('source_repositories') or []
    if not isinstance(repositories, list) or any(not isinstance(entry, dict) for entry in repositories):
        return ['source_repositories must be a list of repository records']
    errors = []
    for name, pin in expected['pinned_commits'].items():
        records = [entry for entry in repositories if entry.get('commit') == pin]
        alternative = expected.get('apt_alternatives', {}).get(name)
        if not records and alternative and any(
                isinstance(version, str)
                and re.fullmatch(r'(?:[0-9]+:)?' + re.escape(alternative['version']) + r'(?:[-+~].*)?', version)
                and apt_version_check(deb, version)
                for deb, version in apt_dependency_records(manifest, alternative['package'])):
            continue
        if not records:
            errors.append(f'{name}: public pinned commit is not recorded')
            continue
        for record in records:
            path = record.get('path')
            if not isinstance(path, str) or not os.path.isabs(path) or not Path(path).resolve().is_relative_to(Path(output).resolve()):
                errors.append(f'{name}: source path must be inside OUT')
                continue
            submodules = {'common': Path(sources) / 'libfranka-common.git'} if name == 'libfranka' else None
            errors.extend(f'{name}: {error}' for error in source_tree_errors(
                path, Path(sources) / f'{name}.git', pin, submodules))
    return errors
