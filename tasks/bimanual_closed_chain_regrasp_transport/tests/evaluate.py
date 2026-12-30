import argparse
import json
import multiprocessing
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    arguments = parser.parse_args()
    started = time.monotonic()
    stage = Path(__file__).resolve().parent
    sys.path.insert(0, str(stage / 'assets/grader'))
    import run_eval
    import sandbox

    work = Path(tempfile.mkdtemp(prefix='bimanual-evaluation-', dir='/var/tmp'))
    work.chmod(0o711)
    reference = run_eval.seal_reference(stage / 'assets/reference', work)
    run_eval.expose_to_participants(work, reference)
    sys.path.insert(0, str(reference / 'grader_code'))
    sys.path.insert(0, str(stage / 'assets'))
    import mujoco
    import numpy
    import scipy
    import yaml
    from bimanual_task.evaluator import grade as grade_module
    from schema_check import load_schema, validate

    if (mujoco.__version__, numpy.__version__, scipy.__version__, yaml.__version__) != ('3.15.0', '2.2.6', '1.15.3', '6.0.3'):
        raise RuntimeError('Simulation stack does not match the supplied reference')
    suite_path = reference / 'suite'
    suite = json.loads((suite_path / 'suite.json').read_text())
    if len(suite['layouts']) != 12 or sum(len(layout['rollouts']) for layout in suite['layouts']) != 48:
        raise RuntimeError('Protected suite schedule is invalid')
    for layout in suite['layouts']:
        directory = suite_path / layout['scene_dir']
        scene = json.loads((directory / 'scene.json').read_text())
        grade_module.load_trusted_model(directory, scene)

    problems = run_eval.scan_output(arguments.output)
    submission = work / 'submission'
    if not problems:
        problems = run_eval.safe_copy_tree(arguments.output / 'submission', submission, run_eval.MAX_SUBMISSION_BYTES, skip_cache=True)
    if not problems:
        try:
            entry_stat = os.lstat(submission / 'participant.py')
        except (FileNotFoundError, NotADirectoryError):
            problems.append('Missing output/submission/participant.py')
        else:
            if not stat.S_ISREG(entry_stat.st_mode):
                problems.append('output/submission/participant.py is not a regular file')
    if problems:
        arguments.report.write_text(json.dumps({'submission_errors': problems, 'wall_s': time.monotonic() - started}))
        return
    sandbox.lock_readonly(submission)
    schema = load_schema(stage / 'assets/plan_schema.json')
    original_check = grade_module.check_plan

    def check_plan(plan, *args, **kwargs):
        errors = validate(plan, schema)
        if errors:
            return {'schema_ok': False, 'arrays_ok': False, 'closed_chain_ok': False, 'edges_ok': False, 'messages': errors[:20]}
        return original_check(plan, *args, **kwargs)

    grade_module.check_plan = check_plan
    multiprocessing.set_start_method('fork', force=True)
    protocol = json.loads((reference / 'protocol.json').read_text())
    grading = protocol['grading']
    cpus = sandbox.available_cpus()
    processes = min(len(cpus), grading['max_procs'])
    if processes < 4:
        raise RuntimeError('Verification requires at least four available CPUs')
    runs = run_eval.ParticipantRuns(processes, cpus, grading, started + 6600, work / 'slots')
    grade_module.run_planning = runs.wrap_planning(grade_module.run_planning)
    grade_module.run_rollout = runs.wrap_rollout(grade_module.run_rollout)
    grade_dir = work / 'grade'
    grade_dir.mkdir(mode=0o711)
    try:
        worker = reference / 'grader_code/bimanual_task/evaluator/worker.py'
        for index, slot in enumerate(runs.slots):
            probe = subprocess.run(
                slot.prefix(cpu=cpus[index], cpu_s=30, mem_mb=16384, nproc=512, fsize_mb=512)
                + [protocol['participant_python'], '-I', '-c',
                   'import pathlib, sys, mujoco, numpy, scipy, yaml; import pddlstream.algorithms.downward; pathlib.Path(sys.argv[1]).read_bytes()',
                   str(worker)],
                cwd=work, env=slot.env('preflight'), capture_output=True, text=True, timeout=60,
            )
            if probe.returncode:
                raise RuntimeError('Participant worker environment is unusable: ' + probe.stderr[-3000:])
        report = grade_module.grade(
            submission, suite_path, grade_dir, protocol['participant_python'], procs=processes,
            budget_s=grading['planning_budget_s'], cpu_factor=grading['planning_cpu_factor'],
            rollout_cpu_s=grading['rollout_cpu_s'], rollout_wall_s=grading['rollout_wall_s'],
            deadline_s=6600 - (time.monotonic() - started), log=run_eval.log,
        )
        report['wall_s'] = time.monotonic() - started
        arguments.report.write_text(json.dumps(report))
    finally:
        runs.cleanup()


if __name__ == '__main__':
    main()
