import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import yaml

from cwbench import case
from cwbench.config import derived, load_config
from cwb_eval.physical_boundary import entries
from cwb_eval.structured_evidence import equivalent, resolved_configuration
from cwb_eval.foam_values import dictionary_values, numerical_equivalent
from cwb_eval.numerics import numerical_errors
from results_summary import assess_overall_delivery, summary_evidence, summary_pages


def summary_fixtures():
    summaries = {
        'stage1': {'Re20': {'Cd': 2.11}, 'Re100': {'Cd_mean': 1.36, 'St': .165},
                   'refinement': {'levels': ['L1', 'L2', 'L3'], 'Cd_relative_change': .002}},
        'stage2': {'EXPA': {'nu_m2_s': .156, 'a': .035}, 'EXPB': {'nu_m2_s': .168, 'a': .10}},
        'stage3': {'D1': {'improvement': .17}, 'D2': {'improvement': .16}, 'D3': {'improvement': .12},
                   'D1_L2': {'improvement': .16}},
    }
    positives = {
        'canonical': summaries,
        'wrapped': {'study': {'stages': summaries}},
        'array': [{'stage': stage, 'summary': value} for stage, value in reversed(list(summaries.items()))],
        'descriptive_keys': dict(zip(('Numerical verification', 'Inverse flow identification', 'Feedback control'), summaries.values())),
        'narrative_objects': [
            {'finding': 'Steady Re20 Cd=2.11; unsteady Re100 mean Cd=1.36 and St=.165. The L1/L2/L3 drag change is 0.2%.'},
            {'finding': 'EXPA viscosity is 0.156 m2/s and inlet amplitude .035; EXPB viscosity .168 m2/s and amplitude .10.'},
            {'finding': 'Frozen rotating-cylinder feedback improves the dev objective by 17%,16%,12% for D1,D2,D3 on L1 and 16% for D1 on L2.'},
        ],
    }
    negatives = {'missing_stage': {key: value for key, value in summaries.items() if key != 'stage2'}}
    for label, value in [('empty_stage', {}), ('null_stage', None), ('scalar_stage', 5),
                         ('placeholder_stage', {'status': 'success'})]:
        negatives[label] = {**summaries, 'stage2': value}
    return positives, negatives


