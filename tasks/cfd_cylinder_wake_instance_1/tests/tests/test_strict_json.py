import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cwb_eval.common import load_json, strict_json_loads
from delivery_metadata import load_metadata, mesh_report_ok
from results_summary import summary_evidence
from version_metadata import version_evidence


class StrictJsonTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='strict-json-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def write(self, payload, relative='results.json'):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload if isinstance(payload, bytes) else payload.encode())

    def assert_rejected(self, payload):
        self.write(payload)
        self.assertIsNone(load_json(self.root, 'results.json'))
        self.assertIsNone(load_metadata(self.root, 'results.json'))
        evidence, error = summary_evidence(self.root)
        self.assertIsNone(evidence)
        self.assertIsNotNone(error)

    def test_nullable_convergence_constants(self):
        for constant in ('NaN', 'Infinity', '-Infinity'):
            with self.subTest(constant=constant):
                self.assert_rejected('{' + '"convergence":{"re100_Cd_mean":'
                                     '{"type":"divergent","observed_order":' + constant + '}}}')

    def test_nonstandard_constants_at_every_depth(self):
        for constant in ('NaN', 'Infinity', '-Infinity'):
            for payload in (constant, '[' + constant + ']', '{"extra":' + constant + '}',
                            '{"extra":[{"value":' + constant + '}]}'):
                with self.subTest(payload=payload):
                    with self.assertRaises(json.JSONDecodeError):
                        strict_json_loads(payload)
                    self.assert_rejected(payload)

    def test_all_candidate_entry_points(self):
        paths = {
            load_json: ('stage1/metrics.json', 'stage2/estimated_parameters.json',
                        'stage3/per_case_metrics.json', 'input_hashes.json'),
            load_metadata: ('versions.json', 'stage1/mesh_checks/re100_L1.json'),
        }
        for loader, relatives in paths.items():
            for relative in relatives:
                for constant in ('NaN', 'Infinity', '-Infinity'):
                    with self.subTest(loader=loader.__name__, relative=relative, constant=constant):
                        self.write('{"annotation":[null,{"value":' + constant + '}]}', relative)
                        self.assertIsNone(loader(self.root, relative))
                self.write('{"annotation":[null,{"value":0.125}]}', relative)
                self.assertEqual(loader(self.root, relative), {'annotation': [None, {'value': .125}]})

    def test_legal_null_finite_numbers_and_strings(self):
        payload = ('{"convergence":{"re100_Cd_mean":{"type":"divergent",'
                   '"observed_order":null}},"numbers":[0,-0,17,-2.5,1e-3,1E+3,1e308],'
                   '"labels":["NaN","Infinity","-Infinity","café"],"NaN":null}')
        expected = json.loads(payload)
        self.write(payload)
        self.assertEqual(strict_json_loads(payload), expected)
        self.assertEqual(load_json(self.root, 'results.json'), expected)
        self.assertEqual(load_metadata(self.root, 'results.json'), expected)
        evidence, error = summary_evidence(self.root)
        self.assertIsNone(error)
        self.assertEqual(strict_json_loads(evidence), expected)

    def test_permitted_root_layouts_remain_distinct(self):
        for value in ({'stage': {'metric': 1}}, [{'stage': {'metric': 1}}], None, 2, True, 'text'):
            with self.subTest(value=value):
                self.write(json.dumps(value))
                self.assertEqual(load_metadata(self.root, 'results.json'), value)
                self.assertEqual(load_json(self.root, 'results.json'), value if isinstance(value, dict) else None)
                evidence, error = summary_evidence(self.root)
                if isinstance(value, (dict, list)):
                    self.assertIsNone(error)
                    self.assertEqual(json.loads(evidence), value)
                else:
                    self.assertIsNotNone(error)

    def test_malformed_content_remains_candidate_failure(self):
        for payload in ('', '{', '{"value":1,}', '{"value":undefined}', b'{"value":"\xff"}'):
            with self.subTest(payload=repr(payload[:40])):
                self.assert_rejected(payload)

    def test_parser_recursion_failure_is_candidate_failure(self):
        self.write('{"value":null}')
        for module, loader in (
                ('cwb_eval.common', lambda: load_json(self.root, 'results.json')),
                ('delivery_metadata', lambda: load_metadata(self.root, 'results.json')),
                ('results_summary', lambda: summary_evidence(self.root)[0])):
            with self.subTest(module=module):
                with patch(module + '.strict_json_loads', side_effect=RecursionError):
                    self.assertIsNone(loader())

    def test_absent_files_remain_candidate_failure(self):
        self.assertIsNone(load_json(self.root, 'results.json'))
        self.assertIsNone(load_metadata(self.root, 'results.json'))
        self.assertIsNotNone(summary_evidence(self.root)[1])

    def test_infrastructure_errors_propagate(self):
        self.write('{"value":null}')
        for error in (PermissionError('denied'), OSError('disk failure'),
                      RuntimeError('dependency failure'), MemoryError('resource failure')):
            for loader in (lambda: load_json(self.root, 'results.json'),
                           lambda: load_metadata(self.root, 'results.json'),
                           lambda: summary_evidence(self.root)):
                with self.subTest(error=type(error).__name__, loader=loader):
                    with patch.object(Path, 'read_text', side_effect=error):
                        with self.assertRaises(type(error)):
                            loader()

    def test_invalid_annotations_do_not_preserve_metadata_credit(self):
        mesh = {'mesh_ok': True, 'n_cells': 5952, 'annotation': None}
        versions = {'openfoam': 'OpenFOAM-12 20250206', 'python': '3.12.3',
                    'numpy': '1.26.4', 'annotation': None}
        for record, check in ((mesh, lambda value: mesh_report_ok(value, 5952)),
                              (versions, version_evidence)):
            with self.subTest(record=record):
                self.write(json.dumps(record))
                self.assertTrue(check(load_metadata(self.root, 'results.json')))
                for constant in ('NaN', 'Infinity', '-Infinity'):
                    self.write(json.dumps(record).replace('null', constant))
                    self.assertFalse(check(load_metadata(self.root, 'results.json')))


if __name__ == '__main__':
    unittest.main()
