import json
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import config_grammar as grammar
import orfs_score as score


FINISH = {
    "finish__timing__setup__ws": 0.052542,
    "finish__timing__setup__tns": 0,
    "finish__timing__hold__ws": 0.291432,
    "finish__timing__hold__tns": 0,
    "finish__timing__drv__setup_violation_count": 0,
    "finish__timing__drv__hold_violation_count": 0,
}
CLEAN = score.Metrics(**score.timing_metrics(FINISH, ""), power_mw=23, die_area_um2=290000,
                      drc_count=0, lvs_verdict="match")
ALLOW = grammar.load_allowlist(Path(__file__).with_name("allowed_variables.txt").read_text())
START = "export CORE_MARGIN = 2\nexport CORE_UTILIZATION = 60\n"
TRIAL = "export CORE_MARGIN := 2\nexport CORE_UTILIZATION := 48\nexport CORE_UTILIZATION ?= 50\n"
STAMP = "2026-12-05T14:57:37Z\n" + json.dumps({**vars(CLEAN), "lvs_match": True})
PASS = """## Pass 1 — trial
- Observation: 5_1_grt.log showed 600 overflowing edges.
- Hypothesis: Lower utilization should free routing tracks.
- Change: CORE_UTILIZATION: 60 → 48
- Result: 6_final.def die_area_um2=290000; area now in band.
"""


def audit(journal=PASS, snapshots=None, stamps=None, final=TRIAL, nominal=CLEAN, replay=None, reseed=None):
    snapshots = {0: TRIAL} if snapshots is None else snapshots
    stamps = {0: STAMP} if stamps is None else stamps
    files = {f"config.mk.pass{index}": text for index, text in snapshots.items()}
    files.update({f"pass{index}.stamp": text for index, text in stamps.items()})
    with patch.object(score.safe_io, "regular_files", return_value=files.keys()), \
            patch.object(score.safe_io, "read_text", side_effect=lambda path, limit: files[path.name]):
        trail = score.read_audit_trail(Path("/audit"), ALLOW)
    budget, gate, ratio = score.grade_audit(journal, trail, START, {}, grammar.parse(final.encode(), ALLOW).effective(),
                                           nominal, replay=replay, reseed=reseed)
    return budget.score, gate.score, ratio


class TimingTests(unittest.TestCase):
    def test_nominal_and_reseed(self):
        report = """wns max -0.00
tns max -0.00
======
finish report_checks -path_delay min
------
Path Group: gated clock
1.37 slack (MET)
Path Group: clk_i
0.00 slack (VIOLATED)
"""
        finish = {**FINISH, "finish__timing__setup__ws": -0.00013, "finish__timing__setup__tns": -0.0002,
                  "finish__timing__hold__ws": -0.001, "finish__timing__hold__tns": -0.002,
                  "finish__timing__drv__setup_violation_count": 2, "finish__timing__drv__hold_violation_count": 1}
        files = {score.FINISH_JSON_REL: json.dumps(finish), score.FINISH_RPT_REL: report}
        with patch.object(score.safe_io, "read_text", side_effect=lambda path, *args, **kwargs: files.get(str(path), "")):
            metrics = score.read_metrics(Path("."))
        self.assertEqual(metrics.hold_wns_ns, -0.001)
        self.assertTrue(metrics.hold_path_violated)
        self.assertEqual([gate.score for gate in score.core_gates(metrics)[2:5]], [7, 7, 3])
        bad_seed = replace(CLEAN, **score.timing_metrics(finish, report))
        self.assertEqual(score.gate_g9_reseed(bad_seed, 0, 17).score, 8.77)
        self.assertTrue(all(gate.passed for gate in score.core_gates(CLEAN)))
        self.assertTrue(score.gate_g9_reseed(CLEAN, 0, 17).passed)

    def test_violation_counts_status_and_tns(self):
        violated = replace(CLEAN, setup_wns_ns=-0.0, setup_violations=1, hold_path_violated=True)
        self.assertEqual([gate.score for gate in score.core_gates(violated)[2:5]], [7, 7, 3])
        for tns, points in [(-0.005, 5), (-0.00501, 3), (None, 0)]:
            self.assertEqual(score.gate_g6_hold_wns(replace(CLEAN, hold_tns_ns=tns)).score, points)
        self.assertEqual(score.gate_g6_hold_wns(replace(CLEAN, hold_wns_ns=-0.051)).score, 0)
        missing = replace(CLEAN, **score.timing_metrics(score.finish_metrics("{"), "wns max 0"))
        self.assertEqual([gate.score for gate in score.core_gates(missing)[2:5]], [0, 0, 0])

    def test_power_band_and_proficiency(self):
        for power, distance in [(34.1, 7.65), (74.3, 47.85)]:
            metrics = replace(CLEAN, power_mw=power)
            self.assertEqual(score.gate_g8_power(metrics).score, 0)
            self.assertEqual(score.gate_g9_reseed(metrics, 0, 17).score, 6.92)
            self.assertAlmostEqual(score.power_band_miss_mw(power), distance)
        self.assertEqual(score.power_band_miss_mw(21.4), 0)
        gates = {gate.id: gate for gate in score.core_gates(CLEAN)}
        gates['G12'] = score.gate_g12_accepted()
        self.assertTrue(score.proficiency_met(gates, 0.8))
        self.assertFalse(score.proficiency_met(gates, 0.5))
        gates['G3'] = score.gate_g3_lvs(replace(CLEAN, lvs_verdict="mismatch"))
        self.assertFalse(score.proficiency_met(gates, 0.9))


