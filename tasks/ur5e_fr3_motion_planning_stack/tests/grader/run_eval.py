#!/usr/bin/env python3
"""VM-side evaluator entry point (system python3, standard library only).

    python3 run_eval.py --task-dir TASK --output-dir OUT --reference-dir REF --work WORK --report report.json

Order: build the evaluator venv (offline wheels in REF/evaluator_env) -> Stage 1 static checks -> for each robot: start
OUT/bin/bringup_moveit from a new interactive shell, probe it (Stage 1), apply the hidden scenes with
OUT/bin/moveit_apply_scene and probe the planning scene and state validity (Stage 3), stop it -> Stage 2 and Stage 3
MuJoCo/FCL checks (mj_checks.py in the venv) -> commit-order checks -> report.json.
"""
import argparse
import hashlib
import json
import os
import pwd
import shutil
import signal
import subprocess
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import s1_env  # noqa: E402
from common import Checks, UNPRIV_USER, candidate_file, committed_before, deprivilege, kill_group, load_json, popen_candidate, probe_result, ros_env, run
from sandbox import dds_env, lock_root_only  # noqa: E402
from model_bounds import adapt_cell, adapt_moveit, consistency_errors
from ros_services import PROBE_TIMEOUTS
from reference_contract import validate_reference

TASK_NAME = 'ur5e_fr3_motion_planning_stack'
DOMAINS = {'ur5e': 81, 'fr3': 82, 'cell': 83}
GRADER = HERE   # directory the evaluator spawns ros_probe.py / mj_checks.py from (a root-only copy once sealed)


def read_start_state():
    def rd(name, default=None):
        try:
            return open(f'/var/tmp/ale_{TASK_NAME}_{name}').read()
        except FileNotFoundError:
            return default
    epoch = int((rd('start_epoch', '0') or '0').strip() or 0)
    baseline = set((rd('baseline_pkgs', '') or '').split())
    startup = {}
    for line in (rd('startup_sha256', '') or '').splitlines():
        parts = line.split()
        if len(parts) == 2:
            startup[parts[1]] = parts[0]
    return epoch, baseline, startup


def _default_signals():
    # the evaluator itself may run as a background job (nohup ... &), which starts with SIGINT ignored; the submission's
    # processes must get default signal dispositions so that SIGINT really stops them
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGQUIT):
        signal.signal(s, signal.SIG_DFL)


# set once in main(): a world-readable FastDDS profile forcing the UDPv4 loopback transport, so the evaluator's
# probe (root) and the submission's move_group (deprivileged agent identity) can talk over DDS across UIDs.
_DDS_PROFILE = None
_PROBE_LOG_DIR = None


def _live_env(domain, home='/home/user', term=True):
    env = {'HOME': home, 'USER': UNPRIV_USER, 'LANG': 'C.UTF-8', 'TMPDIR': '/tmp',
           'PATH': '/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/usr/local/sbin', 'ROS_DOMAIN_ID': str(domain)}
    if term:
        env['TERM'] = 'dumb'
        env['DISPLAY'] = os.environ.get('DISPLAY', '')
    if _DDS_PROFILE:
        env.update(dds_env(_DDS_PROFILE))
    return env


def probe_env(domain):
    if _PROBE_LOG_DIR is None:
        raise RuntimeError('Evaluator ROS log directory not initialized')
    return {**ros_env(domain), 'ROS_LOG_DIR': _PROBE_LOG_DIR,
            **(dds_env(_DDS_PROFILE) if _DDS_PROFILE else {})}


_SHARE_DIR = None


def pub_readable(src, name):
    """Copy `src` to a world-readable file so a deprivileged submission entry point can read it (used for the hidden
    scene files handed to moveit_apply_scene). Non-secret content only."""
    global _SHARE_DIR
    if _SHARE_DIR is None:
        _SHARE_DIR = f'/var/tmp/ale_live_share_{os.getpid()}'
        os.makedirs(_SHARE_DIR, exist_ok=True)
        os.chmod(_SHARE_DIR, 0o755)
    dst = os.path.join(_SHARE_DIR, name)
    shutil.copyfile(src, dst)
    os.chmod(dst, 0o644)
    return dst


