"""Only replace Judge transport; retain the original scored-choice and aggregate code."""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OrbitJudgeCall:
    """What this bridge observed of one completed Orbit Judge call.

    Orbit owns the actual invocation record (ID, attempts, model, usage) in its Judge
    journal and does not return it, so none is fabricated here. Unchanged legacy Task code
    may still read ``Verification._invocations[-1]`` after a successful ``judge()``; it gets
    this honest reference to the Orbit call and its returned verdict instead of an
    IndexError. It is never written into the legacy record's ``judge_invocations``.
    """

    kind: str
    criterion_name: str
    status: str
    record: str
    response: dict[str, Any]


def install(cls):
    from . import _rubric, _weight
    from ._io import evidence_text, inline_evidence, media_type, read_file_evidence, read_text_evidence, EvidenceError, MAX_TOTAL_EVIDENCE_BYTES
    from ._llm import _prompt
    from ._records import CriterionResult, JudgeInvocation, VerificationRecord

    def judge(self, kind, name, *, prompt, rubric, files=(), reference=None, trajectory=False, weight=1.0):
        from orbit_verify import judge as orbit_judge

        self._assert_mutable()
        self._new_name(name)
        if kind != 'llm':
            raise ValueError('This adapter supports the original LLM scored-choice API only')
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError('Judge prompt must be non-empty')
        choices = _rubric(rubric)
        weight = _weight(weight)
        evidence, attachments = [], []
        for path in files:
            raw, item = read_file_evidence(path)
            if media_type(raw) is not None:
                attachments.append(str(path))
                evidence.append((raw, item))
            else:
                evidence.append((evidence_text(raw, item), item))
        if reference is not None:
            evidence.append(inline_evidence(reference, kind='reference'))
        if trajectory:
            path = os.environ.get('ORBIT_TRAJECTORY_PATH')
            if not path:
                raise EvidenceError('ORBIT_TRAJECTORY_PATH is not configured')
            evidence.append(read_text_evidence(path, kind='solver_trajectory'))
        if sum(item.size_bytes for _, item in evidence) > MAX_TOTAL_EVIDENCE_BYTES:
            raise EvidenceError('Legacy total evidence bound exceeded')
        schema = {'type': 'object', 'properties': {
            'choice': {'type': 'string', 'enum': list(choices)},
            'reasoning': {'type': 'string', 'minLength': 1}},
            'required': ['choice', 'reasoning'], 'additionalProperties': False}
        # The original prompt/rubric rendering is unchanged. Orbit owns credentials,
        # transport, retries, and actual Judge invocation records; do not fabricate them.
        result = orbit_judge('llm', name, prompt=_prompt(name, prompt, choices, evidence),
                             output_schema=schema, files=attachments)
        if not isinstance(result.get('reasoning'), str) or not result['reasoning'].strip():
            raise ValueError('Judge returned empty reasoning')
        selected = choices[result['choice']]
        criterion = CriterionResult(name=name, source='llm_judge', score=selected.score,
                                    weight=weight, reasoning=result['reasoning'],
                                    raw_value=result['choice'], evidence=tuple(i for _, i in evidence),
                                    judge_invocation_id=None)
        self._invocations.append(OrbitJudgeCall(
            kind='llm', criterion_name=name, status='completed',
            record='Orbit LLM Judge journal (llm-judge.jsonl)', response=dict(result)))
        self._criteria[name] = criterion
        self._persist()
        return criterion.score

    def _record(self):
        # Same as the original, but only genuine legacy invocations enter the legacy record.
        return VerificationRecord(
            status=self._status,
            criteria=tuple(self._criteria.values()),
            metrics=dict(self._metrics),
            aggregates=tuple(self._aggregates.values()),
            judge_invocations=tuple(item for item in self._invocations
                                    if isinstance(item, JudgeInvocation)),
            diagnostics=tuple(self._diagnostics),
            failure=self._failure,
        )

    cls.judge = judge
    cls._record = _record
