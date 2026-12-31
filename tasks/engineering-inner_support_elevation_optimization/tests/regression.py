"""Offline checks: python -B tests/regression.py. No native solve or Judge call."""

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / 'isa'), str(HERE / 'isa/scripts')]
import evaluate
import native_family_runner as runner
import native_model_contract as contract
import native_replay_family as replay
import native_result_adapter as adapter
import native_verify_delivery as delivery
import scoring


class GeometryTests(unittest.TestCase):
    def test_parity(self):
        for name in ('native_family_runner.py', 'native_model_contract.py', 'native_member_sections.py'):
            self.assertEqual((HERE / 'isa/scripts' / name).read_bytes(),
                             (HERE.parent / 'environment/overrides/software/scripts' / name).read_bytes())
        spec = (HERE.parent / 'task.toml').read_text()
        for key, name in (('EXTRACT', 'extract_results'), ('REPORT', 'generate_deliverables'),
                          ('PLOTS', 'update_plots')):
            content = (HERE.parent / 'solution/qwen_w12' / f'{name}.py').read_text()
            self.assertIn(f"REFERENCE_{key} = '''\n{content}'''", spec)

    def test_joints(self):
        span = [[0, 0], [4, 0]]
        branch = [[2, 0], [3, 1]]
        for bad in (branch, [[2, -1], [2, 1]], [[4, 0], [2, 0]], span):
            with self.assertRaises(ValueError):
                contract.check_joints([span, bad], [])
        contract.check_joints([[span[0], branch[0]], [branch[0], span[1]], branch], [])
        contract.check_joints([span, branch], [span])

    def test_crown(self):
        polygon = [[0, 0], [2, 0], [2, 2], [0, 2]]
        ring = list(zip(polygon, polygon[1:] + polygon[:1]))
        subdivided = [*ring[1:], (polygon[0], [1, 0]), ([1, 0], polygon[1])]
        contract.check_inner_ring(subdivided, ring)
        with self.assertRaises(ValueError):
            contract.check_inner_ring(subdivided[:-1], ring)
        section = {'width': 1, 'height': 1}
        family = {'inner_polygon': polygon, 'engineering_choices': {'beam_section_m': section,
                  'crowns': {'inner': {'axis_z_m': -10.1, 'section_m': section}}},
                  'braces': [{'system': 'inner', 'crown_segments_xy_m': ring,
                              'segments_xy_m': [*subdivided, (polygon[0], polygon[2])]}]}
        combined = contract.member_sections(family, 'inner', -10.1)
        self.assertEqual([row for row in combined if row['role'] == 'crown'],
                         contract.member_sections(family, 'inner', -10.1, crown_only=True))

    def test_near_collinear_crown(self):
        # The first five metres of the reference 14 m span are a separate
        # polygon edge. The wall and both joined rings stay straight.
        polygon = [[-46, -16], [46, -16], [46, 16], [-46, 16]]
        points = [polygon[0], [-32, -16], *polygon[1:]]
        ring = list(zip(points, points[1:] + points[:1]))
        section = {'width': 1, 'height': 1}
        family = {'engineering_choices': {'beam_section_m': section, 'crowns': {}},
                  'braces': []}
        for system, elevation in [('outer', 6.5), ('inner', -10.1)]:
            family[system + '_polygon'] = polygon
            family['engineering_choices']['crowns'][system] = {
                'axis_z_m': elevation, 'section_m': section}
            family['braces'].append({'system': system, 'crown_segments_xy_m': ring,
                                     'segments_xy_m': [*ring, (polygon[0], polygon[2])]})
        for delta, allowed in [(0.00005, True), (0.0002, False)]:
            boundary = [polygon[0], [-41, -16 - delta], *polygon[1:]]
            family['inner_polygon'] = boundary
            self.assertEqual(len(contract.straight_runs(np.asarray(boundary))), 4 if allowed else 5)
            edges = list(zip(boundary, boundary[1:] + boundary[:1]))
            for span in (ring[0], ring[0][::-1]):
                self.assertEqual(contract.on_perimeter(*span, edges), allowed)
            installed = contract.member_sections(family, 'inner', -10.1, crown_only=True)
            self.assertEqual([m['segment'] for m in installed], ring if allowed else ring[2:])
            if allowed:
                contract.check_braces(family)
                contract.check_inner_ring(edges, ring)
            else:
                with self.assertRaisesRegex(ValueError, 'Inner crown off'):
                    contract.check_braces(family)
                with self.assertRaises(ValueError):
                    contract.check_inner_ring(ring, edges)

    def test_common_frame(self):
        angle = 2e-6
        frame = [[np.cos(angle), 0, np.sin(angle)], [0, 1, 0], [-np.sin(angle), 0, np.cos(angle)]]
        definition = dict(element=7, reference_axis_m=[[0, 0, 6.5], [2, 0, 6.5]],
                          reference_frame=np.eye(3), native_initial_frame=frame)
        rotation = [0, 0, .001]
        native = SimpleNamespace(elements={7: ('beam', 1, (3, 4))},
                                 rotations={key: {3: value} for key, value in zip(adapter.ROTATIONS, rotation)})
        point = np.array([-.00004, -.00004, 7])
        location = adapter.crown_point(definition, point)
        np.testing.assert_equal(location, [0, 0, 7])
        motion = np.cross(rotation, adapter.crown_section_placement(definition, location))
        self.assertGreater(abs(motion[1]), adapter.FIELD_ATOL_M)
        node, corrected = adapter.crown_joint_motion(native, definition, point, motion)
        self.assertEqual(node, 3)
        np.testing.assert_allclose(corrected, 0, atol=adapter.FIELD_ATOL_M)
        motion[2] += .004
        self.assertAlmostEqual(adapter.crown_joint_motion(native, definition, point, motion)[1][2], .004)

    def test_cut(self):
        polygon = [[0, 0], [1, 0], [1, 1], [0, 1]]

        class Cell(list):
            def DomainSize(self):
                return self.volume

        def cut(bottom, volume):
            cell = Cell(SimpleNamespace(X0=point[0], Y0=point[1], Z0=level)
                        for point in polygon for level in (bottom, -10.1))
            cell.volume = volume
            element = SimpleNamespace(GetGeometry=lambda: cell, Is=lambda flag: False)
            state = SimpleNamespace(family={'inner_polygon': polygon}, excavated={1},
                                    part=SimpleNamespace(GetElement=lambda key: element),
                                    Kratos=SimpleNamespace(ACTIVE=True))
            return runner.audit_excavation(state, 'inner', -15.1)

        self.assertEqual(cut(-15.1, 5)['target_m3'], 5)
        for bottom, volume in ((-14.9, 4.8), (-15.1, 4.9)):
            with self.assertRaisesRegex(ValueError, 'Incomplete'):
                cut(bottom, volume)

    def test_stage7_failure(self):
        state = SimpleNamespace(family={'input_hashes': {}}, wall_nodes={'stage_2_outer_wall': {}},
                                water_elevation=-10.6, receipt={'stages': [],
                                'support_installations': [{'system': 'outer'}]*4,
                                'excavation_events': [{'system': 'outer', 'bottom_m': -10}]})
        with patch.object(runner.FamilyRunner, 'from_checkpoint', return_value=state), \
             patch.object(replay, 'read_json', return_value={'label': 'stage_7_excavate_1'}), \
             self.assertRaises(replay.ModelReplayFailure):
            replay.verify_common_stage7('', 'branch', state.family, '')


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.cases = {case: {'max_settlement_mm': 90.0004 + index*.001,
                             'max_disp_mm': 35.0004 + index*.04}
                      for index, case in enumerate(scoring.CASES)}
        self.answer = scoring.reference_answer(self.cases)[0]
        self.engineering = dict(raw_maxima_mm=self.cases, native_results_agree=True,
                                raw_evidence={case: dict.fromkeys(scoring.QUANTITIES, True) for case in self.cases},
                                images_fraction=1, memo_fraction=1,
                                saved_cases={case: dict(native=True, log=True, baseline=True)
                                             for case in scoring.CASES})

    def summary(self):
        rows = ['case_label,support_position_m,max_settlement_mm,max_disp_mm']
        for index, (case, row) in enumerate(scoring.answer_cases(self.answer).items()):
            rows.append(f"{case},{index},{row['max_settlement_mm']},{row['max_disp_mm']}")
        return '\n'.join(rows)

    def score(self):
        return scoring.score_delivery(json.dumps(self.answer), self.summary(), self.cases, self.engineering)

    def test_comparison(self):
        for key in scoring.RESPONSES:
            self.answer[key] = round(self.answer[key], 3)
        self.answer[scoring.DERIVED[2]] = 4
        self.assertEqual(self.score()['score'], 1)
        self.answer['pos_0m_max_disp_mm'] += .1
        result = self.score()
        self.assertFalse(result['fields'][scoring.DERIVED[3]]['passed'])
        self.assertEqual(sum(row['passed'] for row in result['comparison_checks']['answer'].values()), 9)
        for case in scoring.CASES:
            self.answer[f'{case}_max_disp_mm'] = 35
        self.engineering['raw_maxima_mm'] = scoring.answer_cases(self.answer)
        result = self.score()
        self.assertEqual(result['engineering_components']['summary'], .016)
        self.assertEqual(sum(row['passed'] for row in result['comparison_checks']['answer'].values()), 6)

    def test_extrema_coherence(self):
        for case in scoring.CASES:
            self.answer[f'{case}_max_disp_mm'] += .02
        self.assertEqual(self.score()['engineering_components']['summary'], 0)

    def test_csv_partial(self):
        rows = self.summary().splitlines()
        for partial in (rows[:-1], rows + [rows[-1]], rows[:-1] + ['pos_4m,4,nan,35'],
                        rows[:-1] + ['pos_5m,4,90,35']):
            result = scoring.score_delivery(json.dumps(self.answer), '\n'.join(partial),
                                            self.cases, self.engineering)
            self.assertEqual(result['score'], .984)
            self.assertFalse(result['csv_consistent_with_answer'])
            self.assertFalse(result['comparison_checks']['summary_cases']['pos_4m'])

    def test_raw_dependencies(self):
        decision = {key: self.answer[key] for key in scoring.DERIVED}
        decision['recommended_position_m'] = 0
        for key in ('recommendation_reason', 'assumptions', 'limitations', 'installation_tradeoff', 'rerun_instructions'):
            decision[key] = 'Synthetic proxy fixture, not evidence of a completed solve.'
        files = {'answer.json': json.dumps(self.answer).encode(), 'support_position_engineering_memo.md':
                 f'```support-decision\n{json.dumps(decision)}\n```'.encode()}
        for absent, expected, percentages in (([], 1, [True, True]), ([0], .7853, [False, True]),
                                              ([1], .831, [True, True]), ([2], .7496, [False, False]),
                                              ([4], .7853, [True, False]), (range(5), .40, [False, False])):
            evidence = {case: dict.fromkeys(scoring.QUANTITIES, index not in absent)
                        for index, case in enumerate(self.cases)}
            proxy = scoring.assess_presentation(files, self.cases, evidence)
            self.engineering.update(raw_evidence=evidence, memo_fraction=proxy['memo_fraction'],
                                    raw_maxima_mm={case: row for index, (case, row) in enumerate(self.cases.items())
                                                   if index not in absent})
            record = self.score()
            self.assertEqual(record['score'], expected)
            self.assertEqual([record['fields'][key]['passed'] for key in scoring.DERIVED[:2]], percentages)
            self.assertEqual(record['engineering_components']['completeness'], .12)
            self.assertEqual(sum(record['comparison_checks']['summary_cases'].values()), 5-len(absent))

    def test_raw_selection(self):
        stations = [dict(monitor=f'DBC{index}', xyz_m=[index, 0, 6.5], u_m=[0, 0, -.09])
                    for index in range(1, 11)]
        profiles = [dict(monitor=f'CX{index}', xyz_m=[index, 0, height], u_m=[.035, 0, 0])
                    for index in range(1, 11) for height in (-26.5, 7)]
        native = dict(stations=stations, profiles=profiles)
        with tempfile.TemporaryDirectory(dir='.') as folder:
            root = Path(folder)
            case = 'pos_2m'
            target = root / 'results' / case / 'independent_monitors.json'
            target.parent.mkdir(parents=True)
            for payload in ('[]', '{}', '{"stations": [], "profiles": []}'):
                target.write_text(payload)
                self.assertIsNone(scoring.find_raw_table(root, case)[1])
            target.write_text(json.dumps(dict(stations=stations)))
            evidence = scoring.monitor_evidence(scoring.find_raw_table(root, case)[1], native)
            self.engineering['raw_evidence'][case] = evidence
            missing = self.score()['comparison_checks']['missing_raw_evidence']
            self.assertEqual(missing, {'pos_2m_max_disp_mm': [case], scoring.DERIVED[-1]: [case]})
            fallback = root / case / target.name
            fallback.parent.mkdir()
            fallback.write_text(json.dumps(native))
            path, table = scoring.find_raw_table(root, case)
            self.assertEqual(path, fallback)
            self.assertTrue(all(scoring.monitor_evidence(table, native).values()))
            self.assertTrue(scoring.compare_monitors(table, native))
            for row in table['profiles']:
                row['u_m'] = [0, 0, 0]
            self.assertEqual(scoring.monitor_evidence(table, native),
                             {'max_settlement_mm': True, 'max_disp_mm': False})
            table['stations'][0]['xyz_m'][0] += 1
            self.assertFalse(scoring.monitor_evidence(table, native)['max_settlement_mm'])

    def test_ancillary(self):
        with tempfile.TemporaryDirectory(dir='.') as folder:
            root = Path(folder)
            self.assertEqual(evaluate.check(root)['status'], 'zero')
            (root / 'answer.json').write_text(json.dumps(self.answer))
            (root / evaluate.MODEL).mkdir()
            self.assertEqual(evaluate.check(root)['status'], 'zero')
            for name in scoring.FAMILY_FILES:
                (root / evaluate.MODEL / name).touch()
            with patch.object(contract, 'validate_model', return_value={}):
                self.assertEqual(evaluate.check(root)['status'], 'replay')
        for payload in (b'', b'not a PNG'):
            files = dict.fromkeys(scoring.ROOT_DELIVERABLES, payload)
            proxy = scoring.assess_presentation(files, self.cases, self.engineering['raw_evidence'])
            missing = proxy['images'][scoring.REQUIRED_IMAGES[0]]
            self.engineering['images_fraction'] = (4 + missing)/5
            self.assertEqual(self.score()['score'], .98)
        self.engineering['images_fraction'] = 1
        for row in self.engineering['saved_cases'].values():
            row['log'] = False
        self.assertEqual(self.score()['score'], .97)
        for row in self.engineering['saved_cases'].values():
            row.update(log=True, native=False)
        self.engineering['native_results_agree'] = False
        self.assertEqual(self.score()['score'], .88)

    def test_native_position(self):
        def case():
            return adapter.NativeResult(nodes={1: [0, 0, -12.1]}, fields={'ux': {1: .012}}, active={2})

        expected = case()
        delivery.compare_case(case(), expected)
        for attribute, value in [('nodes', {1: [0, 0, -11.1]}), ('fields', {'ux': {1: .0121}}), ('active', set())]:
            stale = case()
            setattr(stale, attribute, value)
            with self.assertRaises(ValueError):
                delivery.compare_case(stale, expected)

    def test_constraint_weights(self):
        def case(weights, masters=(2708, 2709), offset=2.78775e-05):
            key = (3690, 'DISPLACEMENT_X')
            return adapter.NativeResult(nodes={1: [0, 0, 0]}, fields={'ux': {1: 0}},
                                        constraints={key: (2311, offset, weights, masters)})

        expected = case((0.0, 1.0))
        delivery.compare_case(case((7.99361e-15, 1.0)), expected)
        for wrong in (case((1e-6, 1.0)), case((0.0, 1.00001)), case((0.0,)),
                      case((0.0, 1.0), masters=(2709, 2708)), case((0.0, 1.0), offset=4e-05)):
            with self.assertRaisesRegex(ValueError, 'constraints differ'):
                delivery.compare_case(wrong, expected)

    def test_handoff(self):
        with tempfile.TemporaryDirectory(dir='.') as folder:
            root = Path(folder)
            receipt = dict(case='pos_2m', input_hashes={}, requested_scope_completed=True,
                           stage_9_native_solve_completed=True, excavation_events=[],
                           stages=[dict(label='stage_9_excavate_1', active_elements=7,
                                        excavated_soil_elements=5, water_elevation_m=-15.6)])
            baseline = {1: [0, 0, .01]}
            (root / 'crown_geometry.json').write_text('[]')
            np.savez(root / delivery.BASELINE, node_ids=[1], displacement_m=list(baseline.values()))
            self.assertEqual(set(delivery.check_handoff(root, receipt, baseline, [])), {'log'})
            (root / 'receipt.json').write_text(json.dumps(receipt))
            self.assertEqual(delivery.check_handoff(root, receipt, baseline, []), {})
            receipt['case'] = 'pos_4m'
            baseline[1][0] = .003
            self.assertEqual(set(delivery.check_handoff(root, receipt, baseline, [])), {'log', 'baseline'})


class RerunEvidence(unittest.TestCase):
    def test_custom_scripts(self):
        from presentation import utility_evidence
        with tempfile.TemporaryDirectory() as tmp:
            family = Path(tmp) / 'model_family'
            (family / 'tools').mkdir(parents=True)
            target = family / 'tools' / 'reproduce.sh'
            instruction = 'Run bash model_family/tools/reproduce.sh from output.'
            target.write_text('#!/bin/sh')
            self.assertEqual(utility_evidence(family, instruction)['present'], ['tools/reproduce.sh'])
            target.write_bytes(b'')
            self.assertTrue(utility_evidence(family, instruction)['missing'])
            target.unlink()
            self.assertTrue(utility_evidence(family, instruction)['missing'])
            self.assertFalse(utility_evidence(family, 'Use SOFTWARE/scripts/native_family_runner.py')['missing'])


if __name__ == '__main__':
    unittest.main()