def start_bringup(out, rid, domain, log_path):
    return start_session(out, f'{out}/bin/bringup_moveit {rid}', domain, log_path)


def start_session(out, command, domain, log_path):
    cmd = f'source {out}/setup_env.sh >/dev/null 2>&1; exec {command}'
    log = open(log_path, 'wb')
    # the submission's bringup_moveit runs as the agent's own identity minus new privileges (no sudo/setuid)
    argv = ['bash', '-i', '-c', cmd]
    p = popen_candidate(argv, UNPRIV_USER, env=_live_env(domain), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                         start_new_session=True, preexec_fn=_default_signals)
    return p, log


def domain_procs(domain):
    """PIDs of processes (of any process group) whose environment has ROS_DOMAIN_ID=<domain>."""
    tag = f'ROS_DOMAIN_ID={domain}'.encode()
    me = os.getpid()
    candidate_uid = pwd.getpwnam(UNPRIV_USER).pw_uid
    out = []
    for d in os.listdir('/proc'):
        if not d.isdigit() or int(d) == me:
            continue
        env = []
        for attempt in range(3):
            try:
                with open(f'/proc/{d}/environ', 'rb') as handle:
                    env = handle.read().split(b'\0')
                break
            except (FileNotFoundError, ProcessLookupError):
                break
            except PermissionError:
                try:
                    if os.stat(f'/proc/{d}').st_uid != candidate_uid:
                        break
                    with open(f'/proc/{d}/stat') as handle:
                        state = handle.read().rsplit(')', 1)[1].split()[0]
                    if state in ('Z', 'X'):
                        break
                except (FileNotFoundError, ProcessLookupError):
                    break
                if attempt == 2:
                    raise
                time.sleep(0.01)
        if tag in env:
            out.append(int(d))
    return out


def stop_session(p, domain, grace=20, sig_first=signal.SIGINT):
    """Observe natural shutdown before cleanup; forced group termination is always a failure."""
    deadline = time.monotonic() + grace
    group_stopped = kill_group(p.pid, sig_first=sig_first, grace=grace)
    while True:
        left = domain_procs(domain)
        observed_at = time.monotonic()
        if not left or observed_at >= deadline:
            break
        time.sleep(min(0.5, deadline - observed_at))
    clean = group_stopped and not left and observed_at <= deadline + 1
    for pid in left:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        p.wait(5)
    except subprocess.TimeoutExpired:
        pass
    return clean, left


def sigterm_shutdown(out, command, domain, expected, work, name):
    process, log = start_session(out, command, domain, os.path.join(work, f'{name}_sigterm.log'))
    try:
        rpath = os.path.join(work, f'{name}_sigterm_ready.json')
        status, stdout, stderr = run(
            ['python3', os.path.join(GRADER, 'ros_probe.py'), 'ready', '--robot', 'ur5e',
             '--expected', expected, '--out', rpath], PROBE_TIMEOUTS['ready'], env=probe_env(domain))
        probe_result(rpath, status, stderr, ['ready'])
    finally:
        try:
            clean, left = stop_session(process, domain, sig_first=signal.SIGTERM)
        finally:
            log.close()
    return {'signal': 'SIGTERM', 'clean': clean, 'remaining': left}


def score_shutdown(checks, name, stage, results):
    clean = {item['signal'] for item in results} == {'SIGINT', 'SIGTERM'} and all(
        item['clean'] for item in results)
    checks.add(name, stage, 0.5, clean, 'Independent signal sessions (20 s each; forced cleanup never counts): '
               + json.dumps(results))


def in_project_env(out, domain, command, timeout):
    # the submission's moveit_apply_scene runs deprivileged (agent identity, no new privileges)
    argv = ['bash', '-i', '-c', f'source {out}/setup_env.sh >/dev/null 2>&1; {command}']
    return run(argv, timeout, env=_live_env(domain, term=False), user=UNPRIV_USER)


def score_validity(C, tag, got, labels, cats, weights):
    per = {}
    for index, (label, category) in enumerate(zip(labels, cats)):
        actual = got[index] if index < len(got) else None
        per.setdefault(category, []).append(actual is not None and bool(actual) == label)
    for cat, w in weights.items():
        r = per.get(cat, [])
        n_ok = sum(r)
        need = 1.0      # v4 tightened: labels are deterministic and the reference is exact
        frac = n_ok / len(r) if r else 0.0
        C.add(f'{tag}.moveit_{cat}', 3, w, frac >= need - 1e-12, f'{n_ok}/{len(r)} correct via /check_state_validity (need {need:.0%})')


