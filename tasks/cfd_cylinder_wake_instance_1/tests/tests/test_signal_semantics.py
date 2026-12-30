import json
from collections import namedtuple
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

from starter import FUNCTIONS, completion_gates, scores
from starter_probe import describe, signal_evidence
from starter_signals import SIGNALS, SAMPLE_COUNTS, assess_signals, consumer_evidence


class RecordingVerification:
    def __init__(self, verdict=1.0):
        self.verdict = verdict
        self.calls = []

    def check(self, name, result):
        self.calls.append(('check', name, result.score))
        return result.score

    def judge(self, kind, name, **arguments):
        self.calls.append((kind, name, json.loads(Path(arguments['files'][0]).read_text())))
        return self.verdict


class SignalSemanticsTests(unittest.TestCase):
    def evidence(self, returned):
        return {'signals.' + name: {'samples': [{'returned': returned} for _ in range(count)]}
                for name, count in zip(SIGNALS, SAMPLE_COUNTS)}

    def test_representations_follow_identical_judgment_path(self):
        for returned in (.125, [.125, 24], {'frequency': .125}, {'steady': True},
                         [{'begin': 8, 'end': 16}], {'attributes': {'converged': True}}):
            with self.subTest(returned=returned), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                verification = RecordingVerification()
                result = assess_signals(verification, self.evidence(returned), root, root)
                self.assertEqual(len(verification.calls), 6)
                self.assertEqual({call[0] for call in verification.calls}, {'llm'})
                self.assertTrue(all(check['ok'] for check in result.values()))
                for _, _, payload in verification.calls:
                    self.assertEqual(payload['execution']['samples'][0]['returned'], returned)

    def test_missing_and_stubs_are_zero_without_judge(self):
        for evidence in ({}, {'signals.' + name: {'samples': [
                {'exception': {'type': 'NotImplementedError'}} for _ in range(count)]}
                for name, count in zip(SIGNALS, SAMPLE_COUNTS)}):
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                verification = RecordingVerification()
                result = assess_signals(verification, evidence, root, root)
                self.assertEqual({call[0] for call in verification.calls}, {'check'})
                self.assertFalse(any(check['ok'] for check in result.values()))

    def test_wrong_semantics_propagate_through_existing_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = assess_signals(RecordingVerification(0), self.evidence('incorrect'), root, root)
            checks = {name: {'ok': True} for names in FUNCTIONS.values() for name in names}
            checks.update(result)
            implementation = scores(checks, [])
            self.assertEqual(implementation, {'stage1': 5 / 11, 'stage2': 1, 'stage3': 1})
            gates = completion_gates(dict.fromkeys(['overall', 'stage1', 'stage2', 'stage3'], 1),
                                     1, implementation)
            self.assertEqual(gates['S1.a.inputs'], 5 / 11)
            self.assertEqual(gates['S2.a.files'], 1)

    def test_consumer_is_optional_data_not_executed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertIn('not required', consumer_evidence(root)['note'])
            path = root / 'src/cwbench/stage1.py'
            path.parent.mkdir(parents=True)
            path.write_text('raise RuntimeError("must never execute")\n'
                            'def analyse():\n    return signals.spectrum_peak(times, lift)\n')
            evidence = consumer_evidence(root)
            self.assertIn('spectrum_peak', evidence['selected_source'])
            self.assertNotIn('must never execute', evidence['selected_source'])

    def test_return_evidence_preserves_scalar_record_and_object_semantics(self):
        peak_type = namedtuple('Peak', 'hertz')
        self.assertEqual(describe(np.float64(.125)), .125)
        self.assertIs(describe(np.bool_(True)), True)
        self.assertEqual(describe(peak_type(.125)), {'hertz': .125})
        self.assertEqual(describe(SimpleNamespace(steady=True))['attributes'], {'steady': True})
        self.assertEqual(describe([{'begin': 8, 'end': 16}]), [{'begin': 8, 'end': 16}])

    def test_large_array_evidence_has_fixed_deterministic_selection(self):
        for length in (33, 20001, 100000):
            evidence = describe(np.arange(length))
            self.assertEqual(evidence['length'], length)
            self.assertEqual(len(evidence['sampled_values']), 32)
            self.assertEqual(evidence['sampled_values'][0], 0)
            self.assertEqual(evidence['sampled_values'][-1], length - 1)

    def test_executed_fixture_sampling_matches_public_uniform_scope(self):
        calls = []

        def function(module, name):
            def operation(*arguments, **keywords):
                differences = np.diff(arguments[0])
                self.assertTrue(np.allclose(differences, differences[0]))
                calls.append(name)
                return None
            return operation

        evidence = signal_evidence(function)
        for name, count in zip(SIGNALS, SAMPLE_COUNTS):
            self.assertEqual(calls.count(name), count)
            self.assertEqual(len(evidence['signals.' + name]['samples']), count)
        frequencies = evidence['signals.spectrum_peak']['samples']
        self.assertEqual(frequencies[0]['expected_semantics']['frequency'], .125)
        self.assertAlmostEqual(frequencies[1]['expected_semantics']['frequency'], .125 / .17)
        statistics = evidence['signals.window_stats']['samples'][0]['expected_semantics']
        self.assertAlmostEqual(statistics['mean'], 18.5, delta=.002)
        self.assertGreater(statistics['raw_rms'], statistics['fluctuation_rms'])


if __name__ == '__main__':
    unittest.main()