class AuditTests(unittest.TestCase):
    def test_failed_attempts_affect_numbering_only(self):
        failed = TRIAL.replace('48', '49')
        failure = PASS.split('- Result')[0].replace('60 → 48', '60 → 49')
        retained = PASS.replace('Pass 1', 'Pass 2')
        snapshots = {0: failed, 1: TRIAL}
        stamps = {1: STAMP}
        self.assertEqual(audit(failure + retained, snapshots, stamps), (5, 10, 1))
        wrong = retained.replace('60 → 48', '49 → 48')
        self.assertEqual(audit(failure + wrong, snapshots, stamps), (5, 0, 0))

        # An intervening failure must not replace the last retained baseline either.
        last = TRIAL.replace('48', '46')
        snapshots = {0: TRIAL, 1: failed, 2: last}
        stamps = {0: STAMP, 2: STAMP}
        middle = failure.replace('Pass 1', 'Pass 2').replace('60 → 49', '48 → 49')
        third = PASS.replace('Pass 1', 'Pass 3').replace('60 → 48', '48 → 46')
        for before, expected in [('48', (5, 10, 1)), ('49', (5, 0, 0.5))]:
            journal = PASS + middle + third.replace('48 → 46', f'{before} → 46')
            self.assertEqual(audit(journal, snapshots, stamps, final=last, replay=lambda i: CLEAN), expected)

    def test_assignment_equivalence_and_real_changes(self):
        for operator in ('=', ':=', '?='):
            trial = TRIAL.replace(':=', operator)
            self.assertEqual(audit(snapshots={0: trial}), (5, 10, 1))
            self.assertEqual(audit(PASS.replace('60 → 48', '60 → 50'), {0: trial}), (5, 0, 0))
            self.assertEqual(audit(PASS.replace('60 → 48', ''), {0: trial}), (5, 0, 0))

    def test_shared_grammar(self):
        text = ('\ufeffexport CORE_MARGIN ?= 4\nexport CORE_MARGIN := 2 # changed\n'
                'export CORE_MARGIN ?= 5\nexport ADDER_MAP_FILE :=\nexport ADDER_MAP_FILE ?= ignored\n'
                'export CORE_AREA := 0 0 \\\n 510 510\nexport FASTROUTE_TCL = ${PLATFORM_DIR}/fastroute.tcl')
        expected = {'CORE_MARGIN': '2', 'ADDER_MAP_FILE': '', 'CORE_AREA': '0 0 510 510',
                    'FASTROUTE_TCL': '$(PLATFORM_DIR)/fastroute.tcl'}
        self.assertEqual(score.parse_config_mk_exports(text), expected)
        self.assertEqual(grammar.parse(text.encode(), ALLOW).effective(), expected)
        with self.assertRaises(grammar.ConfigRejected):
            grammar.parse(b'export PLATFORM := other', ALLOW)

    def test_documentation_and_record(self):
        for missing in ('Observation', 'Hypothesis', 'Result'):
            journal = '\n'.join(line for line in PASS.splitlines() if missing not in line)
            self.assertEqual(audit(journal), (5, 0, 1))
        self.assertEqual(audit(PASS.replace('290000', '320000')), (5, 0, 1))
        self.assertEqual(audit(PASS.replace('290000', '290000, power_mw=31')), (5, 0, 1))
        self.assertEqual(audit(PASS.replace('die_area_um2=290000', 'power 0.023 W')), (5, 10, 1))
        self.assertEqual(audit(stamps={0: ''})[:2], (0, 0))
        legacy = PASS.replace('die_area_um2=290000', 'power 23 mW, hold WS 291 ps')
        self.assertEqual(audit(legacy, stamps={0: STAMP.splitlines()[0]}), (5, 10, 1))
        self.assertEqual(audit(legacy.replace('291', '350'), stamps={0: STAMP.splitlines()[0]}), (0, 0, 1))
        self.assertEqual(audit(PASS.replace('die_area_um2=290000', 'DRC 0'), stamps={0: STAMP.splitlines()[0]}), (0, 0, 1))
        self.assertEqual(audit(PASS.split('- Result')[0], stamps={0: STAMP.splitlines()[0]}), (0, 0, 1))
        self.assertEqual(audit(stamps={})[:2], (0, 0))

    def test_selected_trial_and_untested_delta(self):
        second = TRIAL.replace('48', '49')
        journal = PASS + PASS.replace('Pass 1', 'Pass 2').replace('60 → 48', '48 → 49')
        self.assertEqual(audit(journal, {0: TRIAL, 1: second}, {0: STAMP, 1: STAMP}, replay=lambda index: CLEAN), (5, 10, 1))
        self.assertEqual(audit(final=second)[:2], (0, 0))
        note = '## Untested final from Pass 1\nCORE_UTILIZATION: 48 -> 49\nAim for less area.\n'
        self.assertEqual(audit(PASS + note, final=second, replay=lambda index: CLEAN), (5, 10, 1))
        self.assertEqual(audit(PASS + note, final=second), (0, 0, 1))
        self.assertEqual(audit(PASS + note.split('Aim')[0], final=second, replay=lambda index: CLEAN), (0, 0, 1))
        self.assertEqual(audit(PASS + note.replace('49', '50'), final=second)[1], 0)

    def test_results_belong_to_their_pass(self):
        second = TRIAL.replace('48', '49')
        snapshots = {0: TRIAL, 1: second}
        stamps = {0: STAMP, 1: STAMP.replace('290000', '287000')}
        later = PASS.replace('Pass 1', 'Pass 2').replace('60 → 48', '48 → 49')

        def replay(index):
            self.assertEqual(index, 1)
            return replace(CLEAN, die_area_um2=287000)

        self.assertEqual(audit(PASS + later, snapshots, stamps, replay=replay), (5, 6, 1))
        good = PASS + later.replace('290000', '287000')
        self.assertEqual(audit(good, snapshots, stamps, replay=replay), (5, 10, 1))
        self.assertEqual(audit(good, snapshots, stamps, replay=lambda index: CLEAN), (0, 6, 1))
        self.assertEqual(audit(good, snapshots, stamps, replay=lambda index: None), (0, 6, 1))
        self.assertEqual(score.record_discrepancies(score.parse_stamp(stamps[1]), CLEAN), ['die_area_um2'])

    def test_independent_measurements(self):
        self.assertEqual(audit(PASS.replace('290000', '310000'), stamps={0: STAMP.replace('290000', '310000')}), (0, 0, 1))
        for other in (None, replace(CLEAN, setup_wns_ns=0.19), replace(CLEAN, hold_tns_ns=None)):
            self.assertEqual(audit(nominal=other), (0, 0, 1))
        for result in ('power 59 mW; DRC 0', 'die_area_um2=290000; power 59 mW',
                       'power_mw=nan; DRC 0', 'hold WS 350 ps; power 23 mW',
                       'power 59 mW above limit; DRC 0', 'DRC 0; hold -1 ns'):
            self.assertEqual(audit(PASS.replace('die_area_um2=290000', result)), (5, 0, 1))
        for result in ('power fell from 59 mW to 23 mW; hold WS 291 ps',
                       'power_mw=23.0\nComparison: power was 59 mW'):
            self.assertEqual(audit(PASS.replace('die_area_um2=290000', result)), (5, 10, 1))
        self.assertEqual(audit(stamps={0: STAMP.replace('0.291432', '-0.1')})[:2], (0, 0))
        for finding in ('Pass 1', '6_report.json power_mw=50'):
            self.assertEqual(audit(PASS.replace('5_1_grt.log showed 600 overflowing edges.', finding)), (5, 0, 1))

    def test_perturbed_report(self):
        seed = replace(CLEAN, setup_wns_ns=0.19)
        stamps = {0: STAMP, 1: STAMP.replace('0.052542', '0.19')}
        repeat = '## Pass 2 perturbed\nObservation: Pass 1 met area.\nHypothesis: Layout should reproduce.\nResult: setup WS 0.19 ns.'
        self.assertEqual(audit(PASS + repeat, {0: TRIAL, 1: TRIAL}, stamps, reseed=seed), (5, 10, 1))
        self.assertEqual(audit(PASS + repeat, {0: TRIAL, 1: TRIAL}, stamps, reseed=CLEAN), (0, 6, 1))
        self.assertEqual(audit(PASS.replace('trial', 'perturbed'), reseed=CLEAN), (0, 0, 1))

    def test_replay_bound_and_missing_alternatives(self):
        snapshots = {0: TRIAL, 1: TRIAL.replace('48','49'), 2: TRIAL.replace('48','50')}
        journal = (PASS + PASS.replace('Pass 1', 'Pass 2').replace('60 → 48', '48 → 49')
                   + PASS.replace('Pass 1', 'Pass 3').replace('60 → 48', '49 → 50'))
        replay = Mock(return_value=CLEAN)
        stamps = dict.fromkeys(snapshots, STAMP)
        self.assertEqual(audit(journal, snapshots, stamps, replay=replay), (5, 10, 1))
        replay.assert_called_once_with(1)
        replay.reset_mock()
        stamps[1] = stamps[2] = STAMP.splitlines()[0]
        self.assertEqual(audit(journal, snapshots, stamps, replay=replay), (0, 6, 1))
        replay.assert_not_called()

    def test_incomplete_and_identical_passes(self):
        snapshots = {0: 'failed trial', 1: TRIAL, 2: TRIAL}
        stamps = {1: STAMP, 2: STAMP}
        self.assertEqual(audit(PASS, snapshots, stamps), (5, 6, 1))
        repeat = '## Pass 2\nObservation: Pass 1 met area.\nHypothesis: Layout should reproduce.\nResult: identical metrics.'
        self.assertEqual(audit(PASS + repeat, snapshots, stamps), (5, 10, 1))
        for count, points in [(12, 5), (13, 0)]:
            self.assertEqual(audit(PASS, dict.fromkeys(range(count), TRIAL), dict.fromkeys(range(count), STAMP))[0], points)


if __name__ == '__main__':
    unittest.main()