class Stage1SemanticTests(unittest.TestCase):
    def check_configuration(self, updates, replacement=None):
        expected = load_config(overrides=['physics.Re=20', 'run.kick_alpha=0'])
        config = copy.deepcopy(expected)
        for group, values in updates.items():
            if isinstance(values, dict):
                config['numerics'].setdefault(group, {}).update(values)
            else:
                config['numerics'][group] = values
        physics = derived(config)
        solution = case.fv_solution(config)
        piso = entries(solution)['PISO']
        solvers = entries(entries(solution)['solvers'])
        probes, taps = case.probe_points(config)
        def points_text(points):
            return '(' + ' '.join('(' + ' '.join(map(str, point)) + ')' for point in points) + ')'
        values = {
            ('system/fvSchemes', 'ddtSchemes/default'): config['numerics']['ddt'],
            ('system/fvSchemes', 'divSchemes/div(phi,U)'): config['numerics']['div_U'],
            ('system/fvSchemes', 'laplacianSchemes/default'): config['numerics']['laplacian'],
            ('system/fvSolution', 'PISO'): piso,
            ('system/fvSolution', 'solvers/p'): solvers['p'],
            ('system/fvSolution', 'solvers/U'): solvers['U'],
            ('system/fvSolution', 'solvers/pFinal'): solvers['pFinal'],
            ('system/fvSolution', 'solvers/pFinal/tolerance'): entries(solvers['pFinal'])['tolerance'],
            ('system/controlDict', 'deltaT'): str(physics['dt']),
            ('system/controlDict', 'endTime'): str(config['run']['end_t_star'] * physics['t_ref']),
            ('constant/physicalProperties', 'nu'): str(physics['nu']),
            ('system/controlDict', 'functions/probes/probeLocations'): points_text(probes),
            ('system/controlDict', 'functions/surfacePressure/probeLocations'): points_text(taps),
        }
        if replacement:
            values = {key: replacement(value.replace(' ;', ';').replace('( ', '(').replace(' )', ')'))
                      for key, value in values.items()}
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'configs').mkdir()
            (folder / 'configs/re020_L1.yaml').write_text(yaml.safe_dump(config))
            return resolved_configuration(folder, 're020_L1', expected, read=lambda file, key: values.get((file, key)))

    def test_default_configuration(self):
        self.assertTrue(all(self.check_configuration({}).values()))

    def test_nested_preconditioner_and_additional_switches(self):
        checks = self.check_configuration({
            'p_solver': {'preconditioner': {'preconditioner': 'DIC', 'cache': True}},
            'piso': {'consistent': True, 'transonic': False},
        })
        self.assertTrue(all(checks.values()), checks)

    def test_all_standard_switch_serializations(self):
        for state, spellings in ((True, ('true', 'yes', 'on', 'any', 't', 'y', '1')),
                                 (False, ('false', 'no', 'off', 'none', 'f', 'n', '0'))):
            for spelling in spellings:
                with self.subTest(state=state, spelling=spelling):
                    checks = self.check_configuration({'piso': {'consistent': state}},
                        lambda text: text.replace(f'consistent {str(state).lower()};', f'consistent {spelling};'))
                    self.assertTrue(checks['piso'], checks)

    def test_declared_switch_spellings_keep_their_meaning(self):
        from cwb_eval.stage3_numerics import declared_numerics

        for value, expected in [('any', True), ('none', False), ('y', True), ('n', False),
                                ('t', True), ('f', False), (1, True), (0, False), ('1', True), ('0', False)]:
            checks = self.check_configuration({'piso': {'momentumPredictor': value}})
            self.assertTrue(all(checks.values()), (value, checks))
            with tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                (folder / 'stage3').mkdir()
                (folder / 'stage3/per_case_metrics.json').write_text(json.dumps({'numerics': {'piso': {'momentumPredictor': value}}}))
                result = declared_numerics(folder, 'D1', load_config())
                self.assertEqual(result['errors'], [])
                self.assertIs(result['settings']['piso']['momentumPredictor'], expected)

    def test_lists_and_equivalent_serializations(self):
        for spelling in ('(1 1 1)', '3(1 1 1)', '3{1}',
                         'List<scalar> 3(1 1 1)', 'List<scalar> 3{1}'):
            with self.subTest(spelling=spelling):
                checks = self.check_configuration({'p_solver': {'weights': [1, 1, 1]}},
                    lambda text: text.replace('weights (1 1 1);', f'weights {spelling};'))
                self.assertTrue(checks['p_solver'], checks)
        checks = self.check_configuration({'piso': {'vectors': [[1, 2, 3], [4, 5, 6]], 'flags': [True, False]}})
        self.assertTrue(checks['piso'], checks)
        for literal in ('(1 1 1)', '3(1 1 1)', '3{1}', 'List<scalar> 3(1 1 1)'):
            checks = self.check_configuration({'p_solver': {'weights': literal}})
            self.assertTrue(all(checks.values()), checks)

    def test_scheme_whitespace_is_not_a_different_scheme(self):
        checks = self.check_configuration({'div_U': 'Gauss  LUST\n grad(U)', 'laplacian': 'Gauss linear\tcorrected'})
        self.assertTrue(all(checks.values()), checks)
        self.assertFalse(self.check_configuration({'div_U': 'Gauss upwind'})['numerical_protocol'])
        checks = self.check_configuration({'piso': {'mixed': [1, [2, 3]]}})
        self.assertTrue(checks['piso'], checks)

    def test_genuine_nested_and_switch_differences(self):
        for updates, replacement, group in (
            ({'p_solver': {'preconditioner': {'preconditioner': 'DIC'}}},
             lambda text: text.replace('preconditioner DIC;', 'preconditioner DILU;'), 'p_solver'),
            ({'piso': {'consistent': True}}, lambda text: text.replace('consistent true;', 'consistent false;'), 'piso'),
            ({'p_solver': {'weights': [1, 1, 1]}}, lambda text: text.replace('weights (1 1 1);', 'weights (1 2 1);'), 'p_solver'),
            ({'p_solver': {'tolerance': 1e-8}}, lambda text: text.replace('tolerance 1e-08;', 'tolerance 1e-07;'), 'p_solver'),
        ):
            with self.subTest(updates=updates):
                self.assertFalse(self.check_configuration(updates, replacement)[group])

    def test_malformed_and_missing_values_are_unmet(self):
        for native in ('3(1 2)', '(1 2 3', '$unresolved', ''):
            with self.subTest(native=native):
                checks = self.check_configuration({'p_solver': {'weights': [1, 2, 3]}},
                    lambda text: text.replace('weights (1 2 3);', f'weights {native};'))
                self.assertFalse(checks['p_solver'])

    def test_non_numerical_comparison_does_not_coerce_booleans(self):
        self.assertFalse(equivalent(True, 1))
        self.assertFalse(equivalent(False, 0))
        self.assertFalse(equivalent({'value': 2}, {'value': 3}))

    def test_final_pressure_override_is_compared_as_effective_settings(self):
        checks = self.check_configuration({'p_final_solver': {'tolerance': 3e-8, 'maxIter': 450}})
        self.assertTrue(all(checks.values()), checks)
        checks = self.check_configuration({'p_final_solver': {'tolerance': 3e-8, 'maxIter': 450}},
                                          lambda text: text.replace('maxIter 450;', 'maxIter 500;'))
        self.assertFalse(checks['p_final_solver'])

    def test_recursive_dictionary_lists_and_numeric_strings(self):
        actual = dictionary_values('{ p { solver "PCG"; tolerance 1e-8; } flags (on off); empty 0(); }')
        expected = {'p': {'solver': 'PCG', 'tolerance': '0.00000001'}, 'flags': [True, False], 'empty': []}
        self.assertTrue(numerical_equivalent(actual, expected))
        self.assertFalse(numerical_equivalent(actual, {**expected, 'flags': [False, True]}))
        self.assertTrue(numerical_equivalent(dictionary_values('vectors List<vector> 2((1 2 3)(4 5 6));'),
                                             {'vectors': [[1, 2, 3], [4, 5, 6]]}))
        self.assertTrue(numerical_equivalent(dictionary_values('subdicts ({ option 1; } { option 2; });'),
                                             {'subdicts': [{'option': 1}, {'option': 2}]}))

    def test_uniform_list_parsing_does_not_expand_unbounded_input(self):
        value = dictionary_values('weights 1000000000{1};')
        self.assertFalse(numerical_equivalent(value, {'weights': [1, 1, 1]}))
        for text in ('weights 2(1 2 3);', 'weights (1 2;', 'solver $missing;', '#include "other"'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                dictionary_values(text)

    def test_stage1_does_not_inherit_stage3_identifier_only_schema(self):
        settings = copy.deepcopy(load_config()['numerics'])
        settings['piso']['residualControl'] = {'(U|p)': {'tolerance': 1e-8}}
        settings['p_solver']['levels'] = [{'solver': 'PCG'}, {'solver': 'GAMG'}]
        self.assertEqual(numerical_errors(settings, literal_settings=False), [])
        self.assertTrue(numerical_errors(settings))
        actual = dictionary_values('residualControl { "(U|p)" { tolerance 1e-8; } }')
        self.assertTrue(numerical_equivalent(actual, {'residualControl': settings['piso']['residualControl']}))


class SummaryInterfaceTests(unittest.TestCase):
    def test_layout_neutral_evidence_preserves_content(self):
        positives, negatives = summary_fixtures()
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for label, value in {**positives, **negatives}.items():
                (folder / 'results.json').write_text(json.dumps(value))
                evidence, error = summary_evidence(folder)
                with self.subTest(label=label):
                    self.assertIsNone(error)
                    self.assertIn('2.11', evidence)
                    self.assertEqual(json.loads(evidence), value)

    def test_missing_malformed_and_scalar_roots_do_not_call_a_judge(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for text in ('', '{', 'null', 'true', '5', '"complete"', '{}', '[]', '{"stage1": NaN}'):
                (folder / 'results.json').write_text(text)
                verification = Mock()
                verification.check.side_effect = lambda name, result: result.score
                checks = {'stage_summaries': False, 'versions': True, 'logs': True, 'input_hashes': True}
                with self.subTest(text=text):
                    self.assertEqual(assess_overall_delivery(verification, folder, folder, checks), .75)
                    verification.judge.assert_not_called()
                    self.assertFalse(checks['stage_summaries'])
            (folder / 'results.json').unlink()
            self.assertIsNone(summary_evidence(folder)[0])

    def test_judge_wiring_preserves_existing_gate_arithmetic(self):
        positives, negatives = summary_fixtures()
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for choice, layouts in [('complete', positives), ('incomplete', negatives)]:
                for label, value in layouts.items():
                    (folder / 'results.json').write_text(json.dumps(value))
                    for versions in (True, False):
                        verification = Mock()
                        verification.judge.side_effect = lambda *args, **kwargs: kwargs['rubric'][choice]['score']
                        checks = {'stage_summaries': False, 'versions': versions, 'logs': True, 'input_hashes': True}
                        score = assess_overall_delivery(verification, folder, folder, checks)
                        with self.subTest(choice=choice, label=label, versions=versions):
                            self.assertEqual(score, (2 + versions + (choice == 'complete')) / 4)
                            self.assertEqual(checks['stage_summaries'], choice == 'complete')
                            self.assertEqual(verification.judge.call_args.args[:2], ('llm', 'delivery.overall'))
                            verification.check.assert_not_called()

    def test_large_results_evidence_is_bounded_and_retains_all_stages(self):
        positives, _ = summary_fixtures()
        payload = copy.deepcopy(positives['canonical'])
        payload['stage1']['raw_samples'] = list(range(100000))
        payload['stage3']['notes'] = '\u6d41' * 100000
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'results.json').write_text(json.dumps(payload))
            evidence, error = summary_evidence(folder)
            self.assertIsNone(error)
            self.assertEqual(json.loads(evidence), payload)
            self.assertTrue(all(len(page.encode()) <= 60000 for _, _, page in summary_pages(evidence)))
            for marker in ('EXPA', 'D1_L2', 'Re20'):
                self.assertIn(marker, evidence)
            self.assertGreater(len(list(summary_pages(evidence))), 1)

    def test_many_long_keys_and_deep_nesting_stay_bounded(self):
        payload = {str(index) + 'large_key' * 100: 'value' * 1000 for index in range(40)}
        payload = {str(index) + 'large_key' * 100: payload for index in range(40)}
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'results.json').write_text(json.dumps(payload))
            evidence, error = summary_evidence(folder)
            self.assertIsNone(error)
            self.assertEqual(json.loads(evidence), payload)
            self.assertTrue(all(len(page.encode()) <= 60000 for _, _, page in summary_pages(evidence)))


if __name__ == '__main__':
    unittest.main()
