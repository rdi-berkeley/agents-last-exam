import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from cwbench import case
from cwbench.config import load_config
from cwb_eval.numerics import numerical_errors
from cwb_eval.physical_boundary import entries
from cwb_eval.stage3_numerics import declared_numerics
from cwb_eval import s3
from delivery_metadata import mesh_report_ok


class DeclaredNumericsTests(unittest.TestCase):
    def declare(self, payload, scenario='D1'):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'stage3').mkdir()
            (root / 'stage3/per_case_metrics.json').write_text(json.dumps(payload))
            (root / 'report.md').write_text('## Controller design\nLUST with three correctors.')
            return declared_numerics(root, scenario, load_config())

    def test_omission_and_empty_objects_select_published_defaults(self):
        for payload in ({}, {'numerics': {}}, {'scenarios': {'D1': {'numerics': {}}}}):
            result = self.declare(payload)
            self.assertEqual(result['errors'], [])
            self.assertEqual(result['settings'], load_config()['numerics'])

    def test_global_and_local_recursive_precedence(self):
        payload = {'numerics': {'div_U': 'Gauss LUST grad(U)', 'piso': {'nCorrectors': 3},
                                'p_solver': {'maxIter': 400, 'relTol': .01}},
                   'scenarios': {'D1': {'numerics': {'piso': {'nCorrectors': 4}}},
                                 'D1_L2': {'numerics': {'dt': .0007}}}}
        for scenario, correctors in [('D1', 4), ('D2', 3), ('D1_L2', 3)]:
            result = self.declare(payload, scenario)
            self.assertEqual(result['errors'], [])
            self.assertEqual(result['settings']['piso']['nCorrectors'], correctors)
            self.assertEqual(result['settings']['p_solver']['maxIter'], 400)
            self.assertEqual(result['settings']['p_solver']['relTol'], .01)
            self.assertEqual(result['settings']['div_U'], 'Gauss LUST grad(U)')

    def test_numeric_strings_and_switches_normalize_without_losing_options(self):
        result = self.declare({'numerics': {'piso': {'nCorrectors': '4.0', 'momentumPredictor': 'off'},
                                           'write_precision': '14.0', 'U_solver': {'maxIter': '500'}}})
        self.assertEqual(result['errors'], [])
        self.assertEqual(result['settings']['piso']['nCorrectors'], 4)
        self.assertIs(result['settings']['piso']['momentumPredictor'], False)
        self.assertEqual(result['settings']['write_precision'], 14)
        self.assertEqual(result['settings']['U_solver']['maxIter'], '500')

    def test_shared_validator_keeps_existing_implicit_piso_defaults(self):
        settings = copy.deepcopy(load_config()['numerics'])
        settings['piso'] = {'nCorrectors': 3}
        self.assertEqual(numerical_errors(settings), [])
        settings['piso']['momentumPredictor'] = None
        self.assertTrue(numerical_errors(settings))

    def test_all_literal_solver_and_piso_options_reach_dictionaries(self):
        overrides = {
            'piso': {'nCorrectors': 4, 'nNonOrthogonalCorrectors': 1, 'momentumPredictor': 'off',
                     'pRefCell': 17, 'pRefValue': 0, 'consistent': True},
            'p_solver': {'solver': 'PCG', 'preconditioner': {'preconditioner': 'DIC'},
                         'minIter': 1, 'maxIter': 300, 'relTol': .02, 'final_tolerance': 2e-8},
            'p_final_solver': {'maxIter': 600, 'tolerance': 3e-8, 'relTol': 0},
            'U_solver': {'solver': 'smoothSolver', 'smoother': 'symGaussSeidel', 'nSweeps': 2,
                         'tolerance': 1e-10, 'maxIter': 500},
        }
        result = self.declare({'numerics': overrides})
        self.assertEqual(result['errors'], [])
        config = load_config()
        config['numerics'] = result['settings']
        dictionary = entries(case.fv_solution(config))
        piso = entries(dictionary['PISO'])
        self.assertEqual(piso['momentumPredictor'], 'false')
        for field in ('nCorrectors', 'nNonOrthogonalCorrectors', 'pRefCell', 'pRefValue'):
            self.assertEqual(float(piso[field]), overrides['piso'][field])
        self.assertEqual(piso['consistent'], 'true')
        solvers = entries(dictionary['solvers'])
        pressure = entries(solvers['p'])
        final = entries(solvers['pFinal'])
        velocity = entries(solvers['U'])
        self.assertEqual(entries(pressure['preconditioner']), {'preconditioner': 'DIC'})
        self.assertNotIn('final_tolerance', pressure)
        self.assertEqual(float(pressure['maxIter']), 300)
        self.assertEqual(float(final['maxIter']), 600)
        self.assertEqual(float(final['tolerance']), 3e-8)
        self.assertEqual(float(final['relTol']), 0)
        self.assertEqual(final['preconditioner'], pressure['preconditioner'])
        self.assertEqual(velocity['solver'], 'smoothSolver')
        self.assertEqual(float(velocity['nSweeps']), 2)
        self.assertEqual(float(velocity['tolerance']), 1e-10)

    def test_invalid_declarations_do_not_fall_back_to_defaults(self):
        invalid = [None, [], 5, {'dt': .01}, {'dt': True}, {'ddt': 'Euler'},
                   {'div_U': 'Gauss upwind'}, {'laplacian': 'Gauss linear uncorrected'},
                   {'piso': []}, {'piso': {'nCorrectors': 1}}, {'piso': {'nCorrectors': 2.5}},
                   {'piso': {'nNonOrthogonalCorrectors': -1}}, {'piso': {'momentumPredictor': 'maybe'}},
                   {'piso': {'nCorrectors': True}}, {'p_solver': {'final_tolerance': 2e-6}},
                   {'p_final_solver': {'tolerance': 0}}, {'p_final_solver': []},
                   {'p_solver': {'solver': 'GAMG; #codeStream'}}, {'U_solver': {'maxIter': None}},
                   {'U_solver': {'preconditioner': {'#include': 'bad'}}},
                   {'U_solver': {'tolerance': '1e999'}}, {'write_precision': True},
                   {'write_format': 'invalid'}, {'unknown': 'ignored'}]
        for overrides in invalid:
            for payload in ({'numerics': overrides}, {'scenarios': {'D1': {'numerics': overrides}}}):
                with self.subTest(payload=payload):
                    self.assertTrue(self.declare(payload)['errors'])
        settings = copy.deepcopy(load_config()['numerics'])
        settings['p_solver']['tolerance'] = float('inf')
        self.assertTrue(numerical_errors(settings))

    def test_native_candidate_failure_is_not_an_infrastructure_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            def fail(work, name, scenario, level, numerics=None):
                folder = work / f'base_{name}_{level}'
                folder.mkdir()
                (folder / 'cwb_run.json').write_text(json.dumps({'status': 'failed', 'started': time.time(), 'returncode': 1}))
                raise RuntimeError('icoFoam rejected an unknown solver')
            with patch.object(s3.S3, 'spinup', side_effect=fail):
                result = s3.run_one(root, 'D1', {}, {}, root, 'L1', {'p_solver': {'solver': 'UnknownSolver'}})
            self.assertEqual(result['host']['status'], 'invalid_numerics')
            for message in ('missing executable', 'no space left on device'):
                with patch.object(s3.S3, 'spinup', side_effect=RuntimeError(message)):
                    with self.assertRaisesRegex(RuntimeError, message):
                        s3.run_one(root, 'D1', {}, {}, root, 'L1', {})


