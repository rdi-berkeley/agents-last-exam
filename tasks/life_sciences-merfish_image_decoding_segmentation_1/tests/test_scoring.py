"""Offline regression tests. Run with python -m unittest discover -s tests."""

import io
import json
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import tifffile

import score_merfish as grading


class InventoryScoring(unittest.TestCase):
    def setUp(self):
        dimensions = patch.multiple(grading, SEGMENTATION_SHAPE=(256, 256),
                                    REFERENCE_MIN_PX=16, REFERENCE_MAX_PX=239)
        dimensions.start()
        self.addCleanup(dimensions.stop)
        self.genes = ['first', 'second', 'third']
        coords = np.arange(24, 232, 8)
        horizontal, vertical = np.meshgrid(coords, coords)
        index = np.arange(horizontal.size)
        self.truth = pd.DataFrame({
            'x': horizontal.ravel(), 'y': vertical.ravel(),
            'gene': np.array(self.genes)[np.minimum(index % 7, 2)],
            'is_exact': index % 2 == 0, 'total_magnitude': index + 1,
            'area': 1 + index % 5,
        })
        strips = []
        for axis, other in [('x', 'y'), ('y', 'x')]:
            for edge in [5, 250]:
                strips.append(self.truth.iloc[:5].assign(**{axis: edge, other: coords[:5]}))
        blanks = self.truth.iloc[:10].assign(gene='Blank-1', x=0, y=0)
        self.calls = pd.concat([self.truth, *strips, blanks], ignore_index=True)
        self.mask = np.zeros(grading.SEGMENTATION_SHAPE, dtype=np.uint16)
        self.mask[20:236, 20:230] = 2 + 2 * (np.arange(210) // 21)

    def grade(self, table, *, extra=None, mask=None, legacy=False, wrong_matrix=False):
        mask = self.mask if mask is None else mask
        labels = sorted(set(mask.ravel()) - {0})
        matrix = pd.DataFrame(0, index=labels, columns=self.genes)
        for call in table.itertuples():
            col, row = round(call.x), round(call.y)
            if 0 <= col < 256 and 0 <= row < 256 and call.gene in self.genes:
                label = mask[row, col]
                if label:
                    matrix.at[label, call.gene] += 1
        assigned = int(matrix.to_numpy().sum())
        real_count = int(table.gene.isin(self.genes).sum())
        metrics = {
            'total_decoded_transcripts': len(table), 'n_cells': len(labels),
            'blank_rate': 1 - real_count / len(table),
            'assigned_fraction': assigned / (len(table) if legacy else real_count),
            'exact_match_fraction': float(table.is_exact.mean()),
            'mean_transcripts_per_cell': assigned / len(labels),
        }
        if wrong_matrix:
            matrix.iloc[0, 0] += 1
            matrix.iloc[0, -1] -= 1
        if extra is not None:
            table = pd.concat([table, extra])
        image = io.BytesIO()
        tifffile.imwrite(image, mask)
        result = grading.score(
            decoded_csv_bytes=table.to_csv(index=False).encode(), segmentation_tiff_bytes=image.getvalue(),
            cell_by_gene_csv_bytes=matrix.to_csv(index_label='cell_id').encode(),
            quality_metrics_json_bytes=json.dumps(metrics).encode(), reference=self.truth,
            real_genes=self.genes, blank_genes=['Blank-1'], reference_mask=self.mask,
        )
        json.dumps(result.report(), allow_nan=False)
        self.assertFalse(result.hard_failed, result.hard_fail_reason)
        return result

    def test_coverage(self):
        self.assertEqual(self.grade(self.calls).score, 1)
        no_edges = self.calls[(self.calls.gene == 'Blank-1') | grading._reference_support_mask(self.calls)]
        self.assertAlmostEqual(self.grade(no_edges).score, 0.948)
        half = self.grade(self.calls[self.calls.x < 128])
        self.assertEqual(half.spatial_concordance, 1)
        self.assertEqual(half.structural['interior_recovery'], 0.5)
        self.assertLess(half.score, 0.65)
        sample = self.truth.sample(frac=1, random_state=5)
        floor = int(np.ceil(len(sample) / 10))
        below, above = (self.grade(sample.iloc[:size]) for size in (floor - 1, floor))
        self.assertEqual(below.structural['decoding_factor'], 0)
        self.assertLess(above.score - below.score, 0.01)
        duplicates = self.grade(pd.concat([sample.iloc[:floor]] * 2))
        self.assertEqual(duplicates.structural['matched_recall'], above.structural['matched_recall'])
        self.assertEqual(duplicates.structural['call_floor_ramp'], above.structural['call_floor_ramp'])

    def test_repeated_records_cannot_inflate_yield(self):
        grid_row = np.arange(len(self.truth)) // 26 % 13
        inventory = pd.concat([self.truth[grid_row < 8], self.calls.iloc[len(self.truth):]])
        repeated = self.truth[grid_row < 2].assign(area=99)  # extra fields do not identify spots
        baseline = self.grade(inventory)
        padded = self.grade(pd.concat([inventory, repeated]))
        self.assertEqual(baseline.score, 0.85)
        self.assertLessEqual(padded.score, baseline.score)
        self.assertEqual(padded.structural['duplicate_transcript_rows'], 104)
        self.assertEqual(padded.structural['decoded_real_in_reference_support'], 416)
        self.assertEqual(padded.structural['assigned_real_count'], 416)
        self.assertEqual(padded.structural['mean_transcripts_per_cell'], 41.6)
        self.assertEqual(padded.components['total_count'].score, 0)
        self.assertEqual(padded.components['mean_per_cell'].score, 0)
        self.assertEqual(padded.metrics_measured['mean_transcripts_per_cell'], 52)
        self.assertEqual(padded.metrics_measured['total_decoded_transcripts'], len(inventory) + len(repeated))
        self.assertEqual(padded.components['matrix_consistency'].score, 0.07)
        self.assertEqual(padded.components['summary_consistency'].score, 0.03)
        stale = self.grade(inventory, extra=repeated)
        self.assertEqual(stale.components['matrix_consistency'].score, 0)
        self.assertEqual(stale.components['summary_consistency'].score, 0)

    def test_normalized_identity_preserves_distinct_calls(self):
        first = self.truth.iloc[:1]
        # These share a rounded pixel, but each changes a required field.
        distinct = pd.concat([first.assign(x=24.125), first.assign(y=24.25),
                              first.assign(gene='second'), first.assign(is_exact=False),
                              first.assign(total_magnitude=1.1)])
        table = pd.concat([self.calls, distinct])
        result = self.grade(table)
        self.assertEqual(result.structural['duplicate_transcript_rows'], 0)
        self.assertEqual(result.structural['decoded_real_in_reference_support'], len(self.truth) + 5)
        repeated = first.assign(x='24.0', y='2.4e1', is_exact='1', total_magnitude='1.0')
        normalized = self.grade(table, extra=repeated)
        self.assertEqual(normalized.structural['duplicate_transcript_rows'], 1)
        self.assertEqual(normalized.structural['assigned_real_count'], len(self.truth) + 5)
        self.assertEqual(self.grade(self.calls.assign(x=self.calls.x + 0.25)).score, 1)

    def test_repeated_controls_cannot_change_scientific_blank_rate(self):
        controls = self.calls[self.calls.gene == 'Blank-1']
        result = self.grade(pd.concat([self.calls] + [controls] * 10))
        self.assertGreater(result.metrics_measured['blank_rate'], grading.BLANK_RATE_PARTIAL)
        self.assertEqual(result.components['blank_rate'].score, grading.WEIGHT_BLANK)
        self.assertEqual(result.components['summary_consistency'].score, grading.WEIGHT_SUMMARY)

    def test_duplicate_cannot_match_another_nearby_reference(self):
        # Same gene, different centroids, both within the matching radius of the first call.
        self.truth.loc[7, 'x'] = self.truth.loc[0, 'x'] + 1
        missing = self.truth.drop(index=7)
        repeated = self.grade(pd.concat([missing, missing.iloc[:1]]))
        self.assertEqual(repeated.structural['is_exact_matched_calls'], len(missing))
        self.assertEqual(self.grade(self.truth).structural['is_exact_matched_calls'], len(self.truth))

    def test_annotations(self):
        mean = self.calls.total_magnitude / self.calls.area
        self.assertEqual(self.grade(self.calls.assign(total_magnitude=mean * 1e-6)).score, 1)
        for signal in [1, 1000 - self.calls.total_magnitude, -mean, np.nan]:
            with self.subTest(signal_type=type(signal)):
                result = self.grade(self.calls.assign(total_magnitude=signal))
                self.assertEqual(result.score, 0.97)
                self.assertEqual(result.components['total_magnitude'].score, 0)
        flags = self.grade(self.calls.assign(is_exact=False))
        self.assertEqual(flags.score, 0.98)
        self.assertEqual(flags.components['matrix_consistency'].score, 0.07)
        self.assertEqual(self.grade(self.calls[self.calls.gene != 'Blank-1']).score, 0.9)

    def test_rows_and_bookkeeping(self):
        edge = self.calls.iloc[:1].assign(x=255.5)
        result = self.grade(pd.concat([self.calls, edge]))
        self.assertEqual(result.score, 1)
        self.assertEqual(result.structural['rounded_outside_frame_rows'], 1)
        invalid = pd.concat([edge.assign(x=-0.1), edge.assign(y=256),
                             edge.assign(gene='Blank-unknown'), edge.assign(gene='')])
        result = self.grade(self.calls, extra=invalid)
        self.assertEqual(result.structural['invalid_transcript_rows'], 4)
        self.assertEqual(result.metrics_measured['total_decoded_transcripts'], len(self.calls))
        self.assertEqual(result.score, 0.97)
        self.assertEqual(self.grade(self.calls, legacy=True).score, 0.97)
        self.assertEqual(self.grade(self.calls, wrong_matrix=True).score, 0.93)

    def test_boundary(self):
        expanded = self.mask.copy()
        expanded[:20] = expanded[20]
        expanded[236:] = expanded[235]
        result = self.grade(self.calls, mask=expanded)
        self.assertEqual(result.nucleus_f1, 1)
        self.assertGreater(result.components['assigned_fraction'].score, 0)
        self.assertLess(result.components['assigned_fraction'].score, 0.1)
        self.assertEqual(result.components['matrix_consistency'].score, 0.07)
