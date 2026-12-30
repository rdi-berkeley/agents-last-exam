import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tarfile
import time
import sys

from ale_verify import CheckResult, Verification
from scoring import STAGE_WEIGHTS, normalize_checks, repository_evidence, stage_scores, unavailable_checks, unpack_output
from image_evidence import select_images
from source_evidence import implementation_evidence
from provenance import PROVENANCE_NAMES, record_provenance
from integrity import inspect_and_restore

OUTPUT = Path('/home/user/output')
STAGE_FILES = {
    1: ['environment_setup.md', 'verification.md', 'environment_manifest.json', 'setup_env.sh'],
    2: ['stage2/docs/provenance.md', 'stage2/docs/model_consistency_report.md',
        'stage2/docs/validation_report.md', 'stage2/docs/identification_report.md',
        'stage2/config/thresholds.json', 'api/controller_api.py',
        'stage2/identification/ur5e.json', 'stage2/identification/fr3.json',
        'stage2/results/ur5e/fk_comparison.json', 'stage2/results/fr3/fk_comparison.json',
        'stage2/models/ur5e/model_info.json', 'stage2/models/fr3/model_info.json'],
    3: ['stage3/README.md', 'stage3/docs/comparison_report.md', 'api/planner_api.py',
        'stage3/config/benchmark.json', 'stage3/results/benchmark/summary.json',
        'stage3/results/regression_ur5e.json', 'stage3/results/regression_fr3.json'],
    4: ['stage4/README.md'],
}
RUBRICS = {
    1: 'Reproducible shell commands; actual initial-environment inspection; source/conflict resolution; '
       'commands, exit status and relevant live-query evidence; one actual RViz view per robot '
       'when a GUI is available. This image provides X11; omission requires concrete evidence '
       'that it was unavailable and clear disclosure of remaining visual checks. '
       'An empty desktop is not a robot view. The output must be a Git project.',
    2: 'Per-parameter physical provenance, model conventions and FK comparisons; one shared arbitrary-n '
       'controller with a reusable trajectory interface; meaningful threshold rationale; saved holding '
       'and tracking evidence and plots, failures and uncertainties disclosed; identification methodology '
       'and validation statistics supported by the supplied synthetic-hardware data. Do not grade git chronology.',
    3: 'One shared A* and one shared RRT, not robot-specific copies, implementing the specified algorithms; '
       'authored lazy sparse lattice A* with axis neighbors, exact cell-corner connectors and an admissible '
       'heuristic; standard RRT with uniform samples, goal bias, nearest-neighbor steering and validated '
       'extensions and exact-goal connections, not a different search yielding similar paths; '
       'documented collision exemptions and swept-geometry subdivision; geometric approximations/disagreements '
       'disclosed. Only floor contact with the fixed base is exempt: non-floor obstacle collisions with '
       'fixed bases must be checked. Disclosing their omission is a material unmet collision requirement, '
       'not a complete implementation; use the independent static-base behavior checks as evidence. '
       'Reproducible commands; fair comparison supported by actual scenarios, seeds, budgets, '
       'path statistics, failures and full-robot visualizations. Do not grade git chronology.',
    4: 'Reproducible commands for all cell interfaces, a clear and technically justified account of collision '
       'rules and exemptions including arm-against-arm checks, edge subdivision, and the coordinated planner. '
       'Non-floor obstacle/fixed-base and cross-robot base/base collisions must be checked; only '
       'floor/fixed-base contact is exempt. A disclosed restriction forbidding otherwise supported cell '
       'placements does not satisfy these rules. Use the independent static-base behavior checks; a '
       'material omission cannot receive complete documentation credit merely because it is disclosed.',
}


def extract_evidence(output, stage, destination, checks):
    sections = []
    for relative in STAGE_FILES[stage]:
        path = output / relative
        if not path.is_file():
            sections.append(f'{relative}: MISSING')
            continue
        with path.open('rb') as handle:
            content = handle.read(16000)
        sections.append(f'FILE {relative}; bytes={path.stat().st_size}; first 16000 bytes:\n'
                        + content.decode('utf-8', errors='replace'))
    if stage in (2, 3):
        sections.append(implementation_evidence(output, stage))
    sections.append('Independent runtime checks:\n' + json.dumps(
        [item for item in checks if item['stage'] == stage], ensure_ascii=False))
    sections.append('Independent Git working-tree check: ' + json.dumps(repository_evidence(output)))
    images = []
    roots = {1: ['verification'], 2: ['stage2/results'], 3: ['stage3/figures'], 4: []}[stage]
    selected, discovery = select_images(output, roots, '\n\n'.join(sections), stage=stage)
    sections.append(f'Image evidence: selected {len(selected)}; discovery={json.dumps(discovery)}; '
                    'stage-relevant documented paths and robot-stratified selection. '
                    'Unselected or unsearched images are not evidence of missing deliverables.')
    for index, path in enumerate(selected):
        from PIL import Image
        try:
            with Image.open(path) as image:
                image.thumbnail((1280, 960))
                target = destination.parent / f'stage{stage}-image{index}.png'
                image.convert('RGB').save(target)
                images.append(str(target))
                sections.append(f'Image {index}: {path.relative_to(output)}')
        except (OSError, ValueError) as error:
            if isinstance(error, OSError) and error.errno is not None:
                raise
            sections.append(f'Unreadable image: {path.relative_to(output)}')
    destination.write_text('\n\n'.join(sections))
    return [str(destination)] + images