def live_moveit(C, out, rid, H, work):
    E1 = H['stage1_probe']
    E3 = H['stage3_moveit'][rid]
    domain = DOMAINS[rid]
    s1_specs = [('model', 2), ('limits', 1.5), ('ee_frame', 0.5), ('fk', 3), ('joint_states', 0.5), ('execute', 3)]
    s3_specs = [(f'S3.{rid}.moveit_scene', 3, 1.5), (f'S3.{rid}.moveit_tool', 3, 0.5)] + \
               [(f'S3.{rid}.moveit_{c}', 3, w) for c, w in H['stage3']['moveit_category_weights'].items()]
    exe = os.path.join(out, 'bin', 'bringup_moveit')
    if not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
        C.fail_all([(f'S1.{rid}.{c}', 1, w) for c, w in s1_specs] + [(f'S1.{rid}.shutdown', 1, 0.5)] + s3_specs,
                   'OUT/bin/bringup_moveit missing or not executable')
        return
    p, log = start_bringup(out, rid, domain, os.path.join(work, f'bringup_{rid}.log'))
    shutdown_results = []
    try:
        rpath = os.path.join(work, f'probe1_{rid}.json')
        rc, o, e = run(['python3', os.path.join(GRADER, 'ros_probe.py'), 'stage1', '--robot', rid, '--expected',
                        os.path.join(H['dir'], 'stage1_probe.json'), '--hard-limits',
                        os.path.join(H['dir'], 'stage2.json'), '--out', rpath, '--wait', '240'],
                       PROBE_TIMEOUTS['stage1'], env=probe_env(domain))
        res = probe_result(rpath, rc, e, [name for name, weight in s1_specs])
        got = {c['id']: c for c in res.get('checks', [])}
        for c, w in s1_specs:
            if c in got:
                C.add(f'S1.{rid}.{c}', 1, w, got[c]['pass'], got[c]['detail'])
            else:
                C.add(f'S1.{rid}.{c}', 1, w, 0, res.get('error', 'not run'))
        ready = not res.get('candidate_failure')
        actual = res.get('info', {}).get('validated_limits')
        if actual:
            H['model_limits'][rid] = actual
        adapted = adapt_moveit(H['stage3_moveit'], H['stage1_probe'], H['model_limits'])
        E3 = adapted[rid]
        scene_expected = os.path.join(work, f'scene_requests_{rid}.json')
        json.dump(adapted, open(scene_expected, 'w'))
        # ---- Stage 3, MoveIt side: the submission's scene loader, then read-back and validity probes
        apply = os.path.join(out, 'bin', 'moveit_apply_scene')
        scene_vals, tool_vals = [], []
        got_all, labels, cats, notes = [], [], [], []
        for i, S in enumerate(E3['scenes']):
            if i:
                clean, left = stop_session(p, domain)
                log.close()
                shutdown_results.append({'signal': 'SIGINT', 'clean': clean, 'remaining': left})
                time.sleep(2)
                p, log = start_bringup(out, rid, domain, os.path.join(work, f'bringup_{rid}_scene_{i}.log'))
                ready_path = os.path.join(work, f'ready_{rid}_{i}.json')
                status, stdout, stderr = run(
                    ['python3', os.path.join(GRADER, 'ros_probe.py'), 'ready', '--robot', rid,
                     '--expected', os.path.join(H['dir'], 'stage1_probe.json'), '--out', ready_path],
                    PROBE_TIMEOUTS['ready'], env=probe_env(domain))
                readiness = probe_result(ready_path, status, stderr, ['ready'])
                ready = not readiness.get('candidate_failure')
            labels += S['labels']
            cats += S['categories']
            # the scene file is a legitimate input to the loader, but it lives in the sealed hidden tree; hand the
            # deprivileged moveit_apply_scene a readable copy (its content is not an expected result)
            sp = pub_readable(os.path.join(H['dir'], S['scene_file']), f'live_scene_{rid}_{i}.json')
            if not ready or not (candidate_file(apply) and os.access(apply, os.X_OK)):
                rc, o, e = 1, '', 'move_group unavailable or OUT/bin/moveit_apply_scene missing'
            else:
                rc, o, e = in_project_env(out, domain, f'{apply} {rid} {sp}', 240)
            if rc != 0:
                notes.append(f"{S['scene_id']}: moveit_apply_scene exit {rc}: {(e or o)[-200:]}")
                scene_vals.append(0)
                if S.get('expected_tool'):
                    tool_vals.append(0)
                got_all += [None] * len(S['probe_states'])
                continue
            rpath = os.path.join(work, f'probe3_{rid}_{i}.json')
            rc, o, e = run(['python3', os.path.join(GRADER, 'ros_probe.py'), 'scene', '--robot', rid, '--expected',
                            scene_expected, '--scene-index', str(i), '--out', rpath],
                           PROBE_TIMEOUTS['scene'], env=probe_env(domain))
            r3 = probe_result(rpath, rc, e, ['objects'] + (['tool'] if S.get('expected_tool') else []),
                              state_count=len(S['probe_states']))
            c3 = {c['id']: c for c in r3.get('checks', [])}
            scene_vals.append(c3.get('objects', {}).get('pass', 0))
            notes.append(f"{S['scene_id']}: {c3.get('objects', {}).get('detail', r3.get('error', ''))[:200]}")
            if S.get('expected_tool'):
                tool_vals.append(c3.get('tool', {}).get('pass', 0))
                notes.append(f"tool: {c3.get('tool', {}).get('detail', '')[:120]}")
            sv = (r3.get('info') or {}).get('state_valid') or [None] * len(S['probe_states'])
            got_all += sv
        C.add(f'S3.{rid}.moveit_scene', 3, 1.5, (sum(scene_vals) / len(E3['scenes'])) if scene_vals else 0, ' | '.join(notes))
        C.add(f'S3.{rid}.moveit_tool', 3, 0.5, (sum(tool_vals) / len(tool_vals)) if tool_vals else (1.0 if not any(
            s.get('expected_tool') for s in E3['scenes']) else 0.0), 'attached tool read-back')
        if got_all:
            score_validity(C, f'S3.{rid}', got_all, labels, cats, H['stage3']['moveit_category_weights'])
        else:
            C.fail_all([(f'S3.{rid}.moveit_{c}', 3, w) for c, w in H['stage3']['moveit_category_weights'].items()],
                       '; '.join(notes) or 'no validity results')
    finally:
        clean, left = stop_session(p, domain)
        log.close()
        shutdown_results.append({'signal': 'SIGINT', 'clean': clean, 'remaining': left})
        time.sleep(2)
        shutdown_results.append(sigterm_shutdown(
            out, f'{out}/bin/bringup_moveit {rid}', domain, os.path.join(H['dir'], 'stage1_probe.json'),
            work, f'bringup_{rid}'))
        score_shutdown(C, f'S1.{rid}.shutdown', 1, shutdown_results)
        time.sleep(2)


