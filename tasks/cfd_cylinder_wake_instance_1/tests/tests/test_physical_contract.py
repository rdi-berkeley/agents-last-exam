import copy
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import yaml

from cwbench import case, postproc
from cwbench.config import load_config, derived
from cwbench.errors import CandidateDataError
from cwb_eval.physical_boundary import entries, wall_errors
from cwb_eval.structured_evidence import BEST_FIELDS, resolved_configuration, uncertainty_checks, uncertainty_context
from cwb_eval.stage3_numerics import declared_numerics
from cwb_eval import reporting, s1, s2
from cwb_eval.common import Report


def reader(config):
    physics = derived(config)
    numerical = config['numerics']
    values = {('system/controlDict', 'deltaT'): str(physics['dt']),
              ('system/controlDict', 'endTime'): str(config['run']['end_t_star'] * physics['t_ref']),
              ('constant/physicalProperties', 'nu'): str(physics['nu'])}
    for field, entry in [('ddt', 'ddtSchemes/default'), ('div_U', 'divSchemes/div(phi,U)'), ('laplacian', 'laplacianSchemes/default')]:
        values['system/fvSchemes', entry] = numerical[field]
    for group, entry in [('piso', 'PISO'), ('p_solver', 'solvers/p'), ('U_solver', 'solvers/U')]:
        values['system/fvSolution', entry] = '{ ' + ' '.join(f'{key} {str(value).lower() if isinstance(value, bool) else value};' for key, value in numerical[group].items() if key != 'final_tolerance') + ' }'
    values['system/fvSolution', 'solvers/pFinal/tolerance'] = str(numerical['p_solver']['final_tolerance'])
    for group, points in zip(('probes', 'surfacePressure'), case.probe_points(config)):
        values['system/controlDict', f'functions/{group}/probeLocations'] = '(' + ' '.join('(' + ' '.join(map(str, point)) + ')' for point in points) + ')'
    boundary = entries(case.u_file(config))['boundaryField']
    for field, text in [('0/U', boundary), ('0/p', entries(case.p_file(config))['boundaryField'])]:
        for name, body in entries(text).items():
            for key, value in entries(body).items():
                values[field, f'boundaryField/{name}/{key}'] = value
    return values


class PhysicalMappingTests(unittest.TestCase):
    def test_pressure_permutations_and_locations(self):
        config = load_config()
        taps = case.probe_points(config)[1]
        values = np.arange(8, dtype=float)[None, :]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for start, permutation in [(0, [4, 7, 1, 2, 3, 5, 0, 6]), (1, list(reversed(range(8))))]:
                folder = root / 'postProcessing/surfacePressure' / str(start)
                folder.mkdir(parents=True)
                text = ''.join(f'# Probe {index} ({" ".join(map(str, taps[column]))})\n' for index, column in enumerate(permutation))
                text += str(start) + ' ' + ' '.join(str(values[0, column]) for column in permutation) + '\n'
                (folder / 'p').write_text(text)
            observed = postproc.surface_pressure_pa(root, config)
            np.testing.assert_allclose(observed['p_pa'], np.repeat(values * 1000, 2, axis=0))
            self.assertEqual(observed['p_pa'][0, 4] - observed['p_pa'][0, 0], 4000)
            for defect in ('radius', 'z', 'duplicate'):
                bad = copy.deepcopy(taps)
                bad[0] = (0.6, 0, 0) if defect == 'radius' else (bad[0][0], bad[0][1], 0.1) if defect == 'z' else bad[1]
                with patch.object(postproc, 'read_probes', return_value={'t': np.array([0.]), 'points': bad, 'values': values}):
                    with self.assertRaises(CandidateDataError):
                        postproc.surface_pressure_pa(root, config)


