"""VM-side evaluator for engineering/multi_robot_convoy_navigation (runs as root after the agent has finished).

  python3 -S run_eval.py --task-dir T --output-dir OUT --reference-dir REF --work W --report R.json

Order: seal the staged reference (moved into the root-only work dir) -> Stage 1/2 checks on the untouched output ->
system-integrity guard -> stop leftover ROS processes -> sandboxed build of mbot + mbot_follower -> the hidden
missions (trusted root trial + sandboxed fleet launch), one after another -> Stage 3 checks -> report.

Exit codes: 0 report written; 3 evaluator infrastructure error (report written with infra_errors).
"""
import argparse
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

GRADER = Path(__file__).resolve().parent
sys.path.insert(0, str(GRADER))

from common import Checks, read_json, sha256, write_json  # noqa: E402

def seal(reference, work):
    """Move the staged reference into the root-only work dir so no other identity can read it."""
    from sandbox import lock_root_only
    work.mkdir(parents=True, exist_ok=True)
    os.chmod(work, 0o700)
    sealed = work / 'reference'
    if sealed.exists():
        shutil.rmtree(sealed)
    try:
        os.rename(reference, sealed)
    except OSError:
        shutil.copytree(reference, sealed, symlinks=True)
        shutil.rmtree(reference, ignore_errors=True)
    if os.geteuid() == 0:
        lock_root_only(work)
        lock_root_only(GRADER)
    return sealed


def load_reference(ref):
    protocol = read_json(ref / 'protocol.json')
    dev = {}
    for mid in protocol['development_missions']:
        p = ref / 'dev_missions' / f'{mid}.json'
        dev[mid] = {'sha256': sha256(p)}
    for mid in protocol['heldout_missions']:
        if not (ref / 'missions' / f'{mid}.json').is_file():
            raise FileNotFoundError(f'missions/{mid}.json')
    for name in ('site.json', 'map.yaml', 'map.pgm'):
        if not (ref / 'site' / name).is_file():
            raise FileNotFoundError(f'site/{name}')
    manifest = read_json(ref / 'project_manifest.json')['files']
    manifest.update(read_json(GRADER.parent / 'public-project-overrides.json'))
    fleetbench = {Path(k).name: v for k, v in manifest.items() if k.startswith('fleetbench/') and k.endswith('.py')}
    return {'protocol': protocol, 'manifest': manifest, 'dev_missions': dev,
            'fleetbench_sha256': dict(sorted(fleetbench.items()))}


