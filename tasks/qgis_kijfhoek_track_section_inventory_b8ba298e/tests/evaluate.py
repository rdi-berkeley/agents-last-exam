import argparse
import json
import time
from pathlib import Path

from delivery import native_checks, native_layer_check, read_layer
from geometry import evaluate_geometry, load_reference, prepare_submission


WEIGHTS = {'section_f1': 62.5, 'length_f1': 25.0, 'schema': 2.5, 'attributes': 2.5,
           'csv_agreement': 2.5, 'relocated_editable_project': 3.75, 'project_crs': 1.25}


def score_delivery(directory, reference_directory, probe, layer_probe):
    references, area = load_reference(reference_directory)
    features, info = read_layer(Path(directory) / 'spoor.gpkg')
    if not info['ok'] or info['epsg'] != '28992' or not features:
        reason = info.get('reason', 'Wrong CRS or empty readable geometry delivery')
        return {'scores': {name: 0.0 for name in WEIGHTS}, 'details': {'global_format_failure': reason}}
    native_layer = native_layer_check(Path(directory) / 'spoor.gpkg', layer_probe)
    if not native_layer['ok']:
        return {'scores': {name: 0.0 for name in WEIGHTS},
                'details': {'global_format_failure': native_layer['reason'], 'native_layer': native_layer}}
    sections, length_sections, local_errors = prepare_submission(features, area, references)
    invalid_rows = info['invalid_rows']
    section_score, length_score, details = evaluate_geometry(
        references, sections, length_sections, len(invalid_rows) + len(local_errors))
    native_scores, native_details = native_checks(directory, features, info, probe, sections)
    outside = [error for error in local_errors if 'outside_window' in error['reasons']]
    details.update({'native': native_details, 'native_layer': native_layer,
                    'local_section_error_count': len(local_errors), 'local_section_errors': local_errors[:8],
                    'outside_feature_count': len(outside),
                    'outside_examples': outside[:8], 'unreadable_line_count': len(invalid_rows)})
    return {'scores': {'section_f1': section_score, 'length_f1': length_score, **native_scores}, 'details': details}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True)
    parser.add_argument('--reference', default='assets')
    parser.add_argument('--submission', default='/home/user/output')
    arguments = parser.parse_args()
    from qgis.core import QgsApplication
    from qgis_probe import preflight, probe, probe_layer
    start = time.monotonic()
    application = QgsApplication([], False)
    application.initQgis()
    preflight()
    result = score_delivery(arguments.submission, arguments.reference, probe, probe_layer)
    result['elapsed_seconds'] = time.monotonic() - start
    result['weights'] = WEIGHTS
    Path(arguments.output).write_text(json.dumps(result, indent=2, allow_nan=False))
    application.exitQgis()


if __name__ == '__main__':
    main()
