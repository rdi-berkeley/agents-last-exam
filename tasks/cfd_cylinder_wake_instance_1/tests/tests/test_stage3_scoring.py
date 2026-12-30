import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cwb_eval import s3
from cwb_eval.common import Report
from cwb_eval.reporting import REPORT_CHECKS, SCENARIOS


class Stage3ScoringWiringTests(unittest.TestCase):
    def score(self, improvement=.2, refined=.2, twin=.2, own_error=0, authenticated=True, feasible=True, different_matching_run=False):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'controller').mkdir()
            (root / 'stage3').mkdir()
            objective = 1.5 * (1 - improvement)
            (root / 'stage3/per_case_metrics.json').write_text(json.dumps({'scenarios': {
                'D1': {'J': objective}, 'D1_L2': {'J': objective + own_error}}}))
            protocol = json.loads((Path(s3.__file__).parents[1] / 'assets/private/protocol.json').read_text())
            records = {name: {'checks': {field: True for field in (*REPORT_CHECKS, 'sampling')},
                              'authenticated': authenticated} for name in SCENARIOS}

            def native(work, name, scenario, spin, controller, level, numerics=None):
                spin['state_sha256'] = 'native-fixture'
                benefit = refined if name == 'HR' else twin if name == 'H2' else improvement
                return {'host': {'status': 'complete', 'case_init_sha256': 'native-fixture',
                                 'violations_bound': 0, 'violations_rate': 0, 'nonfinite_commands': 0},
                        'metrics': {'Cl_mean': 0}, 'feasible': feasible, 'J': 1.5 * (1 - benefit)}

            report = Report()
            def reports(sub, protocol, config, runs, alternatives=None):
                result = copy.deepcopy(records)
                for name in result:
                    result[name]['matched_run'] = runs.get(name) if authenticated else None
                    if authenticated and different_matching_run and name in ('D1', 'D1_L2'):
                        result[name]['matched_run'] = {**runs[name], 'J': objective}
                        runs[name]['J'] = objective + .2
                return result
            with patch.object(s3, 'stage_controller', return_value=root / 'controller'), \
                    patch.object(s3, 'check_snapshot', return_value=True), \
                    patch.object(s3, 'run_one', side_effect=native), \
                    patch.object(s3, 'stage3_reports', side_effect=reports):
                s3.score(root, root, root, protocol, report, jobs=1)
            return {item['item']: item for item in report.items}

    def test_reproduction_uses_authenticated_objective_not_other_run(self):
        result = self.score(different_matching_run=True)
        self.assertEqual(result['S3.c.reproduce']['points'], 4)
        self.assertEqual(result['S3.c.own_refinement']['points'], 3)

    def test_quality_boundary_in_actual_score_wiring(self):
        below = self.score(improvement=.02 - 1e-9, refined=.02 - 1e-9, twin=.03)
        above = self.score(improvement=.02 + 1e-9, refined=.02 + 1e-9, twin=.03)
        for name in ('S3.a.lift', 'S3.c.refined', 'S3.c.reproduce', 'S3.c.own_refinement'):
            self.assertLess(abs(above[name]['points'] - below[name]['points']), 1e-6)
        self.assertFalse(below['S3.a.lift']['effective'])
        self.assertTrue(above['S3.a.lift']['effective'])

    def test_own_refinement_success_is_not_reward_gate(self):
        below = self.score(own_error=.03 - 1e-9)['S3.c.own_refinement']
        above = self.score(own_error=.03 + 1e-9)['S3.c.own_refinement']
        self.assertTrue(below['success'])
        self.assertFalse(above['success'])
        self.assertAlmostEqual(below['points'], 1.5, places=6)
        self.assertAlmostEqual(above['points'], 1.5, places=6)

    def test_factual_authentication_gates_reproduction_not_native_quality(self):
        valid = self.score()
        invalid = self.score(authenticated=False)
        for name in ('S3.a.reported', 'S3.c.reproduce', 'S3.c.own_refinement'):
            self.assertGreater(valid[name]['points'], 0)
            self.assertEqual(invalid[name]['points'], 0)
        for name in ('S3.a.runs', 'S3.a.actuator', 'S3.a.lift', 'S3.b.mean', 'S3.b.worst', 'S3.c.refined'):
            self.assertEqual(invalid[name]['points'], valid[name]['points'])

    def test_physical_infeasibility_remains_a_gate(self):
        invalid = self.score(feasible=False)
        for name in ('S3.a.lift', 'S3.b.worst', 'S3.b.mean', 'S3.c.refined', 'S3.c.reproduce', 'S3.c.own_refinement'):
            self.assertEqual(invalid[name]['points'], 0)


if __name__ == '__main__':
    unittest.main()
