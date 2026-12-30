import copy
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from results_summary import assess_overall_delivery, inspect_summary, summary_evidence, summary_pages


def coverage_fixtures():
    stages = {
        'stage1': {'Re20': {'Cd': 2.11}, 'Re100': {'mean_Cd': 1.36, 'St': .165},
                   'refinement': {'levels': ['L1', 'L2', 'L3'], 'drag_change': .002}},
        'stage2': {'EXPA': {'nu_m2_s': .156, 'a': .035}, 'EXPB': {'nu_m2_s': .168, 'a': .10}},
        'stage3': {'D1': {'improvement': .17}, 'D2': {'improvement': .16},
                   'D3': {'improvement': .12}, 'D1_L2': {'improvement': .16}},
    }
    pairs = {}
    positive = {'stage1': stages['stage1'], 'stage3': stages['stage3']}
    positive.update({f'metadata{index}': {'note': 'archival annotation'} for index in range(29)})
    positive.update({'stage2': stages['stage2'], 'last': {'note': 'end'}})
    negative = {**positive, 'stage2': {}}
    pairs['object33'] = positive, negative
    pairs['reversed_object33'] = dict(reversed(list(positive.items()))), dict(reversed(list(negative.items())))
    pairs['stage2_first'] = ({'stage2': stages['stage2'], **positive}, {'stage2': {}, **negative})
    for label, wrapper in (
        ('object_wrapper', lambda value: {'analysis': {'deliverable': value}}),
        ('root_array_wrapper', lambda value: [{'description': 'cylinder wake'}, value]),
    ):
        pairs[label] = wrapper(positive), wrapper(negative)
    array = [{'stage1': stages['stage1']}, {'stage3': stages['stage3']}]
    array += [{'note': 'archival annotation'} for index in range(9)]
    array += [{'stage2': stages['stage2']}, {'note': 'end'}]
    array_negative = [*array[:11], {'stage2': {}}, array[12]]
    pairs['array13'] = array, array_negative
    pairs['reversed_array13'] = array[::-1], array_negative[::-1]
    pairs['nested_array13'] = {'study': [array]}, {'study': [array_negative]}
    deep_positive, deep_negative = positive, negative
    for index in range(40):
        deep_positive = {f'wrapper{index}': deep_positive}
        deep_negative = {f'wrapper{index}': deep_negative}
    pairs['deep40'] = deep_positive, deep_negative
    pairs['long_descriptive_key'] = (
        {**{key: value for key, value in stages.items() if key != 'stage2'},
         'Inverse identification ' + 'experiment detail ' * 400: stages['stage2']},
        {**{key: value for key, value in stages.items() if key != 'stage2'},
         'Inverse identification ' + 'experiment detail ' * 400: {}},
    )
    narrative = 'EXPA viscosity is .156 m2/s and amplitude .035; EXPB viscosity .168 m2/s and amplitude .10.'
    for label, padding in (('long_narrative', 1500), ('paged_narrative', 6500)):
        filler = 'Archival note. ' * padding
        pairs[label] = (
            {**stages, 'stage2': {'finding': filler + narrative + filler}},
            {**stages, 'stage2': {}},
        )
    for label, padding in (('paged_object33', 200), ('largest_late_stage2', 8200)):
        large_positive = copy.deepcopy(positive)
        for index in range(29):
            large_positive[f'metadata{index}']['note'] = 'Archival note. ' * padding
        pairs[label] = large_positive, {**large_positive, 'stage2': {}}
    large_array = copy.deepcopy(array)
    for item in large_array[2:11]:
        item['note'] = 'Archival note. ' * 600
    pairs['paged_array13'] = large_array, [*large_array[:11], {'stage2': {}}, large_array[12]]
    return pairs


