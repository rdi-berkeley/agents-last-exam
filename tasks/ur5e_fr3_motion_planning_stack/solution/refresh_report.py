import io
import json
from pathlib import Path
import sys
import tokenize


def validation_report(output):
    output = Path(output)
    thresholds = json.loads((output / 'stage2/config/thresholds.json').read_text())
    sections = [
        '# Current obstacle-free validation',
        'This report describes the final saved runs, not the superseded pre-identification controller. '
        'All runs use the published models and the delivered controller/configuration. '
        'The hardware-tuned friction feedforward is retained, as required by the shared interface. '
        'These simulations demonstrate implementation behavior, not performance on the inaccessible emulated hardware.',
        '## Thresholds and reproducibility',
        'The original declared thresholds are unchanged. Their engineering rationale is: '
        + thresholds.get('rationale', 'See stage2/config/thresholds.json.'),
        'Controller: `api/controller_api.py`; configurations: `stage2/config/<model_id>.controller.json`; '
        'plant models: `stage2/models/<model_id>/<model_id>.xml`. Physics advances only through mj_step; '
        'the measured arrays and recomputable metrics are retained with every run. '
        'Each metrics.json records the SHA-256 of the declared thresholds.',
    ]
    for robot in ('ur5e', 'fr3'):
        config = json.loads((output / f'stage2/config/{robot}.controller.json').read_text())
        sections.extend([
            f'## {robot}',
            f'Control period: {config["control_period_s"]} s. Gain design: '
            + config.get('extra', {}).get('design', 'See the delivered controller configuration.'),
        ])
        rows = [
            '| Run | Kind | Diagnostic | Result | RMS (rad) | Max (rad) | Final (rad) | Saturation fraction | Contacts |',
            '|---|---|---|---|---:|---:|---:|---:|---:|',
        ]
        details = []
        for path in sorted((output / 'stage2/results' / robot).glob('*/metrics.json')):
            metrics = json.loads(path.read_text())
            aggregate = metrics['aggregate']
            status = 'PASS' if metrics['pass'] else 'FAIL'
            rows.append(
                f'| {metrics["run_id"]} | {metrics["kind"]} | {metrics["diagnostic"]} | {status} | '
                f'{aggregate["rms_error_rad"]:.6g} | {aggregate["max_abs_error_rad"]:.6g} | '
                f'{aggregate["final_error_rad"]:.6g} | {aggregate["saturation_fraction"]:.6g} | '
                f'{aggregate["contact_ticks"]} |')
            relative = path.parent.relative_to(output)
            details.append(f'- `{relative}`: settling time {aggregate["settling_time_s"]}; '
                           f'initial offset {metrics.get("initial_offset_rad", "tracking start")}; '
                           f'failures: {metrics.get("failures", [])}. '
                           f'Plot: `{relative}/plot.png`; samples: `{relative}/timeseries.npz`.')
        sections.append('\n'.join(rows))
        sections.extend(details)
    sections.extend([
        '## Diagnosis and remaining limitations',
        'Several UR5e published-model runs fail the declared thresholds. Unlike the emulated hardware, '
        'that published plant has no unmeasured payload or identified Coulomb friction. Applying the '
        'hardware-tuned friction feedforward to it produces large residual motion; these failures are '
        'retained, not relabeled or removed. No threshold has been relaxed. The no-bias runs are explicitly '
        'diagnostic and do not count as validation runs.',
        'Identification is separate: see `stage2/docs/identification_report.md` and the per-robot identification '
        'JSON for the method, fitted effects and validation-recording statistics. Neither a fit to recordings '
        'nor a nominal-model animation establishes closed-loop performance on the hidden emulated hardware. '
        'That cannot be directly tested with the public inputs; uncertainties include drive lag, stiction, '
        'torque ripple and encoder effects beyond the fitted rigid-body model. '
        'The same API/configuration is delivered for evaluation on those robots.',
        'The fixed-base models weld the hand; no physical hardware safety or real-world calibration is claimed.',
    ])
    return '\n\n'.join(sections) + '\n'


