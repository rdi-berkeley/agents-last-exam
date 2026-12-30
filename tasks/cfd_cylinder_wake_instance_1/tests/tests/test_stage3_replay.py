import copy
import math
from pathlib import Path
import tempfile
import unittest

import numpy as np

from cwb_eval.stage3_replay import ACTION_FIELDS, FORCE_FIELDS, authenticate_history, compare_history
from cwb_eval.reporting import reporting_score, REPORT_CHECKS, SCENARIOS
from cwbench.config import derived, load_config
from cwbench.stage3 import scenario_config


class Stage3ReplayTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.baseline = {"Cd_mean": 1.36, "Cl_rms": .25}
        self.forces = []
        self.actions = []
        for index in range(200):
            current = 40 + index * .017
            angle = index * .1
            alpha = .2 * math.sin(angle)
            torque = -800 * math.sin(angle)
            omega = alpha * derived(self.cfg)["omega_per_alpha"]
            self.forces.append(dict(zip(FORCE_FIELDS, (current, current / 17, 1.4 + .02 * math.cos(angle),
                .15 * math.sin(angle), torque, alpha, omega, max(0, -torque * omega)))))
            self.actions.append(dict(zip(ACTION_FIELDS, (current, current / 17, index, alpha,
                alpha + .001, alpha + .001, 0, 0))))

    def check(self, actual, fields=FORCE_FIELDS):
        native = self.forces if fields == FORCE_FIELDS else self.actions
        return compare_history(actual, native, fields, self.cfg, self.baseline)

    def test_alternative_serialization_order_and_roundoff(self):
        for native, fields in ((self.forces, FORCE_FIELDS), (self.actions, ACTION_FIELDS)):
            actual = [{key: f"{value:.9e}" for key, value in row.items()} for row in reversed(native)]
            self.assertTrue(self.check(actual, fields)["passed"])
        actual = copy.deepcopy(self.forces)
        for row in actual:
            row["Cd"] += 1e-5
            row["Cl"] += 1e-5
        self.assertTrue(self.check(actual)["passed"])

    def test_moment_preserving_force_permutation(self):
        actual = copy.deepcopy(self.forces)
        for index, row in enumerate(actual):
            row["Cd"] = self.forces[-index - 1]["Cd"]
            row["Cl"] = self.forces[-index - 1]["Cl"]
        for field in ("Cd", "Cl"):
            self.assertAlmostEqual(np.mean([row[field] for row in actual]), np.mean([row[field] for row in self.forces]))
            self.assertAlmostEqual(np.std([row[field] for row in actual]), np.std([row[field] for row in self.forces]))
        self.assertFalse(self.check(actual)["passed"])

    def test_every_force_field_and_pre_window_sample(self):
        for field in FORCE_FIELDS:
            with self.subTest(field=field):
                actual = copy.deepcopy(self.forces)
                actual[0][field] += 1000
                self.assertFalse(self.check(actual)["passed"])

    def test_every_action_field(self):
        for field in ACTION_FIELDS:
            with self.subTest(field=field):
                actual = copy.deepcopy(self.actions)
                actual[-1][field] += 10
                self.assertFalse(self.check(actual, ACTION_FIELDS)["passed"])

    def test_missing_extra_duplicate_shifted_nonfinite_records(self):
        variants = [[], self.forces[:-1], self.forces + self.forces[:1]]
        duplicate = copy.deepcopy(self.forces)
        duplicate[-1] = duplicate[-2]
        variants.append(duplicate)
        for invalid in (float("nan"), float("inf"), "bad", None):
            mutated = copy.deepcopy(self.forces)
            mutated[0]["Cd"] = invalid
            variants.append(mutated)
        for actual in variants:
            self.assertFalse(self.check(actual)["passed"])

    def test_failed_runs_do_not_authenticate(self):
        for run in ({}, {"host": {"status": "failed"}}):
            self.assertFalse(authenticate_history(self.forces, self.actions, run, self.cfg, self.baseline)["passed"])

    def test_optional_snapshot_force_and_unused_terminal_command(self):
        self.assertTrue(self.check(self.forces[1:])["passed"])
        self.assertTrue(self.check(self.actions[:-1], ACTION_FIELDS)["passed"])
        self.assertFalse(self.check(self.forces[2:])["passed"])
        self.assertFalse(self.check(self.actions[:-2], ACTION_FIELDS)["passed"])
        self.assertFalse(self.check(self.actions[1:], ACTION_FIELDS)["passed"])
        changed = copy.deepcopy(self.forces[1:])
        changed[-1]['Cl'] += .1
        self.assertFalse(self.check(changed)["passed"])

    def test_invalid_native_evidence_is_infrastructure_error(self):
        with self.assertRaises(RuntimeError):
            compare_history(self.forces, [], FORCE_FIELDS, self.cfg, self.baseline)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(RuntimeError):
                authenticate_history(self.forces, self.actions,
                    {"host": {"status": "complete"}, "case": str(Path(folder))}, self.cfg, self.baseline)

    def test_reporting_requires_every_scenarios_native_correspondence(self):
        records = {name: {"checks": {field: True for field in REPORT_CHECKS}, "authenticated": True}
                   for name in SCENARIOS}
        self.assertEqual(reporting_score(records), 1)
        for name in SCENARIOS:
            changed = copy.deepcopy(records)
            changed[name]["authenticated"] = False
            self.assertEqual(reporting_score(changed), .75)
        for record in records.values():
            record["authenticated"] = False
        self.assertEqual(reporting_score(records), 0)

    def test_both_public_numerics_keep_physics_and_default_unchanged(self):
        scenario = self.cfg['stage3']['dev_scenarios']['D1']
        default = scenario_config(scenario)
        alternative = scenario_config(scenario, numerics={'div_U': 'Gauss LUST grad(U)',
                                                          'piso': {'nCorrectors': 3}})
        self.assertEqual(default['physics'], alternative['physics'])
        self.assertEqual(default['mesh'], alternative['mesh'])
        self.assertEqual(default['numerics']['piso']['nCorrectors'], 2)
        self.assertEqual(alternative['numerics']['piso']['nCorrectors'], 3)
        self.assertEqual(alternative['numerics']['div_U'], 'Gauss LUST grad(U)')


if __name__ == "__main__":
    unittest.main()
