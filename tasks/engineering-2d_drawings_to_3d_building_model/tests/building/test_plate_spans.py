"""Synthetic geometry only. Run with unittest discovery in tests/building."""

import unittest

import numpy as np

from architecture import main_plate_spans


class PlateSpans(unittest.TestCase):
    def test_adjacent_modules_and_oversized_hall(self):
        hall = np.ones((449, 305), dtype=bool)
        wings = np.pad(hall, ((0, 0), (50, 55)))
        wings[170:230, :] = True
        self.assertEqual(main_plate_spans(hall), [39, 57])
        self.assertEqual(main_plate_spans(wings), main_plate_spans(hall))
        self.assertGreater(main_plate_spans(np.ones_like(wings))[0], 45)
        self.assertLess(main_plate_spans(hall[:, :220])[0], 33)
        self.assertEqual(main_plate_spans(np.zeros_like(hall)), [0, 0])