def seal_evaluator_state(a, notes):
    """Move the hidden reference, the grader code and the evaluator work dir into root-only locations outside the
    agent-writable task tree, so no unprivileged identity (the sandboxed submission code, the agent's own user)
    can read the hidden references or the evaluator's code/scratch, or tamper with them. Returns
    (reference_dir, grader_dir, work_dir). A no-op with a note when not root (local testing)."""
    ref = os.path.abspath(a.reference_dir)
    if os.geteuid() != 0:
        notes.append('evaluator is not running as root: the reference and evaluator state are NOT sealed '
                     '(local test mode); on the VM the evaluator runs as root and seals them')
        os.makedirs(a.work, exist_ok=True)
        return ref, HERE, a.work
    tag = os.getpid()
    secret_ref = f'/var/tmp/ale_ref_{tag}'
    grader = f'/var/tmp/ale_grader_{tag}'
    work = f'/var/tmp/ale_work_{tag}'
    for d in (secret_ref, grader, work):
        shutil.rmtree(d, ignore_errors=True)
    shutil.move(ref, secret_ref)                       # out of the agent-writable task tree
    shutil.copytree(HERE, grader)                      # run the grader from a root-only copy
    os.makedirs(work, exist_ok=True)
    for d in (secret_ref, grader, work):
        lock_root_only(d)
    shutil.rmtree(HERE, ignore_errors=True)            # drop the staged (agent-readable) grader copy
    return secret_ref, grader, work


