from contextvars import ContextVar
import math


ACTIVE_AUDIT = ContextVar('source_witness_audit', default=None)


class WitnessAudit:
    def __init__(self, actors):
        self.actors = tuple(sorted(actors))
        self.fields = {}

    def record(self, field, valid, reason, row=None, line=None):
        result = self.fields.setdefault(field, {'passed': 0, 'failed': 0, 'forms': {}})
        result['passed' if valid else 'failed'] += 1
        if valid:
            result['forms'][reason] = result['forms'].get(reason, 0) + 1
        elif 'first_failure' not in result:
            result['first_failure'] = {'reason': reason, 'journal_line': line,
                                       'sim_s': row.get('sim_s') if isinstance(row, dict) else None}


def grouped_pairs(value, actors, allow_arrays):
    if isinstance(value, dict):
        return value, 'keyed pairs'
    if allow_arrays and isinstance(value, list):
        if len(value) == len(actors) and all(isinstance(pair, list) for pair in value):
            return dict(zip(actors, value)), 'ordered grouped pairs'
        if len(value) == 2 * len(actors):
            return {actor: value[2 * index:2 * index + 2] for index, actor in enumerate(actors)}, 'ordered flat pairs'
    return None, 'expected rig-keyed pairs' + (' or ordered grouped/flat pairs' if allow_arrays else '')


def normalize_pairs(value, actors, field, audit, row, line, allow_arrays=True, numbers=False):
    pairs, form = grouped_pairs(value, actors, allow_arrays)
    reason = None
    if pairs is None:
        reason = form
    elif any(not isinstance(pairs.get(actor), list) or len(pairs[actor]) != 2 for actor in actors):
        reason = 'each rig needs exactly two values ordered tractor then trailer'
    else:
        values = [item for actor in actors for item in pairs[actor]]
        if numbers:
            if not all(isinstance(item, (int, float)) and not isinstance(item, bool)
                       and math.isfinite(item) for item in values):
                reason = 'displacement witnesses need finite numeric bounds for both bodies of each rig'
        elif not all(isinstance(item, str) for item in values):
            reason = 'source witnesses need string IDs for both bodies of each rig; unavailable IDs cannot witness recovery'
    audit.record(field, reason is None, reason or form, row, line)
    return pairs if reason is None else {}


def normalize_journal(rows, audit):
    for line, row in enumerate(rows, 1):
        response = row['wire']['response']
        dispatch = response.get('dispatch')
        if not isinstance(dispatch, dict):
            audit.record('dispatch', False, 'controller dispatch must be an object', row, line)
            response['dispatch'] = {}
            continue
        for name in ('restart_evidence', 'loss_stop_envelope'):
            if name not in dispatch:
                continue
            snapshot = dispatch[name]
            if not isinstance(snapshot, dict):
                audit.record(name, False, 'witness snapshot must be an object', row, line)
                dispatch[name] = {}
                continue
            snapshot['source_ids'] = normalize_pairs(
                snapshot.get('source_ids'), audit.actors, name + '.source_ids', audit, row, line)
            if name == 'loss_stop_envelope':
                snapshot['max_body_displacement_m'] = normalize_pairs(
                    snapshot.get('max_body_displacement_m'), audit.actors,
                    name + '.max_body_displacement_m', audit, row, line, numbers=True)
        if 'park_report' not in dispatch:
            continue
        report = dispatch['park_report']
        if not isinstance(report, dict):
            audit.record('park_report', False, 'park report must be an object', row, line)
            dispatch['park_report'] = {}
            continue
        for name in ('before_fault', 'after_fault'):
            snapshot = report.get(name)
            if not isinstance(snapshot, dict):
                audit.record('park_report.' + name, False, 'park snapshot must be an object', row, line)
                continue
            if 'source_ids' in snapshot:
                snapshot['source_ids'] = normalize_pairs(
                    snapshot['source_ids'], audit.actors, 'park_report.' + name + '.source_ids',
                    audit, row, line, allow_arrays=False)
    return rows


def install(scorer):
    if getattr(scorer, '_source_witness_adapter', False):
        return
    import robust_check

    original_rows = robust_check.data_rows
    original_witness = robust_check.witness_ids
    original_score = scorer.score_one

    def adapted_rows(path):
        rows = original_rows(path)
        audit = ACTIVE_AUDIT.get()
        return normalize_journal(rows, audit) if audit is not None else rows

    def safe_witness(snapshot, cycle, sources):
        identities = snapshot.get('source_ids') if isinstance(snapshot, dict) else None
        valid_shape = (isinstance(identities, dict) and all(
            isinstance(identities.get(actor), list) and len(identities[actor]) == 2
            and all(isinstance(value, str) for value in identities[actor]) for actor in sources))
        valid = valid_shape and original_witness(snapshot, cycle, sources)
        audit = ACTIVE_AUDIT.get()
        if audit is not None:
            reason = ('matched native source IDs and cycle' if valid else
                      'missing or malformed rig-keyed source ID pairs' if not valid_shape else
                      'witness timestamp or source IDs do not match the native cycle')
            audit.record('source_identity_match', bool(valid), reason, cycle)
        return bool(valid)

    def adapted_score(request, *args, **kwargs):
        audit = WitnessAudit(request['vehicles'])
        token = ACTIVE_AUDIT.set(audit)
        try:
            result = original_score(request, *args, **kwargs)
            result['evidence']['source_witness_checks'] = audit.fields
            return result
        finally:
            ACTIVE_AUDIT.reset(token)

    robust_check.data_rows = adapted_rows
    robust_check.witness_ids = safe_witness
    robust_check.score_one = adapted_score
    scorer.score_one = adapted_score
    scorer._source_witness_adapter = True


def attach_witness_checks(details, originals, episodes):
    records = []
    for origin, results in (('original', originals), ('replay', episodes)):
        for result in results:
            fields = result.get('evidence', {}).get('source_witness_checks', {})
            if fields:
                records.append({'origin': origin, 'case': result['work_id'], 'fields': fields})
    criteria = tuple(details)
    locations = {item['origin'] + ':' + item['case']: criteria[index % len(criteria)]
                 for index, item in enumerate(records)}
    for criterion in criteria:
        details[criterion]['witness_diagnostic_locations'] = locations
        details[criterion]['source_witness_checks'] = [
            item for item in records if locations[item['origin'] + ':' + item['case']] == criterion]
