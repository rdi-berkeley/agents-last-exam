import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cpjudge

with patch.dict("sys.modules", orbit_verify=SimpleNamespace(write=None)):
    import verify


def file_stats(*sizes):
    data = str(len(sizes)).encode() + b"\n"
    for length, queries in sizes:
        data += f"{length} {queries}\n".encode() + b"0" * length + b"\n" + b"1 1\n" * queries
    reason, stats = cpjudge.validate(data)
    if reason:
        raise AssertionError(reason)
    return stats


class SuiteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.maximum = file_stats((200000, 200000))
        cls.small = file_stats((100, 100), (100, 100))

    def grade(self, files, invalid=None):
        stats = dict(enumerate(files, 1))
        self.assertEqual(set(stats), set(verify.SEEDS))
        with patch.object(verify, "judge_all", return_value={"points": 8.5}) as judge:
            report = verify.grade_suite(Path(), {}, Path(), stats, invalid or {})
        self.assertEqual(judge.call_count, report["suite_eligible"])
        return report

    def test_all_large_vs_mixed(self):
        files = [self.maximum] * 50
        report = self.grade(files)
        self.assertEqual((report["files_valid"], report["points"], report["small_only_files"]), (50, 0, 0))
        self.assertIn("every case", report["reason"])
        files[-1] = self.small
        report = self.grade(files)
        self.assertEqual((report["points"], report["small_only_files"], report["maximum_files"]), (8.5, 1, 49))

    def test_small_means_every_case_in_both_dimensions(self):
        files = [self.maximum] * 48
        files += [file_stats((1, 1), (100, 101)), file_stats((101, 100), (1, 1))]
        self.assertEqual(self.grade(files)["points"], 0)

    def test_sums_or_separate_maxima_do_not_qualify(self):
        files = [self.small] * 47
        files += [file_stats((100000, 100000), (100000, 100000)),
                  file_stats((200000, 199999)), file_stats((199999, 200000))]
        report = self.grade(files)
        self.assertEqual((report["points"], report["maximum_files"]), (0, 0))
        self.assertIn("single-case", report["reason"])

    def test_sample_and_formatting_variations(self):
        files = []
        for seed in verify.SEEDS:
            reason, stats = cpjudge.validate(b"0" * seed + verify.SAMPLE_INPUT + b" \r\n" * seed)
            self.assertIsNone(reason)
            files.append(stats)
        report = self.grade(files)
        self.assertEqual((report["points"], report["small_only_files"]), (0, 50))
        files[0] = self.maximum
        self.assertEqual(self.grade(files)["points"], 8.5)

    def test_invalid_file_takes_precedence(self):
        reason, stats = cpjudge.validate(b"1 1 1 1 1 2")
        self.assertIsNotNone(reason)
        report = self.grade([self.maximum] + [self.small] * 48 + [stats], {50: reason})
        self.assertEqual((report["points"], report["files_valid"]), (0, 49))
        self.assertIn("seed 50", report["reason"])

    def test_neither_size_class(self):
        report = self.grade([file_stats((101, 101))] * 50)
        self.assertEqual(report["points"], 0)
        self.assertIn("every case", report["reason"])
        self.assertIn("single-case", report["reason"])

    def test_timing_does_not_reclassify_wall_timeouts(self):
        executions = [("OK", b"yes", 1.92), ("TLE", b"", 2.01)]
        usage = [SimpleNamespace(ru_utime=value, ru_stime=0) for value in (10, 11.9, 11.9, 12.4)]
        with patch.object(cpjudge, "execute", side_effect=executions), \
                patch.object(cpjudge.resource, "getrusage", side_effect=usage):
            verdicts, rows = cpjudge.judge(Path(), [Path()] * 3, [b"yes"] * 3,
                                          lambda seen: "TLE" in seen)
        report = {"timing": {}, "max_seconds_ac": {}}
        verify._record_timing(report, "test", rows, 42)
        self.assertEqual(verdicts, {"AC", "TLE"})
        self.assertEqual(verify._not_ac(rows), {"2": "TLE 2.01s"})
        self.assertEqual(report["max_seconds_ac"]["test"], 1.92)
        self.assertEqual(report["timing"]["test_42"], {
            "timeout_cpu_seconds": {"2": 0.5},
            "slowest_ac": {"seed": 1, "wall_seconds": 1.92, "cpu_seconds": 1.9},
        })


if __name__ == "__main__":
    unittest.main()