class MeshInterfaceTests(unittest.TestCase):
    def test_canonical_and_unrestricted_annotations(self):
        record = {'mesh_ok': True, 'n_cells': 5952,
                  'notes': {'status': 'draft', 'cells': 99}, 'quality': [1, 2, 3]}
        self.assertTrue(mesh_report_ok(record, 5952))
        for field, values in [('mesh_ok', [False, None]),
                              ('n_cells', [5953, True, 0, None])]:
            for value in values:
                bad = copy.deepcopy(record)
                bad[field] = value
                with self.subTest(field=field, value=value):
                    self.assertFalse(mesh_report_ok(bad, 5952))

    def test_aliases_nested_statuses_and_native_log(self):
        for field in ('cells', 'nCells', 'num_cells', 'cell_count', 'Number of Cells', 'total_cells'):
            for status in (True, 1, 'ok', 'Mesh OK', 'pass', 'passed', 'success', 'valid', 'true'):
                for record in ({'mesh_ok': status, field: 5952},
                               {'checkMesh': {'status': status, 'statistics': {field: '5952'}}}):
                    with self.subTest(record=record):
                        self.assertTrue(mesh_report_ok(record, 5952))
                        self.assertFalse(mesh_report_ok(record, 5953))
        self.assertTrue(mesh_report_ok({'log': 'Mesh stats\n cells: 5952\nMesh OK.\n'}, 5952))
        for count in ('5952', 5952.0):
            self.assertTrue(mesh_report_ok({'mesh_ok': True, 'n_cells': count}, 5952))
        self.assertTrue(mesh_report_ok({'mesh_ok': 'true', 'n_cells': 5952}, 5952))

    def test_failed_missing_or_contradictory_legacy_mesh_reports(self):
        for record in ({}, [], {'num_cells': 5952}, {'mesh_ok': True},
                       {'status': 'failed', 'num_cells': 5952},
                       {'checkMesh': {'mesh_ok': False, 'num_cells': 5952}},
                       {'status': 'passed', 'cells': 5952, 'checkMesh': {'passed': False}},
                       {'status': 'passed', 'cells': 5952, 'statistics': {'num_cells': 5953}}):
            with self.subTest(record=record):
                self.assertFalse(mesh_report_ok(record, 5952))


if __name__ == '__main__':
    unittest.main()