class WallTests(unittest.TestCase):
    def test_native_dictionary_physics_and_equivalents(self):
        config = load_config()
        values = reader(config)
        read = lambda file, entry: values.get((file, entry))
        self.assertEqual(wall_errors(read, config, True), [])
        end = 2 / 17
        omega = ('0/U', 'boundaryField/CYLINDER/omega')
        values[omega] = '{ type table; values ((0 0) (' + str(end / 4) + ' 8.5) (' + str(end / 2) + ' 17) (' + str(end) + ' 0) (10 0)); interpolationScheme linear; outOfBounds clamp; }'
        self.assertEqual(wall_errors(read, config, True), [])
        values['0/U', 'boundaryField/CYLINDER/axis'] = '(0 0 -2)'
        values[omega] = f'table ((0 0) ({end / 2} -17) ({end} 0))'
        self.assertEqual(wall_errors(read, config, True), [])

    def test_missing_wrong_and_persistent_rotation_and_pressure(self):
        config = load_config()
        for label, field, value in [('missing', 'type', 'noSlip'), ('amplitude', 'omega', 'table ((0 0) (0.0588235294117647 8.5) (0.1176470588235294 0))'), ('persistent', 'omega', 'constant 17'), ('repeat', 'omega', '{type table; values ((0 0) (0.0588235294117647 17) (0.1176470588235294 0)); outOfBounds repeat;}')]:
            values = reader(config)
            values['0/U', 'boundaryField/CYLINDER/' + field] = value
            with self.subTest(label=label):
                self.assertTrue(wall_errors(lambda file, entry: values.get((file, entry)), config, True))
        values = reader(config)
        values['0/p', 'boundaryField/CYLINDER/type'] = 'fixedValue'
        self.assertTrue(wall_errors(lambda file, entry: values.get((file, entry)), config, True))

    def test_steady_wall_values(self):
        config = load_config(overrides=['physics.Re=20', 'run.kick_alpha=0'])
        for kind, value, valid in [('noSlip', None, True), ('fixedValue', 'uniform (0 0 0)', True), ('fixedValue', 'uniform (1 0 0)', False), ('rotatingWallVelocity', 'constant 0', True), ('rotatingWallVelocity', 'constant 1', False)]:
            values = reader(config)
            values['0/U', 'boundaryField/CYLINDER/type'] = kind
            values['0/U', 'boundaryField/CYLINDER/value'] = value
            values['0/U', 'boundaryField/CYLINDER/omega'] = value
            values['0/U', 'boundaryField/CYLINDER/origin'] = '(0 0 12)'
            values['0/U', 'boundaryField/CYLINDER/axis'] = '(0 0 1)'
            self.assertEqual(not wall_errors(lambda file, entry: values.get((file, entry)), config, False), valid)


