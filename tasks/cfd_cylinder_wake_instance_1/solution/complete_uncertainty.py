import argparse
import json
import math
from pathlib import Path


HEADING = '## Stage 2 quantified statistical uncertainty'


def uncertainty_record(reference):
    values = {}
    for target, source in (('nu_rel', 'crb_std_Re_rel'), ('a_rel', 'crb_std_a_rel')):
        value = reference[source]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f'Invalid supplied uncertainty: {source}')
        values[target] = value
    values['kind'] = 'local statistical Cramer-Rao lower bound'
    values['basis'] = (
        'Precomputed OpenFOAM-12 CFD feature sensitivities and Fisher information; '
        'covariance from 100 realizations of the published Gaussian observation noise '
        f'and {reference["phase_windows"]} shifted training windows for unknown wake phase. '
        'First-order propagation through nu = U_ref D / Re preserves relative standard uncertainty. '
        'These are local statistical lower bounds, not achieved estimator standard deviations '
        'or total-error confidence intervals; discretization and model bias are excluded.'
    )
    return values


def merge_uncertainty(record, uncertainty):
    existing = record.setdefault('uncertainty', {})
    if not isinstance(existing, dict):
        raise ValueError('Existing uncertainty must be an object')
    for field, value in uncertainty.items():
        if field in existing and existing[field] != value:
            raise ValueError(f'Conflicting existing uncertainty: {field}')
        existing[field] = value


def complete_delivery(output, source):
    output, source = Path(output), Path(source)
    parameter_path = output / 'stage2/estimated_parameters.json'
    summary_path = output / 'results.json'
    report_path = output / 'report.md'
    reference = json.loads(source.read_text())
    parameters = json.loads(parameter_path.read_text())
    summary = json.loads(summary_path.read_text())
    report = report_path.read_text()
    rows = []
    for experiment, estimate in sorted(parameters['experiments'].items()):
        uncertainty = uncertainty_record(reference[experiment])
        merge_uncertainty(estimate, uncertainty)
        merge_uncertainty(summary['stage2'][experiment], uncertainty)
        rows.append(f'| {experiment} | {uncertainty["nu_rel"]:.12g} | {uncertainty["a_rel"]:.12g} |')
    section = '\n'.join([
        HEADING,
        '',
        'The parameter file and results summary report the following dimensionless relative '
        'statistical uncertainty bounds. They are the precomputed local Cramer-Rao results '
        'of the CFD identifiability study referenced in the Stage 2 methods, not newly fitted '
        'error bars or total uncertainty estimates.',
        '',
        '| Experiment | nu_rel | a_rel |',
        '|---|---:|---:|',
        *rows,
        '',
        'The study uses local feature sensitivities from the L1 Reynolds-number grid and '
        'the additional amplitude runs, with feature covariance combining 100 realizations '
        'of the published Gaussian observation noise and shifted training windows for '
        'unknown wake phase. The inverse Fisher information supplies the local parameter '
        'variance bounds. For fixed U_ref and D, nu = U_ref D / Re gives '
        'std(nu)/nu = std(Re)/Re to first order; the reported nu_rel therefore retains '
        'the supplied relative Reynolds-number bound, while a_rel is retained directly.',
        '',
        'These values quantify the statistical identifiability floor only. They do not '
        'assert that the fitted estimator attains this floor, and they exclude systematic '
        'CFD discretization and model bias. As the Stage 2 method already notes, working-mesh '
        'discretization dominates the noise-limited uncertainty; the final L3 revalidation '
        'addresses model fidelity but does not turn these bounds into total-error bars. '
        'No total-error confidence interval is claimed. The serialized kind and basis '
        'fields distinguish these statistical bounds from Stage 1 mesh/GCI uncertainties.',
        '',
    ])
    if HEADING in report:
        if not report.endswith(section):
            raise ValueError('Conflicting existing uncertainty report section')
    else:
        report += '\n' + section
    parameter_text = json.dumps(parameters, indent=2, allow_nan=False) + '\n'
    summary_text = json.dumps(summary, indent=2, allow_nan=False) + '\n'
    parameter_path.write_text(parameter_text)
    summary_path.write_text(summary_text)
    report_path.write_text(report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    arguments = parser.parse_args()
    complete_delivery(arguments.output, arguments.source)
