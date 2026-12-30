import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from results_summary import assess_overall_delivery
from starter import completion_gates
from version_metadata import PROMPT, RUBRIC, assess_versions, inspect_versions, version_evidence


def metadata_fixtures():
    inventory = ['OpenFOAM-12 linux64GccDPInt32Opt; openfoam12 20250206',
                 'Python 3.12.3', 'NumPy 1.26.4', 'SciPy 1.11.4', 'PyYAML 6.0.1']
    conventional = {'openfoam': {'release': 12, 'package': 'openfoam12 20250206'},
                    'python': '3.12.3', 'numpy': '1.26.4', 'scipy': '1.11.4', 'pyyaml': '6.0.1'}
    cases = {
        'reported_string_inventory': ({'software': inventory}, 1.0),
        'root_list': (inventory, 1.0),
        'root_narrative': ('; '.join(inventory), 1.0),
        'nested_runtime': ({'simulation': {'engine': {'family': 'OpenFOAM Foundation',
                                                      'release': 12, 'package date': '20250206'}},
                            'runtime': {'implementation': 'CPython', 'details': {'version': '3.12.3'},
                                        'installed': [{'project': 'numpy', 'installed release': '1.26.4'},
                                                      {'project': 'scipy', 'installed release': '1.11.4'},
                                                      {'project': 'PyYAML', 'installed release': '6.0.1'}]}}, 1.0),
        'table': ({'columns': ['component', 'installed release'],
                   'rows': [['OpenFOAM', '12, package 20250206'], ['Python', '3.12.3'],
                            ['NumPy', '1.26.4'], ['SciPy', '1.11.4'], ['PyYAML', '6.0.1']]}, 1.0),
        'parallel_arrays': ({'component': ['OpenFOAM', 'Python', 'NumPy', 'SciPy', 'PyYAML'],
                             'release': ['12 (package 20250206)', '3.12.3', '1.26.4', '1.11.4', '6.0.1']}, 1.0),
        'prose': ({'environment description': 'Runs used ' + '; '.join(inventory) + '.'}, 1.0),
        'conventional': (conventional, 1.0),
        'source_build': ({**conventional, 'openfoam': {'version': 12, 'revision': '86e126a7bc4d'}}, 1.0),
        'split_build': ({**conventional, 'openfoam': [{'release': 12}, {'build': '20250206'}]}, 1.0),
        'no_package_pins': ({**conventional, 'python': '3.12.9', 'numpy': '2.1.0',
                            'scipy': '1.14.0', 'pyyaml': '6.0.2'}, 1.0),
        'history_not_conflict': ({'active runtime': conventional,
                                  'historical environment NOT used': {'python': '3.11.3', 'numpy': '1.24.2'}}, 1.0),
        'repeated_consistent': ({'active': conventional, 'same installed software': inventory}, 1.0),
        'missing_all': ({'comment': 'Environment ready'}, 0.0),
        'wrong_foam_release': ({'software': ['OpenFOAM-13 20250206', *inventory[1:]]}, 0.0),
        'wrong_package_build': ({'software': ['OpenFOAM-12 package 20240101', *inventory[1:]]}, 0.0),
        'wrong_source_build': ({**conventional, 'openfoam': {'release': 12, 'build': '12-deadbeef'}}, 0.0),
        'only_platform_build': ({'software': ['OpenFOAM-12 linux64GccDPInt32Opt', *inventory[1:]]}, 0.0),
        'missing_foam': ({'software': inventory[1:]}, 0.0),
        'missing_python': ({'software': [inventory[0], *inventory[2:]]}, 0.0),
        'wrong_python': ({'software': [inventory[0], 'Python 3.11.3', *inventory[2:]]}, 0.0),
        'missing_packages': ({'software': inventory[:2]}, 0.0),
        'unversioned_packages': ({'software': [*inventory[:2], 'NumPy', 'SciPy', 'PyYAML']}, 0.0),
        'unknown_package': ({'software': [*inventory[:2], 'NumPy unknown', *inventory[3:]]}, 0.0),
        'conflicting_foam': ({'software': [*inventory, 'Active OpenFOAM version 13']}, 0.0),
        'conflicting_build': ({'software': [*inventory, 'Active OpenFOAM-12 package 20240101']}, 0.0),
        'conflicting_python': ({'software': [*inventory, 'Active Python runtime 3.11.3']}, 0.0),
        'conflicting_package': ({'software': [*inventory, 'Active NumPy 1.24.2']}, 0.0),
        'unrelated_build': ({'software': ['OpenFOAM-12', 'other package built 20250206', *inventory[1:]]}, 0.0),
    }
    deep = inventory
    for index in range(30):
        deep = {f'container {index}': deep}
    cases['deep_inventory'] = (deep, 1.0)
    for label, foam in (
        ('named_object', {'software': [{'Name': 'OpenFOAM-12 20250206'}]}),
        ('versioned_key', {'OpenFOAM-12 20250206': 'installed'}),
        ('nested_package', {'software': {'OpenFOAM': {'release': 12, 'package': {'name': 'openfoam12', 'version': '20250206'}}}}),
        ('deb_package_arch', {'package': 'openfoam12:amd64 20250206-1'}),
    ):
        cases[label] = ({'flow solver': foam, 'remaining software': inventory[1:]}, 1.0)
    padding = 'Archival environment annotation. ' * 2200
    cases['paged_complete'] = ({'first': conventional, 'annotation': padding,
                                'last': {'note': 'No other runtime was used'}}, 1.0)
    cases['paged_late_conflict'] = ({'first': conventional, 'annotation': padding,
                                    'last': {'active Python runtime': '3.11.3'}}, 0.0)
    cases['paged_late_versions'] = ({'annotation': padding, 'last': inventory}, 1.0)
    return cases


class VersionMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='version-metadata-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.work = self.root / 'work'
        self.work.mkdir()

    def test_all_representations_preserve_complete_evidence(self):
        for name, (record, expected) in metadata_fixtures().items():
            with self.subTest(name=name):
                evidence = version_evidence(record)
                self.assertEqual(json.loads(evidence), record)
                self.assertIn(expected, (0.0, 1.0))

    def test_every_nonempty_representation_uses_same_judge(self):
        for name, (record, expected) in metadata_fixtures().items():
            if len(version_evidence(record)) > 60000:
                continue
            with self.subTest(name=name):
                (self.root / 'versions.json').write_text(json.dumps(record))
                verification = Mock()
                verification.judge.return_value = expected
                self.assertEqual(assess_versions(verification, self.root, self.work), expected)
                verification.check.assert_not_called()
                self.assertEqual(verification.judge.call_args.args, ('llm', 'delivery.versions'))
                arguments = verification.judge.call_args.kwargs
                self.assertEqual(arguments['prompt'], PROMPT)
                self.assertEqual(arguments['rubric'], RUBRIC)
                self.assertEqual(json.loads(Path(arguments['files'][0]).read_text()), record)

    def test_missing_empty_and_invalid_json_do_not_call_judge(self):
        for payload in (None, '', '{}', '[]', 'null', 'false', '12', '""', '{',
                        '{"software":NaN}', '{"software":Infinity}'):
            with self.subTest(payload=payload):
                path = self.root / 'versions.json'
                if payload is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_text(payload)
                verification = Mock()
                verification.check.side_effect = lambda name, result: result.score
                self.assertEqual(assess_versions(verification, self.root, self.work), 0.0)
                verification.judge.assert_not_called()

    def test_judge_errors_propagate(self):
        record, _ = metadata_fixtures()['reported_string_inventory']
        (self.root / 'versions.json').write_text(json.dumps(record))
        verification = Mock()
        verification.judge.side_effect = RuntimeError('Judge unavailable')
        with self.assertRaisesRegex(RuntimeError, 'Judge unavailable'):
            assess_versions(verification, self.root, self.work)

    def test_paging_inspects_late_conflicts_after_early_success(self):
        record, _ = metadata_fixtures()['paged_late_conflict']
        evidence = version_evidence(record)
        observed = []
        inspection = Mock()
        def decide(kind, name, **arguments):
            text = Path(arguments['files'][0]).read_text()
            observed.append(text.split('\n', 1)[1])
            score = 0.0 if '3.11.3' in text else 1.0
            folder = self.work / 'version-inspection'
            (folder / 'verification.json').write_text(json.dumps({
                'criteria': [{'reasoning': f'Cumulative metadata decision {score}'}]}))
            return score
        inspection.judge.side_effect = decide
        with patch('version_metadata.inspection_record') as context:
            context.return_value.__enter__.return_value = inspection
            score, reason, references = inspect_versions(evidence, self.work)
        self.assertEqual(score, 0.0)
        self.assertGreater(len(observed), 1)
        self.assertIn('0.0', reason)
        self.assertEqual(len(references), 2)
        coverage = json.loads((self.work / 'version-inspection/coverage.json').read_text())
        self.assertEqual(coverage['observed_through'], len(evidence))
        self.assertEqual(coverage['uninspected_characters'], 0)
        reconstructed = ''
        for page, text in zip(coverage['pages'], observed):
            self.assertLessEqual(len(text), 60000)
            reconstructed += text[max(0, len(reconstructed) - page['start']):]
        self.assertEqual(reconstructed, evidence)

    def test_formal_delivery_and_three_gates_preserve_weights(self):
        summaries = {'stage1': {'Cd': 1.3}, 'stage2': {'Re': 100}, 'stage3': {'I': .2}}
        (self.root / 'results.json').write_text(json.dumps(summaries))
        for versions, expected_delivery, expected_loss in ((True, 1.0, 0.0), (False, .75, 1.375)):
            with self.subTest(versions=versions):
                checks = {'stage_summaries': False, 'versions': versions, 'logs': True, 'input_hashes': True}
                verification = Mock()
                verification.judge.side_effect = lambda *args, **kwargs: kwargs['rubric']['complete']['score']
                delivery = assess_overall_delivery(verification, self.root, self.work, checks)
                self.assertEqual(delivery, expected_delivery)
                stages = {'stage1': 1.0, 'stage2': 1.0, 'stage3': 1.0}
                gates = completion_gates({**stages, 'overall': delivery}, 1.0, stages)
                self.assertEqual(gates, dict.fromkeys(('S1.a.inputs', 'S2.a.files', 'S3.a.reported'), delivery))
                loss = sum(weight * (1.0 - gates[name]) for name, weight in
                           (('S1.a.inputs', 1.5), ('S2.a.files', 2), ('S3.a.reported', 2)))
                self.assertEqual(loss, expected_loss)


if __name__ == '__main__':
    unittest.main(verbosity=2)
