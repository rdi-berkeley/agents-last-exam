import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cwb_eval.s1 import expected_config, selected_case_names
from cwbench.config import derived, load_config
from cwbench.mesh import ogrid_parameters
from scoring import WEIGHTS, supporting_evidence
from starter import completion_gates


class Stage1DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='stage1-delivery-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.first = self.root / 'stage1'
        self.names = [f're{reynolds:03}_{level}' for reynolds in (20, 100)
                      for level in ('L0', 'L1', 'L2', 'L3', 'L4')]
        self.names += ['re100_L1_dthalf', 're020_L1_span0.25', 're020_L1_span2.5']
        self.observed = {}
        configurations = {}
        base = load_config()
        for name in self.names:
            (self.first / 'cases' / name).mkdir(parents=True)
            configuration = expected_config(name, base)
            configurations[name] = configuration
            physics = derived(configuration)
            self.observed[name] = {'level': configuration['mesh']['level'],
                                   'Re': configuration['physics']['Re'],
                                   'n_cells': ogrid_parameters(configuration)['n_cells'],
                                   'dt_s': physics['dt'], 'span_m': physics['span']}
            self.write_report(name, {'mesh_ok': True, 'n_cells': self.observed[name]['n_cells']})
        self.metrics = {'cases': copy.deepcopy(self.observed), 'best_estimate': {
            're020': {field: {'uncertainty_rel': .01} for field in ('Cd', 'dp_front_rear_pa')},
            're100': {field: {'uncertainty_rel': .01} for field in
                      ('Cd_mean', 'Cl_rms_fluct', 'St', 'dp_front_rear_mean_pa')}}}
        self.write_metrics()
        cached_config = patch('scoring.expected_config', side_effect=lambda name, base: configurations[name])
        cached_config.start()
        self.addCleanup(cached_config.stop)
        for name, value in (('resolved_configuration', {'isolated': True}),
                            ('refinement_checks', {'isolated': True}),
                            ('check_manifest', (True, {})), ('load_config', base)):
            substitute = patch('scoring.' + name, return_value=value)
            substitute.start()
            self.addCleanup(substitute.stop)

    def write_metrics(self):
        (self.first / 'metrics.json').write_text(json.dumps(self.metrics))

    def write_report(self, name, record):
        path = self.first / 'mesh_checks' / (name + '.json')
        path.parent.mkdir(exist_ok=True)
        if record is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(record if isinstance(record, str) else json.dumps(record))

    def score(self):
        return supporting_evidence(self.root, self.observed, {})[:2]

    def test_every_selected_case_has_metadata_and_report_checks(self):
        checks, delivery = self.score()
        self.assertEqual(set(selected_case_names(self.first)), set(self.names))
        for name in self.names:
            self.assertTrue(checks['stage1'][name + '.metadata'])
            self.assertTrue(checks['stage1'][name + '.mesh_check'])
        self.assertEqual(delivery['stage1'], 1.0)

    def test_every_case_class_accepts_equivalent_correct_reports(self):
        for name in self.names:
            count = self.observed[name]['n_cells']
            records = [
                {'mesh_ok': True, 'n_cells': float(count), 'annotations': {'success': False}},
                {'checkMesh': {'status': 'passed', 'num_cells': count}},
                {'Mesh Check': {'Result': 'Mesh OK', 'Cell Count': str(count)}},
                {'checkMesh_output': f'cells: {count}\nMesh OK.'},
            ]
            for record in records:
                with self.subTest(case=name, record=record):
                    self.write_report(name, record)
                    checks, delivery = self.score()
                    self.assertTrue(checks['stage1'][name + '.mesh_check'])
                    self.assertEqual(delivery['stage1'], 1.0)
            self.write_report(name, {'mesh_ok': True, 'n_cells': count})

    def test_report_mutations_only_remove_corresponding_delivery_credit(self):
        original_checks, original_delivery = self.score()
        count_checks = len(original_checks['stage1'])
        for name in self.names:
            count = self.observed[name]['n_cells']
            invalid = {
                'absent': None,
                'invalid_json': '{',
                'nonfinite_json': '{"mesh_ok":true,"n_cells":NaN}',
                'failed': {'mesh_ok': False, 'n_cells': count},
                'wrong_count': {'mesh_ok': True, 'n_cells': count + 1},
                'boolean_count': {'mesh_ok': True, 'n_cells': True},
                'empty': {},
                'wrong_shape': [],
                'conflicting_legacy': {'status': 'passed', 'num_cells': count, 'result': 'failed'},
            }
            for label, record in invalid.items():
                with self.subTest(case=name, mutation=label):
                    self.write_report(name, record)
                    checks, delivery = self.score()
                    changed = [key for key in checks['stage1']
                               if checks['stage1'][key] != original_checks['stage1'][key]]
                    self.assertEqual(changed, [name + '.mesh_check'])
                    self.assertAlmostEqual(delivery['stage1'], 1 - 1 / count_checks)
                    for stage in ('overall', 'stage2', 'stage3'):
                        self.assertEqual(checks[stage], original_checks[stage])
                        self.assertEqual(delivery[stage], original_delivery[stage])
                    complete = {'stage1': 1.0, 'stage2': 1.0, 'stage3': 1.0}
                    gates = completion_gates({**complete, 'stage1': delivery['stage1'], 'overall': 1.0},
                                             1.0, complete)
                    self.assertEqual(gates['S2.a.files'], 1.0)
                    self.assertEqual(gates['S3.a.reported'], 1.0)
                    scores = {key: gates.get(key, 1.0) for key in WEIGHTS}
                    self.assertEqual([key for key, value in scores.items() if value != 1], ['S1.a.inputs'])
                    self.assertAlmostEqual(sum(WEIGHTS[key] * (1 - score) for key, score in scores.items()),
                                           WEIGHTS['S1.a.inputs'] / count_checks)
            self.write_report(name, {'mesh_ok': True, 'n_cells': count})

    def test_missing_metrics_cannot_hide_a_submitted_case_report(self):
        original = copy.deepcopy(self.metrics)
        for name in self.names:
            with self.subTest(case=name):
                self.metrics = copy.deepcopy(original)
                del self.metrics['cases'][name]
                self.write_metrics()
                self.write_report(name, None)
                checks, delivery = self.score()
                self.assertFalse(checks['stage1'][name + '.metadata'])
                self.assertFalse(checks['stage1'][name + '.mesh_check'])
                self.assertLess(delivery['stage1'], 1)
                self.write_report(name, {'mesh_ok': True, 'n_cells': self.observed[name]['n_cells']})

    def test_half_step_and_span_metadata_are_not_exempt(self):
        for name in self.names[-3:]:
            for field in ('level', 'Re', 'n_cells', 'dt_s', 'span_m'):
                with self.subTest(case=name, field=field):
                    original = self.metrics['cases'][name][field]
                    self.metrics['cases'][name][field] = 'incorrect'
                    self.write_metrics()
                    checks, _ = self.score()
                    self.assertFalse(checks['stage1'][name + '.metadata'])
                    self.assertTrue(checks['stage1'][name + '.mesh_check'])
                    self.metrics['cases'][name][field] = original
            self.write_metrics()

    def test_native_observed_cell_count_is_used_for_all_case_classes(self):
        for name in ('re020_L1', 're100_L1', *self.names[-3:]):
            with self.subTest(case=name):
                self.observed[name]['n_cells'] += 4
                self.metrics['cases'][name]['n_cells'] = self.observed[name]['n_cells']
                self.write_metrics()
                checks, _ = self.score()
                self.assertFalse(checks['stage1'][name + '.mesh_check'])
                self.write_report(name, {'mesh_ok': True, 'n_cells': self.observed[name]['n_cells']})
                checks, _ = self.score()
                self.assertTrue(checks['stage1'][name + '.mesh_check'])

    def test_no_case_directories_do_not_receive_raw_case_credit(self):
        for name in self.names:
            (self.first / 'cases' / name).rmdir()
        checks, _ = self.score()
        self.assertFalse(checks['stage1']['raw_cases'])
        self.assertFalse(any(key.endswith('.mesh_check') for key in checks['stage1']))


if __name__ == '__main__':
    unittest.main(verbosity=2)