def pub_venv_dir(a):
    """The public candidate runtime is executable, but not writable, by candidate processes."""
    return f'/var/tmp/ale_venv_{os.getpid()}'


def build_runtimes(ref, work, task_dir, candidate_venv):
    venv = os.path.join(work, 'reference-venv')
    status, stdout, stderr = run(['bash', os.path.join(ref, 'evaluator_env', 'build.sh'), venv], 1200)
    reference_python = os.path.join(venv, 'bin', 'python')
    if status != 0 or not os.path.exists(reference_python):
        raise RuntimeError(f'evaluator venv build failed: {stderr[-1000:]}')
    status, stdout, stderr = run(['/usr/bin/python3.10', '-m', 'venv', candidate_venv], 120)
    candidate_python = os.path.join(candidate_venv, 'bin', 'python')
    if status != 0:
        raise RuntimeError(f'public runtime creation failed: {stderr[-1000:]}')
    runtime = os.path.join(task_dir, 'input', 'runtime_env')
    status, stdout, stderr = run([candidate_python, '-m', 'pip', 'install', '--no-index',
        '--find-links', os.path.join(runtime, 'wheels'), '--require-hashes',
        '-r', os.path.join(runtime, 'requirements.lock')], 1200)
    if status != 0:
        raise RuntimeError(f'public runtime installation failed: {stderr[-1000:]}')
    status, stdout, stderr = run(['chmod', '-R', 'a+rX,go-w', candidate_venv], 60)
    if status != 0:
        raise RuntimeError(f'public runtime permissions failed: {stderr[-1000:]}')
    return reference_python, candidate_python


def dds_env_profile():
    """Write the FastDDS UDPv4-loopback profile to a world-readable path and return it (shared by the evaluator's
    probe and the deprivileged submission move_group so DDS works across UIDs)."""
    p = f'/var/tmp/ale_dds_{os.getpid()}.xml'
    dds_env(p)
    return p


def input_integrity(C, task_dir, ref):
    """The brief forbids modifying anything under IN. Verify the read-only inputs (and software/) against the
    checksums recorded when the task data was assembled; a mismatch means the agent tampered with graded inputs
    (e.g. loosened a JSON schema the evaluator relies on)."""
    man = os.path.join(ref, 'input_sha256.txt')
    if not os.path.exists(man):
        return
    bad, n = [], 0
    for line in open(man):
        line = line.rstrip('\n')
        if not line.strip():
            continue
        h, _, rel = line.partition('  ')
        p = os.path.join(task_dir, rel)
        n += 1
        try:
            hh = hashlib.sha256(open(p, 'rb').read()).hexdigest()
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            bad.append(f'{rel} (missing)')
            continue
        if hh != h:
            bad.append(rel)
    C.add('S1.integrity.inputs', 1, 0.5, n > 0 and not bad,
          f'{len(bad)}/{n} read-only input files changed since staging: {bad[:5]}' if bad
          else f'{n} input/software files match the staged checksums')


