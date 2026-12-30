from dataclasses import asdict, replace
import json

from ale_verify import CheckResult, Verification

from rubric import OVERALL_WEIGHTS, REVIEW_GROUPS, WEIGHTS, pass_condition


def note_fragments(label, text):
    return tuple(f'{label}: {text[offset:offset + 1800]}' for offset in range(0, len(text), 1800))


class ExpertVerification(Verification):
    def __init__(self):
        self.advisory_checks = {}
        super().__init__()

    def advisory_check(self, name, result):
        if not isinstance(result, CheckResult):
            raise TypeError('advisory result must be a CheckResult')
        self.advisory_checks[name] = result
        self.stat(name, result.score)

    def review_reasoning(self, name):
        return next(item.reasoning for item in super()._record().criteria if item.name == name)

    def _record(self):
        record = super()._record()
        reviews = {item.name: item for item in record.criteria if item.name in REVIEW_GROUPS or item.name.startswith('review_pdf_pages_')}
        criteria = []
        for item in record.criteria:
            if item.name in reviews:
                continue
            group = next((name for name, keys in REVIEW_GROUPS.items()
                          if item.name in keys or item.name == 'R18' and name == 'review_headers'
                          or item.name == 'R3' and name == 'review_documents'), None)
            if group in reviews:
                review = reviews[group]
                reasoning = f'{item.reasoning}\nFinal reward: {item.score}.\n{review.reasoning}'
                if item.name in ('R3', 'R21'):
                    reasoning = ('Complete per-page PDF decisions and evidence are retained in the '
                                 'review_pdf_pages_* invocation diagnostics and schematic-review.json.\n' + reasoning)[:10000]
                item = replace(item, source='llm_judge', reasoning=reasoning[:10000],
                               raw_value={'item': item.name, 'review': group, 'choice': review.raw_value,
                                          'check_details': item.raw_value},
                               evidence=review.evidence, judge_invocation_id=review.judge_invocation_id)
            criteria.append(item)
        diagnostics = list(record.diagnostics)
        for name, review in reviews.items():
            diagnostics.extend(note_fragments(f'{name} unweighted review', review.reasoning or ''))
        for name, result in self.advisory_checks.items():
            details = {'check': name, 'passed': result.score == 1, 'scored': False, **asdict(result)}
            review = reviews.get((result.raw_value or {}).get('review'))
            if review is not None:
                details.update(review_reasoning=review.reasoning,
                               evidence=[asdict(item) for item in review.evidence],
                               judge_invocation_id=review.judge_invocation_id)
            diagnostics.extend(note_fragments('Unweighted check', json.dumps(details, ensure_ascii=False)))
        return replace(record, criteria=tuple(criteria),
                       metrics={**record.metrics, **{name: review.score for name, review in reviews.items()}},
                       diagnostics=tuple(diagnostics))


def record_outcome(verification, scores, scope, delivery, release_gate, elapsed_seconds, file_count, delivery_details=None, geometry_details=None, bom_details=None, raw_scores=None):
    raw_scores = scores if raw_scores is None else raw_scores
    for key, weight in WEIGHTS.items():
        gate_applied = not release_gate and key not in ('R1', 'R2', 'R3', 'R4')
        details = {'independent_score': raw_scores[key], 'release_gate_applied': gate_applied}
        if key == 'R5' and geometry_details is not None:
            details['geometry'] = geometry_details
        if key == 'R22' and bom_details is not None:
            details['bom_identification'] = bom_details
        diagnostic = f'Independent diagnostic score: {raw_scores[key]}. '
        diagnostic += ('Reward zeroed by the expert ERC/DRC release gate.' if gate_applied
                       else 'Reward retains the independent expert criterion decision.')
        verification.check(key, CheckResult(scores[key], diagnostic, raw_value=details), weight=weight)
    verification.advisory_check('scope', CheckResult(scope,
        'Unweighted scope and mounting keepout advisory only; never affects overall or completion. '
        'Measurements and locations are in review_fabrication, layout.json and the fabrication renders.',
        raw_value={'review': 'review_fabrication', 'evidence_criterion': 'R6'}))
    verification.check('delivery', CheckResult(delivery,
        'Required delivery acceptance check, outside the expert100-point total. '
        'Expert delivery items retain their independent scores. Native/pin/link/paste evidence is in '
        'audit.json, layout.json and review_fabrication.',
        raw_value={'review': 'review_fabrication', 'evidence_criterion': 'R22', 'checks': delivery_details}))
    verification.stat('expert_total_points', sum(scores[key] * weight for key, weight in WEIGHTS.items()))
    verification.stat('independent_expert_total_points', sum(raw_scores[key] * weight for key, weight in WEIGHTS.items()))
    verification.stat('release_gate_passed', float(release_gate))
    verification.stat('pass_condition', float(pass_condition(scores, release_gate, delivery)))
    verification.stat('elapsed_seconds', elapsed_seconds)
    verification.stat('output_file_count', file_count)
    verification.aggregate('overall', inputs=list(OVERALL_WEIGHTS), weights=OVERALL_WEIGHTS)