def evaluate_runtime(stage, output, work):
    subprocess.run(['bash', str(stage / 'restore_runtime.sh')], check=True, timeout=900)
    grader = work / 'grader'
    reference = work / 'reference'
    shutil.copytree(stage / 'grader', grader)
    shutil.copyfile(stage / 'scoring.py', grader / 'scoring.py')
    shutil.copytree(stage / 'assets/reference', reference)
    report = work / 'runtime-report.json'
    environment = dict(os.environ, PATH='/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin',
                       OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1', MKL_NUM_THREADS='1')
    started = time.monotonic()
    with (work / 'runtime.log').open('w') as log:
        subprocess.run(['/usr/bin/python3.10', str(grader / 'run_eval.py'),
                        '--task-dir', '/home/user', '--output-dir', str(output),
                        '--reference-dir', str(reference), '--work', str(work / 'runtime'),
                        '--report', str(report)], check=True, timeout=6500,
                       env=environment, stdout=log, stderr=subprocess.STDOUT)
    result = json.loads(report.read_text())
    result['wall_seconds'] = time.monotonic() - started
    return result


def main():
    stage = Path(__file__).resolve().parent
    sys.path.insert(0, str(stage / 'grader'))
    from reference_contract import validate_reference
    validate_reference(stage / 'assets/reference/hidden')
    work = Path(tempfile.mkdtemp(prefix='motion-verify-'))
    catalogue = json.loads((stage / 'catalogue.json').read_text())
    verification = Verification()
    integrity = inspect_and_restore()
    present = OUTPUT.is_dir() and any(OUTPUT.iterdir())
    delivery_error = None
    if present:
        try:
            unpack_output(OUTPUT)
        except (ValueError, EOFError, tarfile.TarError) as error:
            present = False
            delivery_error = str(error)
    report = evaluate_runtime(stage, OUTPUT, work) if present else {'checks': []}
    if present:
        report['checks'].extend(integrity)
    checks = normalize_checks(report, catalogue) if present else unavailable_checks(catalogue)
    if delivery_error:
        for item in checks:
            item['detail'] = 'Unusable project archive: ' + delivery_error
    for item in checks:
        if 'success' in item:
            verification.stat('success.' + item['id'], int(item['success']))
        if item['id'] in PROVENANCE_NAMES:
            metadata_passed = bool(item['pass'])
            item['pass'] = record_provenance(verification, item, report.get('provenance', {}).get(item['id']), work)
            if metadata_passed:
                item['detail'] = 'Model metadata checks and semantic physical-provenance judgment; see named criterion'
        else:
            verification.check(item['id'], CheckResult(item['pass'], item['detail']), weight=item['weight'])
    documentation = {}
    for number in STAGE_WEIGHTS:
        name = f'S{number}.documentation'
        if not present or not any((OUTPUT / path).is_file() for path in STAGE_FILES[number]):
            verification.check(name, CheckResult(0.0, 'Required documentation missing'))
            documentation[number] = 0.0
            continue
        files = extract_evidence(OUTPUT, number, work / f'stage{number}.txt', checks)
        result = verification.judge(
            'llm', name,
            prompt='Judge the substantive public deliverable requirements below, not writing style, filenames '
                   'beyond the stated interfaces, implementation preferences, or process. Evidence includes '
                   'bounded file excerpts and independent runtime checks; do not treat omitted tails as missing '
                   'content. Where the stage requires shared algorithms, inspect the implementation modules '
                   'and import/call relationships, not only API facades or successful paths. Dispatch to two '
                   'robot-specific algorithm copies is not one shared algorithm. Grade only this stage. '
                   'Unused legacy modules alone do not establish robot-specific copies in the delivered entry points. '
                   'Claims alone do not establish technical correctness. Accept equivalent implementations '
                   'and module layouts. '
                   + RUBRICS[number],
            files=files,
            rubric={
                'absent': {'score': 0.0, 'description': 'Missing, placeholder, or materially unsupported deliverables.'},
                'partial': {'score': 0.5, 'description': 'Substantial work, but a material required aspect is missing or wrong.'},
                'complete': {'score': 1.0, 'description': 'All substantive requirements supported, with reproducible evidence.'},
            },
        )
        documentation[number] = result
    scores = stage_scores(checks, documentation)
    for number, score in scores.items():
        verification.check(f'stage{number}', CheckResult(score, 'Weighted signed stage score, clamped to [0,1]'))
    verification.stat('runtime_seconds', report.get('wall_seconds', 0.0))
    verification.aggregate('overall', inputs=[f'stage{number}' for number in STAGE_WEIGHTS],
                           weights={f'stage{number}': weight for number, weight in STAGE_WEIGHTS.items()})
    verification.write()


if __name__ == '__main__':
    main()
