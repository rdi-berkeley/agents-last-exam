import json
import time
from pathlib import Path

import nibabel as nib
import numpy as np
from ale_verify import CheckResult, Verification

from core import (WEIGHTS, CandidateError, check_provenance, check_reports, evaluate,
                  load_labels, read_json, sha)
from native import exchange, native_available, workspace
from source_binding import audit_sources


def main():
    started = time.monotonic()
    assets = Path('assets').resolve()
    records = Path('audit').resolve()
    records.mkdir(exist_ok=True)
    native_available()
    manifest = read_json(assets / 'manifest.json')
    frozen = read_json(assets / 'reference_hashes.json')
    for relative, expected in frozen.items():
        if sha(assets / relative) != expected:
            raise RuntimeError(f'Protected reference hash mismatch: {relative}')
    for name, key in (('mri.nii.gz', 'mri_sha256'), ('initial_labels.nii.gz', 'initial_labels_sha256')):
        if sha(assets / name) != manifest[key]:
            raise RuntimeError(f'Legal input hash mismatch: {name}')
    source = nib.load(assets / 'mri.nii.gz')
    if load_labels(assets / 'initial_labels.nii.gz', source).any():
        raise RuntimeError('Initial public labels must be blank')
    references = {reader: load_labels(assets / directory / 'final_labels.nii.gz', source)
                  for reader, directory in (('R1', 'reference'), ('R2', 'reference_reader2'))}
    if any(set(np.unique(labels)) != {0, 1, 2, 3} for labels in references.values()):
        raise RuntimeError('Incomplete protected reader')
    source_audit = audit_sources(assets, source, references)
    (records / 'source_binding.json').write_text(json.dumps(source_audit, indent=2, allow_nan=False))

    def checks(label):
        destination = records / label
        destination.mkdir()
        return {
            'workspace': lambda folder, labels: workspace(folder, destination, manifest),
            'exchange': lambda folder, labels: exchange(folder, labels, source, destination),
            'tables_and_qc': lambda folder, labels: check_reports(folder, labels, source),
            'provenance': lambda folder, labels: check_provenance(folder, manifest),
        }

    preflight = {}
    for reader, directory in (('R1', 'reference'), ('R2', 'reference_reader2')):
        result = evaluate(assets / directory, source, manifest, references, checks(reader))
        preflight[reader] = result
        if not result['product_accepted'] or any(score != 1 for score in result['scores'].values()):
            (records / 'failed_preflight.json').write_text(json.dumps(preflight, indent=2, allow_nan=False))
            raise RuntimeError(f'Protected {reader} preflight failed: gate={result["gate"]}; '
                               f'delivery={result.get("delivery_failures")}; scores={result["scores"]}')
    result = evaluate(Path('/home/user/output'), source, manifest, references, checks('candidate'))
    result['preflight'] = {reader: {'all_full': True, 'selected': data['chosen_reader']} for reader, data in preflight.items()}
    result['elapsed_seconds'] = time.monotonic() - started
    (records / 'details.json').write_text(json.dumps(result, indent=2, allow_nan=False), encoding='utf-8')
    verification = Verification()
    for name, weight in WEIGHTS.items():
        diagnostic = result['gate'] or result.get('delivery_failures', {}).get(name, '') or 'Native-grid audit; see raw_value'
        verification.check(name, CheckResult(score=result['scores'][name], diagnostic=diagnostic,
                           raw_value={'chosen_reader': result.get('chosen_reader'), 'readers': result['readers']}), weight=weight)
    verification.stat('product_accepted', float(result['product_accepted']))
    verification.stat('verify_seconds', result['elapsed_seconds'])
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
