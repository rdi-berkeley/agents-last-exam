"""Shared helpers for the VM-side evaluator.

Scoring: every check has a stage (1-3), a weight inside its stage and a pass value in [0, 1]. A stage score is the
weighted mean of its checks; the task score is sum(STAGE_WEIGHTS[s] * stage_score[s]).

  stage 1  submission contract, source rules and the sandboxed build                     0.05
  stage 2  development evidence (the two submitted development runs, metrics, report)     0.05
  stage 3  held-out re-execution: four hidden missions run against the submitted stack    0.90

A stage can reserve a share of its score for passing every one of its checks (`all_pass_share`, set by run_eval.py
from reference/protocol.json): stage score = (1 - share) * weighted fraction + share * [all checks passed]. Stage 3
uses it: the fleet has to complete every phase of every held-out mission.

A stage can also be gated (`gates`, stage -> list of reasons): a gated stage scores 0. Stage 3 is gated when a
held-out mission violates the AMCL source rule (amcl_monitor.py): each robot's installed nav2_amcl alone publishes
its map-to-odometry transform and amcl_pose, as TASK.md requires. Raw AMCL accuracy is diagnostic, not a gate.

A check that could not run because a deliverable is missing or broken is recorded with pass 0 and the reason (that is
the submission's fault). Evaluator defects (missing hidden data, a crash inside the evaluator itself) are reported as
`infra_errors` and make main.py raise instead of returning a score.
"""
import hashlib
import json
import math
import os
from pathlib import Path

STAGE_WEIGHTS = {1: 0.05, 2: 0.05, 3: 0.90}
EDITABLE = ('src/mbot', 'src/mbot_follower')
PACKAGES = ('mbot', 'mbot_follower')
DEV_MISSIONS = ('dev_1', 'dev_2')


class Checks:
    def __init__(self):
        self.items = []
        self.infra_errors = []
        self.all_pass_share = {}
        self.gates = {}

    def add(self, cid, stage, weight, value, detail=''):
        v = float(value) if not isinstance(value, bool) else (1.0 if value else 0.0)
        if not math.isfinite(v) or not 0.0 <= v <= 1.0:
            raise ValueError(f'invalid score for {cid}: {value!r}')
        if stage not in STAGE_WEIGHTS or not math.isfinite(float(weight)) or float(weight) < 0:
            raise ValueError(f'invalid stage or weight for {cid}: {stage!r}, {weight!r}')
        self.items.append({'id': cid, 'stage': int(stage), 'weight': float(weight), 'pass': v,
                           'detail': str(detail)[:2000]})
        return v

    def fail_all(self, specs, reason):
        """specs: [(cid, stage, weight)] -> all recorded as failed with the same reason."""
        for cid, stage, weight in specs:
            self.add(cid, stage, weight, 0.0, reason)

    def infra(self, msg):
        self.infra_errors.append(str(msg)[:4000])

    def stage_scores(self):
        out = {}
        for s in STAGE_WEIGHTS:
            its = [c for c in self.items if c['stage'] == s]
            w = sum(c['weight'] for c in its)
            fraction = (sum(c['weight'] * c['pass'] for c in its) / w) if w > 0 else 0.0
            share = self.all_pass_share.get(s, 0.0)
            if not math.isfinite(share) or not 0.0 <= share <= 1.0:
                raise ValueError(f'invalid all-pass share for stage {s}: {share!r}')
            all_passed = 1.0 if its and all(c['pass'] >= 1.0 for c in its) else 0.0
            out[s] = 0.0 if self.gates.get(s) else (1.0 - share) * fraction + share * all_passed
        return out

    def score(self):
        ss = self.stage_scores()
        return sum(STAGE_WEIGHTS[s] * ss[s] for s in STAGE_WEIGHTS)

    def to_json(self):
        ss = self.stage_scores()
        return {'score': self.score(), 'stage_scores': {str(k): v for k, v in ss.items()},
                'stage_weights': {str(k): v for k, v in STAGE_WEIGHTS.items()},
                'all_pass_share': {str(k): v for k, v in self.all_pass_share.items()},
                'gates': {str(k): v for k, v in self.gates.items() if v},
                'checks': self.items, 'infra_errors': self.infra_errors}


def read_json(path):
    def reject_constant(value):
        raise ValueError(f'JSON contains non-finite constant {value}')
    with open(path, encoding='utf-8') as stream:
        return json.load(stream, parse_constant=reject_constant)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')
    tmp.replace(path)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def raise_walk_error(error):
    raise error


def inside(base, relative):
    """Resolve a submission-relative path; None if absolute, traversing or escaping `base` (symlinks resolved)."""
    if not isinstance(relative, str) or not relative or os.path.isabs(relative) or '\\' in relative:
        return None
    if any(part in ('..', '') for part in relative.split('/')):
        return None
    base = Path(base).resolve()
    path = (base / relative).resolve()
    return path if path == base or base in path.parents else None
