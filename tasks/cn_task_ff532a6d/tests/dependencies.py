import hashlib
import json
from pathlib import Path
import stat


class EvaluationDependencyError(RuntimeError):
    pass


def candidate_stat(path):
    try:
        return Path(path).lstat()
    except (FileNotFoundError, NotADirectoryError):
        return None


def candidate_file(path):
    metadata = candidate_stat(path)
    return metadata is not None and stat.S_ISREG(metadata.st_mode)


def candidate_directory(path):
    metadata = candidate_stat(path)
    return metadata is not None and stat.S_ISDIR(metadata.st_mode)


def required_file(path):
    metadata = Path(path).lstat()
    if not stat.S_ISREG(metadata.st_mode):
        raise EvaluationDependencyError(f'Required evaluation file is not regular: {path}')
    return metadata


def validate_dependencies(case, assets, manifest_path):
    manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    if manifest['schema_version'] != 1:
        raise EvaluationDependencyError('Unsupported evaluation dependency manifest')
    roots = {'case': Path(case), 'assets': Path(assets)}
    for role, entries in manifest['roots'].items():
        for relative, expected in entries.items():
            path = roots[role] / relative
            try:
                required_file(path)
                with path.open('rb') as handle:
                    actual = hashlib.file_digest(handle, 'sha256').hexdigest()
            except OSError as error:
                raise EvaluationDependencyError(f'Cannot read required {role} dependency {relative}: {error}') from error
            if actual != expected:
                raise EvaluationDependencyError(f'Required {role} dependency changed or corrupt: {relative}')