def add_heldout_checks(chk, protocol, results, ref, reason=None):
    from fleetbench.scoring import mission_checks
    for mid in protocol['heldout_missions']:
        checks = mission_checks(read_json(ref / 'missions' / f'{mid}.json'))
        rec = (results or {}).get(mid)
        if rec is None or rec.get('status') != 'completed':
            why = reason or (rec or {}).get('reason') or 'not run'
            chk.fail_all([(f's3_{mid}_{cid}', 3, w) for cid, w in checks.items()], why)
            continue
        got = {c['id']: c for c in rec['checks']}
        for cid, w in checks.items():
            c = got.get(cid)
            if c is not None and type(c.get('pass')) is not bool:
                raise ValueError(f'invalid trusted check value: {mid}/{cid}')
            chk.add(f's3_{mid}_{cid}', 3, w, bool(c and c['pass']), c['detail'] if c else 'not evaluated')
    # the AMCL rule: one nav2_amcl per robot provides map -> tb3_i/odom (amcl_monitor.py); a violation in any held-out
    # mission sets S3 to 0
    violations = [f'{mid}: {p}' for mid, rec in (results or {}).items() if rec.get('status') == 'completed'
                  for p in rec.get('amcl_problems', [])]
    judged = [mid for mid, rec in (results or {}).items() if rec.get('status') == 'completed' and 'amcl_ok' in rec]
    if violations:
        chk.gates[3] = violations
    detail = ('; '.join(violations) if violations else
              f'every robot satisfies AMCL TF/pose-source compliance in {len(judged)} mission(s)' if judged else 'not evaluated')
    chk.add('s3_amcl_compliance', 3, 0.0, bool(judged) and not violations, detail)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--task-dir', required=True)
    ap.add_argument('--output-dir', required=True)
    ap.add_argument('--reference-dir', required=True)
    ap.add_argument('--work', required=True)
    ap.add_argument('--report', required=True)
    ap.add_argument('--skip-heldout', action='store_true', help='maintainer tests only: Stage 1/2 without missions')
    ap.add_argument('--missions', help='maintainer tests only: comma-separated held-out missions to run; the others '
                                       'are recorded as not run')
    a = ap.parse_args()
    chk = Checks()
    t0 = time.time()
    timing, extra = {}, {}
    work = Path(a.work)

    def finish(code):
        report = chk.to_json()
        report.update(timing={k: round(v, 1) for k, v in timing.items()}, total_s=round(time.time() - t0, 1), **extra)
        write_json(a.report, report)
        print(json.dumps({'score': report['score'], 'stage_scores': report['stage_scores'],
                          'infra_errors': report['infra_errors']}))
        return code

    try:
        ref = seal(Path(a.reference_dir), work) if Path(a.reference_dir).exists() else work / 'reference'
        R = load_reference(ref)
        chk.all_pass_share = {3: float(R['protocol']['scoring']['stage3_all_pass_share'])}
    except Exception as error:
        chk.infra(f'reference unavailable: {type(error).__name__}: {error}')
        return finish(3)

    from submission import Submission, check_development, check_index, check_packages, check_source_frozen, check_tree
    sub = Submission(a.output_dir)
    if not (sub.out / 'submission.json').is_file():
        chk.fail_all([
            ('s1_index', 1, 1), ('s1_tree', 1, 1), ('s1_source_frozen', 1, 2),
            ('s1_packages', 1, 1), ('s1_build', 1, 3),
            ('s2_run_dev_1', 2, 1), ('s2_run_dev_2', 2, 1),
            ('s2_metrics', 2, 1), ('s2_report', 2, 1),
        ], 'No submission.json: no outcome submitted')
        add_heldout_checks(chk, R['protocol'], None, ref, 'No outcome submitted')
        return finish(0)
    index_ok = check_index(chk, sub)
    check_tree(chk, sub)
    check_source_frozen(chk, sub, R['manifest'])
    packages_ok = check_packages(chk, sub)
    check_development(chk, sub, R)
    timing['stage12_s'] = time.time() - t0

    protocol = R['protocol']
    if a.skip_heldout:
        chk.add('s1_build', 1, 3, False, 'skipped (maintainer run)')
        add_heldout_checks(chk, protocol, None, ref, 'skipped (maintainer run)')
        return finish(0)
    if not (sub.source is not None and packages_ok):
        chk.add('s1_build', 1, 3, False, 'not attempted: the editable packages are missing or invalid')
        add_heldout_checks(chk, protocol, None, ref, 'not run: the editable packages are missing or invalid')
        return finish(0)

    t1 = time.time()
    extra['system_integrity'] = 'fresh separate verification image'
    timing['integrity_s'] = time.time() - t1

    from sandbox import Sandbox
    from heldout import build, run_all
    sandbox = Sandbox()
    try:
        t2 = time.time()
        ok, ws, detail = build(sandbox, sub.source, work)
        timing['build_s'] = time.time() - t2
        chk.add('s1_build', 1, 3, ok, detail[-1500:])
        if not ok:
            add_heldout_checks(chk, protocol, None, ref, 'not run: the submitted packages do not build')
            return finish(0)
        only = a.missions.split(',') if a.missions else None
        t3 = time.time()
        results = run_all(sandbox, ws, [m for m in protocol['heldout_missions'] if only is None or m in only], ref,
                          work)
        timing['heldout_s'] = time.time() - t3
        extra['heldout'] = {mid: {k: v for k, v in rec.items() if k != 'checks'} for mid, rec in results.items()}
        errors = [f"{mid}: {rec.get('reason')}" for mid, rec in results.items() if rec.get('evaluator_error')]
        for e in errors:
            chk.infra(e)
        add_heldout_checks(chk, protocol, results, ref)
        return finish(3 if errors else 0)
    except Exception:
        chk.infra('evaluator crashed: ' + traceback.format_exc()[-3000:])
        return finish(3)
    finally:
        sandbox.cleanup()


if __name__ == '__main__':
    sys.exit(main())