def manifest_consistency_errors(path, model_limits):
    try:
        return consistency_errors(load_json(path), model_limits)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ValueError, TypeError, AttributeError):
        return ['Manifest unavailable or malformed for live-model consistency check']


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--task-dir', required=True)
    ap.add_argument('--output-dir', required=True)
    ap.add_argument('--reference-dir', required=True)
    ap.add_argument('--work', required=True)
    ap.add_argument('--report', required=True)
    ap.add_argument('--parts', default='s1,live,s2,s3,git,cell,s4',
                    help='comma list of s1 (static Stage 1), live (MoveIt sessions), s2, s3, git; default: everything')
    a = ap.parse_args()
    parts = set(a.parts.split(','))
    _default_signals()
    out = os.path.abspath(a.output_dir)
    C = Checks()
    t0 = time.time()
    timing = {}
    notes = []
    provenance = {}
    global _DDS_PROFILE, _PROBE_LOG_DIR, GRADER
    try:
        ref, GRADER, work = seal_evaluator_state(a, notes)   # root-only reference / grader / work when we are root
        _PROBE_LOG_DIR = os.path.join(work, 'ros-logs')
        _DDS_PROFILE = dds_env_profile()
        hid = os.path.join(ref, 'hidden')
        H = dict(validate_reference(hid), dir=hid)
        H['model_limits'] = {}
        schemas = os.path.join(a.task_dir, 'input', 'schemas')
        vpy, candidate_python = build_runtimes(ref, work, a.task_dir, pub_venv_dir(a))
        timing['venv'] = time.time() - t0
        # ------------------------------------------------ Stage 1 (static)
        epoch, baseline, startup = 0, set(), {}
        E1 = dict(H['stage1'])
        E1['frame_models'] = {robot: os.path.join(hid, 'ref_models', robot, f'{robot}.xml')
                              for robot in E1['robots']}
        E1['hard_limits'] = {robot: spec['hard_limits'] for robot, spec in
                             load_json(os.path.join(hid, 'stage2.json'))['robots'].items()}
        E1['startup_files'] = startup
        if 's1' in parts:
            stage1_static(C, out, E1, vpy, schemas, epoch, baseline)
        timing['stage1_static'] = time.time() - t0
        # ------------------------------------------------ live MoveIt (Stage 1 + Stage 3 MoveIt side)
        for rid in (('ur5e', 'fr3') if 'live' in parts else ()):
            live_moveit(C, out, rid, H, work)
            timing[f'live_{rid}'] = time.time() - t0
        if 's1' in parts and 'live' in parts:
            errors = manifest_consistency_errors(os.path.join(out, 'environment_manifest.json'), H['model_limits'])
            for item in C.items:
                if item['id'] == 'S1.manifest.robots':
                    item['pass'] = float(bool(item['pass']) and not errors)
                    item['detail'] += '; ' + ('; '.join(errors[:8]) or 'Manifest agrees with both independently validated live models')
        model_limits_path = os.path.join(work, 'model_limits.json')
        json.dump(H['model_limits'], open(model_limits_path, 'w'))
        # ------------------------------------------------ Stage 4: the shared cell, live MoveIt side
        if 'cell' in parts and 'stage4' in H:
            live_cell(C, out, H, work)
            timing['live_cell'] = time.time() - t0
        # ------------------------------------------------ Stage 2 / 3 / 4 (MuJoCo, FCL, submission APIs)
        for st, tmo in (('stage2', 3600), ('stage3', 5400), ('stage4', 5400)):
            if st == 'stage4' and 'stage4' not in H:
                continue
            if st.replace('stage', 's') not in parts:
                continue
            res_p = os.path.join(work, f'{st}_checks.json')
            rc, o, e = run([vpy, os.path.join(GRADER, 'mj_checks.py'), st, '--out-dir', out, '--hidden', hid,
                            '--work', os.path.join(work, st), '--venv-python', candidate_python,
                            '--model-limits', model_limits_path, '--schemas', schemas,
                            '--result', res_p], tmo)
            if rc != 0 or not os.path.exists(res_p):
                raise RuntimeError(f'mj_checks {st} produced no result (rc={rc}): {e[-1500:]}')
            r = load_json(res_p)
            C.extend(r['checks'])
            provenance.update(r.get('provenance', {}))
            for x in r.get('infra_errors', []):
                C.infra(f'{st}: {x}')
            notes += [f'{st}: {x}' for x in r.get('notes', [])]
            timing[st] = time.time() - t0
        if 'git' in parts:
            freeze_checks(C, out)
    except Exception:  # noqa: BLE001
        C.infra(traceback.format_exc()[-4000:])
    rep = C.to_json()
    rep['provenance'] = provenance
    rep['timing_s'] = timing
    rep['parts'] = sorted(parts)
    rep['isolation_notes'] = notes
    json.dump(rep, open(a.report, 'w'), indent=1)
    os.chmod(a.report, 0o644)
    if os.geteuid() == 0:                       # remove the root-only scratch we created (reference/grader/work/venv)
        tag = os.getpid()
        for d in (f'/var/tmp/ale_ref_{tag}', GRADER, f'/var/tmp/ale_work_{tag}', pub_venv_dir(a), _SHARE_DIR):
            if d and d != HERE:
                shutil.rmtree(d, ignore_errors=True)
        if _DDS_PROFILE:
            try:
                os.remove(_DDS_PROFILE)
            except FileNotFoundError:
                pass
    print(json.dumps({'score': rep['score'], 'stage_scores': rep['stage_scores'], 'infra_errors': len(rep['infra_errors'])}))