class StructuredTests(unittest.TestCase):
    def test_missing_uncertainty_does_not_bypass_physical_revalidation(self):
        class ReachedPhysics(Exception):
            pass

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            estimates = {}
            for name in ('EXPA', 'EXPB'):
                (root / 'stage2/revalidation' / name).mkdir(parents=True)
                estimates[name] = {'nu_m2_s': .17, 'a': .05, 'phi_rad': 0, 't0_s': 0}
            (root / 'stage2/estimated_parameters.json').write_text(json.dumps({'experiments': estimates}))
            protocol = {'stage2': {'public_meta': {name: {'f_hz': 1.19} for name in estimates}}}
            report = Report()
            with patch.object(s2, 'revalidation_inputs_ok', side_effect=ReachedPhysics) as physical:
                with self.assertRaises(ReachedPhysics):
                    s2.score(root, root, root, protocol, report)
                self.assertEqual(physical.call_count, 1)
            self.assertEqual(report.items[0]['item'], 'S2.a.files')
            self.assertEqual(report.items[0]['points'], 0)

    def test_configuration_semantics(self):
        config = s1.expected_config('re100_L1_dthalf', load_config())
        config['numerics']['div_U'] = 'Gauss LUST grad(U)'
        config['numerics']['piso']['nCorrectors'] = 4
        config['numerics']['p_solver']['final_tolerance'] = 2e-8
        values = reader(config)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'configs').mkdir()
            path = root / 'configs/re100_L1_dthalf.yaml'
            for serializer in (json.dumps, yaml.safe_dump):
                path.write_text(serializer(config))
                checks = resolved_configuration(root, 're100_L1_dthalf', config, lambda file, entry: values.get((file, entry)))
                self.assertTrue(all(checks.values()), checks)
            for mutation in ('unrelated', 'dt', 'Re', 'correctors', 'probe'):
                wrong = copy.deepcopy(config)
                if mutation == 'unrelated':
                    wrong = {'hello': 'world'}
                elif mutation == 'dt':
                    wrong['numerics']['dt'] = .001
                elif mutation == 'Re':
                    wrong['physics']['Re'] = 20
                elif mutation == 'correctors':
                    wrong['numerics']['piso']['nCorrectors'] = 3
                else:
                    wrong['outputs']['probes'][0][0] = 99
                path.write_text(yaml.safe_dump(wrong))
                self.assertFalse(all(resolved_configuration(root, 're100_L1_dthalf', config, lambda file, entry: values.get((file, entry))).values()), mutation)

    def test_uncertainty_structure_and_evidence(self):
        first = {'best_estimate': {group: {field: {'value': 1, 'uncertainty_rel': .02, 'basis': 'conservative mesh envelope'} for field in fields} for group, fields in BEST_FIELDS.items()}}
        second = {'experiments': {name: {'uncertainty': {'nu_rel': .01, 'a_rel': .03, 'basis': 'bootstrap'}} for name in ('EXPA', 'EXPB')}}
        self.assertTrue(all(all(values.values()) for values in uncertainty_checks(first, second).values()))
        for invalid in (None, -1, float('nan'), float('inf'), True, '0.1'):
            bad_first, bad_second = copy.deepcopy(first), copy.deepcopy(second)
            bad_first['best_estimate']['re020']['Cd']['uncertainty_rel'] = invalid
            bad_second['experiments']['EXPA']['uncertainty']['nu_rel'] = invalid
            checks = uncertainty_checks(bad_first, bad_second)
            self.assertFalse(checks['stage1']['re020.Cd.uncertainty_rel'])
            self.assertFalse(checks['stage2']['EXPA.uncertainty.nu_rel'])
        context = uncertainty_context(first, second)
        self.assertEqual(context['stage2_parameter_uncertainties']['EXPA']['basis'], 'bootstrap')
        self.assertEqual(context['stage1_best_estimates']['re020']['Cd']['uncertainty_rel'], .02)

    def test_stage3_numerics_are_independent_of_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'stage3').mkdir()
            for scheme, correctors, tolerance in [('linearUpwind', 4, 1e-8), ('LUST', 2, 1e-6), ('LUST', 7, 3e-9)]:
                payload = {'numerics': {'div_U': f'Gauss {scheme} grad(U)', 'piso': {'nCorrectors': correctors},
                                       'p_solver': {'final_tolerance': tolerance}}}
                (root / 'stage3/per_case_metrics.json').write_text(json.dumps(payload))
                declarations = []
                for text in ('## Controller design\nSettings are in the JSON.', '## Stage 3\nWe used the declared method.',
                             '# Numerical method\nLUST versus linearUpwind was considered.', '不同的报告结构', ''):
                    (root / 'report.md').write_text(text)
                    declaration = declared_numerics(root, 'D1', load_config())
                    self.assertEqual(declaration['errors'], [])
                    self.assertEqual(declaration['settings']['piso']['nCorrectors'], correctors)
                    self.assertEqual(declaration['settings']['p_solver']['final_tolerance'], tolerance)
                    declarations.append(declaration)
                self.assertTrue(all(value == declarations[0] for value in declarations))

    def test_stage3_declared_config_and_invalid_settings(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / 'stage3'
            folder.mkdir(parents=True)
            config = load_config()
            config['numerics']['piso']['nCorrectors'] = 4.0
            config['numerics']['p_solver']['final_tolerance'] = 3e-8
            payload = {'scenarios': {'D1': {'numerics': config['numerics']}}}
            (folder / 'per_case_metrics.json').write_text(json.dumps(payload))
            result = declared_numerics(root, 'D1', load_config())
            self.assertEqual(result['errors'], [])
            self.assertIsInstance(result['settings']['piso']['nCorrectors'], int)
            for field, value in [('dt', .01), ('piso', []), ('p_solver', {'solver': 'GAMG; #codeStream'})]:
                bad = copy.deepcopy(config)
                bad['numerics'][field] = value
                (folder / 'per_case_metrics.json').write_text(json.dumps({'numerics': bad['numerics']}))
                self.assertTrue(declared_numerics(root, 'D1', load_config())['errors'])

    def test_authenticated_replay_binds_its_own_baseline(self):
        config = load_config()
        default = {'baseline': {'Cd_mean': 1.5, 'Cl_rms': .4}, 'J': 1.3}
        alternative = {'baseline': {'Cd_mean': 1.3, 'Cl_rms': .2}, 'J': 1.1}
        protocol = {'dev_baselines': {name: default['baseline'] for name in ('D1', 'D2', 'D3')}, 'spinups': {'D1_L2': {'baseline': default['baseline']}}}
        def authenticate(forces, actions, run, cfg, baseline):
            return {'passed': run is alternative}
        with tempfile.TemporaryDirectory() as temporary, patch.object(reporting, 'authenticate_history', side_effect=authenticate), patch.object(reporting, 'scenario_report', side_effect=lambda reported, forces, actions, cfg, name, baseline: {'checks': {}, 'expected': baseline}):
            records = reporting.stage3_reports(Path(temporary), protocol, config, {'D1': default}, {'D1': alternative})
        self.assertIs(records['D1']['matched_run'], alternative)
        self.assertEqual(records['D1']['expected'], alternative['baseline'])


if __name__ == '__main__':
    unittest.main()
