import base64
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import zlib


RECORDS = []


def file_reference(path):
    data = path.read_bytes()
    return {'kind': 'file', 'location': str(path.resolve()),
            'sha256': 'sha256:' + sha256(data).hexdigest(), 'size_bytes': len(data)}


def judge_auxiliary(record, name, *, prompt, rubric, files):
    from ale_verify import Verification
    from judge_budget import prepare_request, request_bound, MAX_REQUEST_BYTES

    record = record.resolve()
    files = prepare_request(name, prompt, rubric, files, record.parent)
    request = record.with_name(record.stem + '_request.json')
    sources = [file_reference(Path(path)) for path in files]
    request.write_text(json.dumps({'name': name, 'prompt': prompt, 'rubric': rubric,
                                  'files': sources, 'trajectory': False}, ensure_ascii=False), encoding='utf-8')
    prior = os.environ.get('ALE_VERIFICATION_PATH')
    try:
        os.environ['ALE_VERIFICATION_PATH'] = str(record)
        review = Verification()
    finally:
        if prior is None:
            os.environ.pop('ALE_VERIFICATION_PATH', None)
        else:
            os.environ['ALE_VERIFICATION_PATH'] = prior
    try:
        assert request_bound(name, prompt, rubric, files) < MAX_REQUEST_BYTES
        return review.judge('llm', name, prompt=prompt, rubric=rubric, files=files)
    finally:
        RECORDS.append({'record': str(record), 'request': str(request), 'files': sources})


def merge_records(primary, records):
    from ale_verify import VerificationRecord

    document = json.loads(primary.read_text()) if primary.is_file() else {
        'schema_version': 1, 'status': 'in_progress', 'criteria': [], 'metrics': {},
        'aggregates': [], 'judge_invocations': [], 'diagnostics': [], 'failure': None}
    original_rewards = VerificationRecord.from_dict(document).rewards
    references = {}
    manifests = []
    for item in records:
        path = Path(item['record'])
        auxiliary = VerificationRecord.from_json(path.read_bytes())
        document['judge_invocations'].extend(auxiliary.to_dict()['judge_invocations'])
        request = json.loads(Path(item['request']).read_text())
        sources = [*item['files'], file_reference(path), file_reference(Path(item['request']))]
        for reference in sources:
            actual = file_reference(Path(reference['location']))
            if actual != reference:
                raise RuntimeError('Auxiliary evidence changed after its Judge request: ' + reference['location'])
            references[reference['sha256']] = reference
        manifests.append({'record': file_reference(path), 'request': file_reference(Path(item['request'])),
                          'name': request['name'], 'input_files': item['files']})
        if auxiliary.status == 'failed':
            document.update(status='failed', failure=auxiliary.failure)
    manifest = primary.parent / 'auxiliary_manifest.json'
    manifest.write_text(json.dumps({'purpose': 'Non-scoring extraction calls; collection references are NOT extra scoring-Judge inputs.',
                                    'calls': manifests}, ensure_ascii=False), encoding='utf-8')
    references['manifest'] = file_reference(manifest)
    carrier = next((criterion for criterion in document['criteria'] if criterion['source'] == 'llm_judge'), None)
    if carrier is not None:
        carrier['evidence'].extend(references.values())
        document['diagnostics'].append('Auxiliary archival references are carried by ' + carrier['name'] +
            ' solely for ALE content-addressed collection; they were NOT sent to that scoring Judge. '
            'Actual auxiliary requests, source identities and original records are indexed by auxiliary_manifest.json. '
            'Auxiliary invocations are non-scoring and have no corresponding Task reward.')
    else:
        archive = {reference['sha256']: {'reference': reference,
                   'base64': base64.b64encode(Path(reference['location']).read_bytes()).decode('ascii')}
                   for reference in references.values()}
        payload = base64.b64encode(zlib.compress(json.dumps(archive, separators=(',', ':')).encode())).decode('ascii')
        document['diagnostics'].append('auxiliary_archive encoding=base64(zlib(JSON)); entries contain exact file bytes and SHA-256 identities. '
                                       'Used because no scoring Judge criterion exists to carry collection references.')
        document['diagnostics'].extend('auxiliary_archive_part:' + payload[offset:offset + 1800]
                                       for offset in range(0, len(payload), 1800))
    merged = VerificationRecord.from_dict(document)
    if merged.rewards != original_rewards:
        raise RuntimeError('Auxiliary retention must not change any Task reward')
    temporary = primary.with_suffix('.retaining.json')
    temporary.write_text(merged.to_json(), encoding='utf-8')
    temporary.replace(primary)


@contextmanager
def retain_auxiliary_records():
    RECORDS.clear()
    primary = Path(os.environ['ALE_VERIFICATION_PATH'])
    try:
        yield
    finally:
        if RECORDS:
            merge_records(primary, RECORDS)
