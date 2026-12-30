from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json


ZONE = timezone(timedelta(hours=8))
RETENTION_COLUMNS = {
    'enrollment': ('person', 'offering', 'state'),
    'grade': ('person', 'offering', 'approval', 'score', 'publication', 'valid_from', 'approved_at', 'recorded_at'),
}


def canonical(value, key=''):
    if key in {'score', 'credit', 'point', 'gpa', 'earnedCredits', 'awarded', 'minimum'} and value is not None:
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError('Non-finite business number')
        return '0' if number == 0 else format(number.normalize(), 'f')
    if key in {'valid_from', 'approved_at', 'recorded_at'} and value is not None:
        instant = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=ZONE)
        return instant.astimezone(timezone.utc).isoformat()
    if key in {'person', 'offering', 'approval'} and value is not None:
        return str(value)
    if key == 'state' and value in {'SELECTED', 'RESTORED', 'ACTIVE'}:
        return 'ACTIVE'
    if isinstance(value, dict):
        return {name: canonical(item, name) for name, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return sorted((canonical(item) for item in value), key=lambda item: json.dumps(item, sort_keys=True, default=str))
    return value


def retention_decision(before, after, original, attempts, unchanged):
    if not before.get('enrollment') or not before.get('grade') or not original:
        return {'status': 'UNCONFIRMED', 'veto': False, 'verified': False, 'reason': 'Could not establish committed pre-upgrade facts.'}
    def material(rows, kind):
        return canonical([{key: row.get(key) for key in RETENTION_COLUMNS[kind]} for row in rows])
    comparisons = {name: material(before[name], name) == material(after.get(name, []), name) for name in ('enrollment', 'grade')}
    recovery = len(attempts) == 2 and all(attempt.get('status') == 'COMMITTED' and
        material(attempt.get('resolved', []), 'enrollment') == material(original, 'enrollment') for attempt in attempts)
    verified = all(comparisons.values()) and recovery and unchanged
    return {'status': 'OBSERVED', 'veto': not verified, 'verified': verified,
            'comparisons': comparisons, 'recovery': recovery, 'read_only': unchanged,
            'reason': ('Independent same-chain SQL observations and two completed read-only request lookups.'
                       if verified else 'Same-chain retention failed. See comparisons, recovery and read_only evidence.')}


def item_scores(items, conditions, veto=False):
    scores = {}
    for item in items:
        required = [f'{item["id"]}.{number}' for number in range(1, len(item['conditions']) + 1)]
        scores[item['id']] = int(all(conditions.get(name) == 'VERIFIED' for name in required))
    if veto:
        scores['D4'] = 0
    subtotal, final = aggregate_item_scores(items, scores, veto)
    return scores, subtotal, final


def aggregate_item_scores(items, scores, veto=False):
    subtotal = sum(item['points'] * scores[item['id']] for item in items)
    return subtotal, 0 if veto else subtotal / 100