def platform_document(text):
    replacements = {
        'inside the `Ubuntu-22.04` WSL distro': 'inside the Ubuntu 22.04 Linux Task container',
        '~/ale_rmp': '/home/user/output',
        '/home/jixia/ale_rmp': '/home/user/output',
        'one WSL2 machine': 'one Task-image Linux container',
        'needs a display; WSLg': 'needs an X11 display',
        'env -i HOME=$HOME USER=$USER PATH=/usr/local/bin:/usr/bin:/bin bash --noprofile --norc':
            'env -i HOME="$HOME" USER="$USER" OUT="$OUT" PATH=/usr/local/bin:/usr/bin:/bin bash --noprofile --norc',
    }
    lines = [line for line in text.splitlines() if not line.lstrip().startswith('wsl.exe ')]
    text = '\n'.join(lines) + '\n'
    for previous, current in replacements.items():
        text = text.replace(previous, current)
    return text


def identification_program():
    source = Path(__file__).parent / 'solution/stage2_v2/identify.py'
    tokens = tokenize.generate_tokens(io.StringIO(source.read_text()).readline)
    return tokenize.untokenize(token for token in tokens if token.type != tokenize.COMMENT)


def identification_report(output, input_root):
    output, input_root = Path(output), Path(input_root)
    path = output / 'stage2/docs/identification_report.md'
    original = path.read_text().split('\n## Reproducing identification\n')[0]
    sections = [original.rstrip(), Path(__file__).with_name('identification_method.md').read_text()]
    for robot in ('ur5e', 'fr3'):
        recordings = input_root / 'hardware_logs' / robot
        result = json.loads((output / f'stage2/identification/{robot}.json').read_text())
        sections.append(f'### {robot}: recording identity and saved statistics')
        for label, patterns in (('Regression', ('excite_*.npz', 'sweep_*.npz')),
                                ('Delay/lag selection', ('step_*.npz',))):
            files = [path.name for pattern in patterns for path in sorted(recordings.glob(pattern))]
            sections.append(f'{label} under `/home/user/input/hardware_logs/{robot}/`: '
                            + ', '.join(f'`{name}`' for name in files) + '.')
        files = sorted(recordings.glob('validate_*.npz'))
        vectors = result['validation']['nrmse_per_file']
        if len(files) != len(vectors):
            raise ValueError(f'{robot}: validation recording/vector count mismatch')
        sections.append('Joint-vector order: ' + ', '.join(result['joint_names']) + '.')
        for path, vector in zip(files, vectors):
            sections.append(f'`{path.name}`: NRMSE = ' + json.dumps(vector) + '.')
        sections.append(f'Selected delay: {result["delay_ticks"]} ticks. ' + result['method'] + '.')
    return '\n\n'.join(sections) + '\n'


if __name__ == '__main__':
    root = Path(sys.argv[1])
    (root / 'stage2/docs/validation_report.md').write_text(validation_report(root))
    for relative in ('environment_setup.md', 'stage3/README.md', 'stage3/docs/comparison_report.md',
                     'stage3/docs/task6_comparison.md'):
        path = root / relative
        path.write_text(platform_document(path.read_text()))
    path = root / 'stage3/README.md'
    heading = '\n## Fixed-base collision coverage\n'
    original = path.read_text().split(heading)[0]
    path.write_text(original.rstrip() + '\n' + heading + '\n'
                    'The checker supplements generated MuJoCo contacts with signed geometry distances '
                    'between every fixed robot collision geom and every inflated non-floor obstacle. '
                    'Static/static pairs are not emitted by MuJoCo contact generation. Only the named '
                    'floor may contact the fixed base; moving links still collide with the floor. '
                    'Scene-invariant static results are cached per checker and included in state '
                    'reports, edge checks, and the shared A*/RRT endpoint validation. Clearance '
                    'queries include the same non-exempt fixed-base pairs. Changing a scene rebuilds '
                    'the checker. Mesh convex-hull and sampled-edge approximations remain unchanged.\n')
    appendix = Path(__file__).with_name('cell_readme.md').read_text()
    path = root / 'stage4/README.md'
    original = path.read_text().split('\n## Reproducing the cell interfaces\n')[0]
    path.write_text(original.rstrip() + '\n\n' + appendix)
    program = root / 'stage2/identification/tools/identify.py'
    program.parent.mkdir(parents=True, exist_ok=True)
    program.write_text(identification_program())
    (root / 'stage2/docs/identification_report.md').write_text(
        identification_report(root, '/home/user/input'))