class CoverageEvidenceTests(unittest.TestCase):
    def test_full_content_and_distinguishable_pairs_regardless_of_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            for label, pair in coverage_fixtures().items():
                observed = []
                for payload in pair:
                    (folder / 'results.json').write_text(json.dumps(payload))
                    evidence, error = summary_evidence(folder)
                    with self.subTest(label=label):
                        self.assertIsNone(error)
                        self.assertEqual(json.loads(evidence), payload)
                    observed.append(evidence)
                with self.subTest(label=label):
                    self.assertNotEqual(*observed)
                    self.assertIn('EXPA', observed[0])
                    self.assertNotIn('EXPA', observed[1])

    def test_every_character_is_observed_without_omission(self):
        for budget in (256, 60000):
            for size in (0, 1, 255, 256, 257, 59999, 60000, 60001, 200000):
                text = ('0123456789' * (size // 10 + 1))[:size]
                observed = ''
                for start, end, page in summary_pages(text, budget):
                    self.assertLessEqual(len(page.encode()), budget)
                    self.assertEqual(page, text[start:end])
                    self.assertLessEqual(start, len(observed))
                    observed += page[len(observed) - start:]
                self.assertEqual(observed, text)

    def test_unicode_and_strings_remain_lossless_at_page_boundaries(self):
        payload = {'very long key ' + '\u6d41' * 11000: {'finding': 'quoted "text" \\ and \n' * 5000}}
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'results.json').write_text(json.dumps(payload, ensure_ascii=False))
            evidence, error = summary_evidence(folder)
            self.assertIsNone(error)
            self.assertEqual(json.loads(evidence), payload)
            self.assertTrue(evidence.isascii())
            self.assertGreater(len(list(summary_pages(evidence))), 1)

    def fake_inspection(self, complete_on=None, failure=None):
        inspection = Mock()
        calls = []

        def judge(*args, **kwargs):
            if failure is not None:
                raise failure
            calls.append(kwargs)
            record = Path(os.environ['ALE_VERIFICATION_PATH'])
            record.write_text(json.dumps({'criteria': [{'reasoning': f'Observed facts through page {len(calls)}'}]}))
            return float(complete_on == len(calls))

        inspection.judge.side_effect = judge
        return inspection, calls

    def test_negative_inspects_all_pages_and_preserves_ledger_and_main_paths(self):
        inspection, calls = self.fake_inspection()
        evidence = 'abcdef' * 400
        with tempfile.TemporaryDirectory() as directory, patch('results_summary.Verification', return_value=inspection):
            work = Path(directory)
            with patch.dict(os.environ, {'ALE_VERIFICATION_PATH': 'main-record', 'ALE_VERDICT_PATH': 'main-verdict'}):
                complete, references = inspect_summary(evidence, work, budget=256)
                self.assertEqual(os.environ['ALE_VERIFICATION_PATH'], 'main-record')
                self.assertEqual(os.environ['ALE_VERDICT_PATH'], 'main-verdict')
            self.assertFalse(complete)
            self.assertEqual(len(calls), len(list(summary_pages(evidence, 256))))
            self.assertEqual(calls[1]['reference'], 'Observed facts through page 1')
            manifest = json.loads((work / 'summary-inspection/coverage.json').read_text())
            self.assertEqual(manifest['uninspected_characters'], 0)
            self.assertEqual(manifest['stop_reason'], 'entire_document_inspected')
            self.assertEqual(manifest['normalized_json_sha256'], hashlib.sha256(evidence.encode()).hexdigest())
            self.assertEqual(len(references), 2)
            inspection.write.assert_called_once()

    def test_early_exit_only_after_all_three_summaries_are_observed(self):
        inspection, calls = self.fake_inspection(complete_on=2)
        with tempfile.TemporaryDirectory() as directory, patch('results_summary.Verification', return_value=inspection):
            work = Path(directory)
            complete, references = inspect_summary('text' * 1000, work, budget=256)
            self.assertTrue(complete)
            self.assertEqual(len(calls), 2)
            manifest = json.loads((work / 'summary-inspection/coverage.json').read_text())
            self.assertGreater(manifest['uninspected_characters'], 0)
            self.assertEqual(manifest['stop_reason'], 'all_three_summaries_observed')

    def test_judge_failure_propagates_and_restores_record_environment(self):
        inspection, calls = self.fake_inspection(failure=RuntimeError('Judge unavailable'))
        previous = {key: os.environ.get(key) for key in ('ALE_VERIFICATION_PATH', 'ALE_VERDICT_PATH')}
        with tempfile.TemporaryDirectory() as directory, patch('results_summary.Verification', return_value=inspection):
            with self.assertRaisesRegex(RuntimeError, 'Judge unavailable'):
                inspect_summary('text' * 1000, Path(directory), budget=256)
        self.assertEqual(previous, {key: os.environ.get(key) for key in previous})
        inspection.write.assert_not_called()

    def test_paged_delivery_keeps_existing_score_and_no_auxiliary_rewards(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / 'results.json').write_text(json.dumps({'text': 'a' * 60001}))
            for complete in (False, True):
                for versions in (False, True):
                    verification = Mock()
                    verification.check.side_effect = lambda name, result: result.score
                    checks = {'stage_summaries': False, 'versions': versions, 'logs': True, 'input_hashes': True}
                    with patch('results_summary.inspect_summary', return_value=(complete, ())):
                        score = assess_overall_delivery(verification, folder, folder, checks)
                    self.assertEqual(score, (2 + versions + complete) / 4)
                    self.assertEqual(checks['stage_summaries'], complete)
                    verification.check.assert_called_once()
                    self.assertEqual(verification.check.call_args.args[0], 'delivery.overall')
                    verification.judge.assert_not_called()

    def test_untouched_delivery_is_zero_without_judge_calls(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            verification = Mock()
            verification.check.side_effect = lambda name, result: result.score
            checks = {'stage_summaries': False, 'versions': False, 'logs': False, 'input_hashes': False}
            self.assertEqual(assess_overall_delivery(verification, folder, folder, checks), 0)
            verification.judge.assert_not_called()


if __name__ == '__main__':
    unittest.main()
