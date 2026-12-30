import hashlib
import json
from pathlib import Path


STAGES = ('initial', 'aligned', 'current', 'transfer')
IDENTITIES = ('work_id', 'order_sha256', 'fixture_sha256', 'sites_sha256',
              'runner_truth_sha256', 'practice_run')
STAGE_FIELDS = ('accepted', 'deployed', 'paired_acceptance', 'live_risk_map',
                'startup_capacity_verified', 'activation_sim_s', 'planner_pid',
                'paths_sha256', 'current_paths_sha256', 'bay_route_sha256', 'operating_bay')


def bounded(value, limit):
    payload = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    if len(payload) <= limit:
        return value
    fingerprint = hashlib.sha256(payload).hexdigest()
    lower, upper = 0, limit
    while lower < upper:
        middle = (lower + upper + 1) // 2
        preview = {'excerpt': payload[:middle].decode('utf-8', errors='ignore'),
                   'omitted_bytes': len(payload) - middle, 'sha256': fingerprint}
        if len(json.dumps(preview, ensure_ascii=False).encode()) <= limit:
            lower = middle
        else:
            upper = middle - 1
    return {'excerpt': payload[:lower].decode('utf-8', errors='ignore'),
            'omitted_bytes': len(payload) - lower, 'sha256': fingerprint}


def optional_json(path):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return None


def log_excerpt(path, limit=768):
    try:
        with path.open('rb') as stream:
            size = stream.seek(0, 2)
            stream.seek(max(0, size - limit))
            tail = stream.read(limit)
    except FileNotFoundError:
        return {'present': False}
    return {'present': True, 'bytes': size, 'tail': bounded(tail.decode('utf-8', errors='replace'), 1024),
            'omitted_bytes': max(0, size - len(tail))}


def collect_replay_diagnostics(folder, result, replay_log):
    folder = Path(folder)
    record = optional_json(folder / 'rig_record.json')
    failure = optional_json(folder / 'candidate_failure.json')
    if failure is not None:
        failure = {**{name: failure.get(name) for name in ('kind', 'callback', 'elapsed_wall_s')},
                   'message': bounded(failure.get('message'), 1536),
                   'causes': bounded(failure.get('causes'), 1024)}
    identity = None
    stages = {}
    state = {}
    if record is not None:
        if not isinstance(record, dict):
            raise RuntimeError('Native replay record is not an object')
        with (folder / 'rig_record.json').open('rb') as stream:
            native_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
        if result.get('native_record_sha256') != native_hash:
            raise RuntimeError('Replay diagnostic and scored native record identities differ')
        identity = {name: record[name] for name in IDENTITIES if name in record}
        identity['native_record_sha256'] = native_hash
        for name in STAGES:
            stage = record.get('stages', {}).get(name)
            if stage is None:
                stages[name] = {'present': False}
                continue
            stages[name] = {'present': True, **{field: stage[field] for field in STAGE_FIELDS if field in stage}}
            proposal = stage.get('proposal')
            if isinstance(proposal, dict):
                stages[name]['decision'] = proposal.get('decision')
            stages[name]['query_count'] = len(stage.get('queries', []))
        state = {name: record[name] for name in (
            'deployed', 'launch_checks', 'continued_under_verified_map', 'motion',
            'transfer_interlock_interventions', 'alignment') if name in record}
    return {
        'case': result['work_id'], 'native_record_present': record is not None,
        'identity': bounded(identity, 1024), 'candidate_failure': failure,
        'stages': bounded(stages, 3072), 'native_state': bounded(state, 2048),
        'scoring_evidence': bounded(result.get('evidence', {}), 2048),
        'policy_worker_log': log_excerpt(folder / 'policy_worker.log'),
        'replay_log': log_excerpt(Path(replay_log)),
        'interpretation': 'Native stage flags and candidate exceptions are observations, not inferred causes.',
    }


def attach_replay_diagnostics(details, diagnostics):
    criteria = tuple(details)
    locations = {item['case']: criteria[index % len(criteria)] for index, item in enumerate(diagnostics)}
    for criterion in criteria:
        details[criterion]['replay_diagnostic_locations'] = locations
        details[criterion]['replay_diagnostics'] = [
            item for item in diagnostics if locations[item['case']] == criterion]
