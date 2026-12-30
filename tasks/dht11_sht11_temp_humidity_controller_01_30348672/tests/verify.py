import json
import time
from pathlib import Path

from ale_verify import CheckResult, Verification

from application import NativeRejection, open_project, source_open_score
from contracts import HARDWARE, PROJECT, WEIGHTS, expert_total, read_text
from prepare import prepare
from review import GROUPS, group_review
from scoring import final_scores


def evaluate(output, reference, staging, verification):
    started = time.monotonic()
    output, reference, staging = Path(output), Path(reference), Path(staging).resolve()
    result = prepare(output, reference, staging)
    scores, facts = result['scores'], result['facts']
    facts_path = staging/'audit.json'
    facts_path.write_text(json.dumps(facts, indent=2))
    if result.get('source_ready', result['ready']):
        record = {'criteria': ['source'], 'dependencies': ['board', 'schematic']}
        facts['preparation_steps']['application_open'] = record
        try:
            facts['application_open'] = open_project(output/PROJECT)
            if not source_open_score(facts['application_open'], facts['schematic_page_uuids']):
                raise NativeRejection('Application did not open the expected PCB and schematic pages')
            record['status'] = 'ok'
        except NativeRejection as error:
            scores['source'] = 0.0
            facts['criterion_caps_from_unavailable_steps']['source'] = 0.0
            application = facts.setdefault('application_open', {'opened': False})
            application.update(getattr(error, 'partial_checks', {}))
            application['inspection_failed'] = str(error)
            if hasattr(error, 'cleanup_error'):
                application['cleanup_error'] = error.cleanup_error
            record.update(status='failed', exception_type=type(error).__name__, message=str(error))
            facts['failed_checks'].append({'step': 'application_open', **record})
    facts_path.write_text(json.dumps(facts, indent=2))
    ratings = {}
    reference_text = 'Public specification (authoritative requirements, not a reference layout):\n' + read_text(reference/'requirement.md')
    for group in GROUPS:
        if not result['ready']:
            verification.check(group, CheckResult(0, 'No delivered outcome for shared review'))
            continue
        if group == 'review_public_evidence':
            images = result['images']
        else:
            images = [path for path in result['images'] if path.name not in {'ERC.png', 'DRC.png'}]
        ratings.update(group_review(verification, group, facts_path, images, reference_text))
    scores, result['critical'] = final_scores(result, ratings)
    raw = {name: scores[name] for name in WEIGHTS}
    effective, total = expert_total(raw, result['critical'])
    verification.stat('critical_hardware_gate', result['critical'])
    verification.stat('raw_hardware_points', sum(WEIGHTS[name]*raw[name] for name in HARDWARE))
    verification.stat('expert_points', total*100)
    source_opened = facts['preparation_steps'].get('application_open', {}).get('status') == 'ok'
    verification.stat('native_source_opened', source_opened)
    verification.stat('expert_pass_80', total >= 0.8 and source_opened)
    for name, weight in WEIGHTS.items():
        unavailable = [{'step': step, **record} for step, record in facts['preparation_steps'].items()
                       if record['status'] != 'ok' and name in record['criteria']]
        reason = 'Critical ERC/DRC violation: whole hardware section zeroed' if result['critical'] and name in HARDWARE else 'Independent item score; see evidence/audit.json and named shared-review verdicts'
        if name == 'source' and not source_opened:
            reason = ('Acceptance requires the native project to open with its PCB and schematic pages ready. '
                      'This requirement failed, so expert_pass_80 is false. Independent points are retained.')
        if unavailable:
            reason += '; dependent content checks failed or unavailable: ' + ', '.join(item['step'] for item in unavailable)
        verification.check(name, CheckResult(effective[name], reason, {'pre_gate_score': raw[name], 'unavailable_checks': unavailable}), weight=weight)
    for name in ('specified_design', 'check_evidence'):
        unavailable = [{'step': step, **record} for step, record in facts['preparation_steps'].items()
                       if record['status'] != 'ok' and name in record['criteria']]
        reason = ('Diagnostic only. Dimensions affect mounting and export consistency affects exports.'
                  if name == 'specified_design' else 'Required check artifacts contribute one of the three export points.')
        verification.check(name, CheckResult(scores[name], reason, {'unavailable_checks': unavailable}))
    verification.aggregate('overall', inputs=list(WEIGHTS))
    verification.stat('elapsed_seconds', time.monotonic()-started)
    verification.write()


def main():
    evaluate('/home/user/output', 'assets/reference', 'evidence', Verification())


if __name__ == '__main__':
    main()