def live_cell(C, out, H, work):
    """Stage 4, MoveIt side: OUT/bin/bringup_cell <hidden cell> (deprivileged, new interactive shell), then
    cell_probe.py: model, FK of both tips, planning scene, /check_state_validity on labeled states, plan+execute."""
    E4 = adapt_cell(H['stage4'], H['model_limits'])
    E4['model_limits'] = H['model_limits']
    E4['official_limits'] = H['stage1_probe']
    E4['hard_limits'] = {robot: spec['hard_limits'] for robot, spec in
                         load_json(os.path.join(H['dir'], 'stage2.json'))['robots'].items()}
    cell_expected = os.path.join(work, 'cell_requests.json')
    json.dump(E4, open(cell_expected, 'w'))
    domain = DOMAINS['cell']
    W = {'model': 1, 'fk': 1.5, 'scene': 1, 'execute': 2}
    exe = os.path.join(out, 'bin', 'bringup_cell')
    for i, X in enumerate(E4['cells']):
        tag = f"S4.{X['cell_id']}"
        cats_w = E4['category_weights']
        specs = [(f'{tag}.{c}', 4, w) for c, w in W.items()] + [
            (f'{tag}.moveit_{c}', 4, w) for c, w in cats_w.items() if c in X['categories']] + \
                [(f'{tag}.shutdown', 4, 0.5)]
        if not (os.path.isfile(exe) and os.access(exe, os.X_OK)):
            C.fail_all(specs, 'OUT/bin/bringup_cell missing or not executable')
            continue
        cp = pub_readable(os.path.join(H['dir'], X['cell_file']), f"live_cell_{i}.json")
        command = f'{exe} {cp}'
        p, log = start_session(out, command, domain, os.path.join(work, f'bringup_cell_{i}.log'))
        try:
            rpath = os.path.join(work, f'probe_cell_{i}.json')
            rc, o, e = run(['python3', os.path.join(GRADER, 'cell_probe.py'), '--expected', cell_expected,
                            '--cell-index', str(i), '--cell-file', cp, '--out', rpath, '--wait', '240'],
                           PROBE_TIMEOUTS['cell'], env=probe_env(domain))
            res = probe_result(rpath, rc, e, W, state_count=len(X['labels']))
            got = {c['id']: c for c in res.get('checks', [])}
            for c, w in W.items():
                if c in got:
                    C.add(f'{tag}.{c}', 4, w, got[c]['pass'], got[c]['detail'])
                else:
                    C.add(f'{tag}.{c}', 4, w, 0, res.get('error', 'not run'))
            sv = (res.get('info') or {}).get('state_valid')
            per = {}
            for k, (lab, cat) in enumerate(zip(X['labels'], X['categories'])):
                per.setdefault(cat, []).append(sv is not None and k < len(sv) and sv[k] is not None and bool(sv[k]) == lab)
            for cat, w in cats_w.items():
                r = per.get(cat, [])
                if not r:             # a category this cell has no cases of is not examined
                    continue
                need = 1.0      # v4 tightened: labels are deterministic and the reference is exact
                ok = sum(r) / len(r) >= need - 1e-12
                C.add(f'{tag}.moveit_{cat}', 4, w, ok, f'{sum(r)}/{len(r)} correct via /check_state_validity (need {need:.0%})'
                      + ('' if sv is not None else f" | {res.get('error', '')[:200]}"))
        finally:
            clean, left = stop_session(p, domain)
            log.close()
            shutdown_results = [{'signal': 'SIGINT', 'clean': clean, 'remaining': left}]
            time.sleep(2)
            shutdown_results.append(sigterm_shutdown(
                out, command, domain, os.path.join(H['dir'], 'stage1_probe.json'), work, f'bringup_cell_{i}'))
            score_shutdown(C, f'{tag}.shutdown', 4, shutdown_results)
            time.sleep(2)


def stage1_static(C, out, E1, vpy, schemas, epoch, baseline):
    s1_env.check_setup_env(C, out, E1)
    manifest = os.path.join(out, 'environment_manifest.json')
    valid, detail = False, 'missing'
    if candidate_file(manifest):
        status, stdout, stderr = run(
            [vpy, os.path.join(GRADER, 'schema_probe.py'), manifest,
             os.path.join(schemas, 'environment_manifest.schema.json')], 60)
        if status != 0:
            raise RuntimeError(f'Manifest schema probe failed ({status}): {stderr[-1500:]}')
        result = json.loads(stdout)
        if type(result['valid']) is not bool:
            raise RuntimeError('Manifest schema probe returned an invalid decision')
        valid, detail = result['valid'], result['detail']
    C.add('S1.manifest.schema', 1, 0.5, valid, detail)
    if valid:
        s1_env.check_manifest(C, out, E1)
    else:
        C.fail_all([('S1.manifest.robots', 1, 2), ('S1.manifest.versions', 1, 1.5),
                    ('S1.manifest.repositories', 1, 1.5)], 'Manifest cannot be consumed: ' + detail)


def agent_elapsed(out, epoch, t_eval):
    """Wall clock the agent used: from the start() epoch to the last commit of OUT (committer time), capped by the
    moment this evaluation began. Commits dated before the start (or no commits at all) count up to the evaluation."""
    end = float(t_eval)
    rc, o, _ = run(['git', '-c', 'safe.directory=*', '-C', out, 'log', '-1', '--format=%ct'], 60)
    try:
        last = float(o.strip().splitlines()[-1]) if rc == 0 and o.strip() else None
    except ValueError:
        last = None
    if last is not None and epoch <= last <= end:
        end = last
    return max(0.0, end - float(epoch))


def freeze_checks(C, out):
    """Check configuration hashes and ancestry in the delivered Git artifact."""
    import glob as _g
    ok = candidate_file(os.path.join(out, 'stage2/config/thresholds.json'))
    why = 'thresholds match final result hashes' if ok else 'thresholds missing'
    if ok:
        th = os.path.join(out, 'stage2', 'config', 'thresholds.json')
        h = hashlib.sha256(open(th, 'rb').read()).hexdigest()
        metrics = _g.glob(os.path.join(out, 'stage2', 'results', '*', '*', 'metrics.json'))
        if not metrics:
            ok, why = False, 'no final metrics identify the declared thresholds'
        wrong, final_metrics = [], []
        for path in metrics:
            try:
                result = load_json(path)
                matches = isinstance(result, dict) and result.get('thresholds_sha256') == h
                if matches and result.get('diagnostic') is not True:
                    final_metrics.append(os.path.relpath(path, out))
            except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ValueError):
                matches = False
            if not matches:
                wrong.append(path)
        if wrong:
            ok, why = False, f'{len(wrong)} metrics.json record another thresholds_sha256'
    if ok:
        ok, why = committed_before(out, 'stage2/config/thresholds.json', final_metrics)
    C.add('S2.thresholds_frozen', 2, 1, ok, why)
    ok = candidate_file(os.path.join(out, 'stage3/config/benchmark.json'))
    why = 'benchmark settings match summary hash' if ok else 'benchmark settings missing'
    if ok:
        try:
            s = load_json(os.path.join(out, 'stage3', 'results', 'benchmark', 'summary.json'))
            h = hashlib.sha256(open(os.path.join(out, 'stage3', 'config', 'benchmark.json'), 'rb').read()).hexdigest()
            if not isinstance(s, dict) or s.get('benchmark_config_sha256') != h:
                ok, why = False, 'summary.json benchmark_config_sha256 differs from the committed benchmark.json'
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ValueError) as e:
            ok, why = False, f'summary.json: {e}'
    if ok:
        ok, why = committed_before(out, 'stage3/config/benchmark.json', 'stage3/results/benchmark')
    C.add('S3.bench.frozen', 3, 1, ok, why)

if __name__ == '__main__':
    main()
