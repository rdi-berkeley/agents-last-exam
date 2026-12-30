import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np

from delivery_metadata import mesh_report_ok
from cwb_eval import s1
from cwb_eval.common import Report
from cwb_eval.stage1_replay import CHANNELS, compare_replay, compare_table, record_end
from cwbench.config import derived, load_config
from cwbench.errors import CandidateDataError


class MetadataTests(unittest.TestCase):
    def test_mesh_metadata_normalization(self):
        mesh = {'Mesh Check': {'Mesh OK': True, 'Number of Cells': 100}}
        self.assertTrue(mesh_report_ok(mesh, 100))
        self.assertFalse(mesh_report_ok(mesh, 101))
        mesh['Mesh Check']['Mesh OK'] = False
        self.assertFalse(mesh_report_ok(mesh, 100))


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='replay-unit-')
        self.root = Path(self.temporary.name)
        self.cfg = load_config()
        self.dt = derived(self.cfg)['dt']
        self.actual = self.root / 'actual'
        self.native = self.root / 'native'
        self.tables = {}
        for function, field in CHANNELS:
            columns = 13 if function == 'forces' else 4 if field == 'U' else 2
            values = np.ones((301, columns))
            values[:, 0] = np.arange(301) * self.dt
            self.tables[(function, field)] = values
            self.write(self.actual, function, field, values)
            self.write(self.native, function, field, values)

    def tearDown(self):
        self.temporary.cleanup()

    def write(self, root, function, field, values, segment='0', fmt='%.17g'):
        path = root / 'postProcessing' / function / segment / field
        path.parent.mkdir(parents=True, exist_ok=True)
        header = 'Probe 0 (0.5 0 0)' if function in {'probes', 'surfacePressure'} else 'Time value'
        np.savetxt(path, values, fmt=fmt, header=header)

    def test_equivalent_numeric_serialization(self):
        for function, field in CHANNELS:
            self.write(self.actual, function, field, self.tables[(function, field)], fmt='%+.12e')
            path = self.actual / 'postProcessing' / function / '0' / field
            path.write_text('\n  ' + path.read_text().replace('(0.5 0 0)', '(5.000000000001e-1 0 0)'))
        self.assertTrue(compare_replay(self.actual, self.native, self.cfg)[0])

    def test_wrong_probe_locations(self):
        path = self.actual / 'postProcessing/probes/0/U'
        path.write_text(path.read_text().replace('(0.5 0 0)', '(0.6 0 0)'))
        self.assertFalse(compare_replay(self.actual, self.native, self.cfg)[0])

    def test_correct_prefix_forged_tail_all_channels(self):
        for function, field in CHANNELS:
            for column in range(1, self.tables[(function, field)].shape[1]):
                with self.subTest(channel=(function, field), column=column):
                    values = self.tables[(function, field)].copy()
                    values[200:, column] += 10
                    self.write(self.actual, function, field, values)
                    self.assertFalse(compare_replay(self.actual, self.native, self.cfg)[0])
                    self.write(self.actual, function, field, self.tables[(function, field)])

    def test_prefix_cannot_authenticate_tail(self):
        for function, field in CHANNELS:
            self.write(self.native, function, field, self.tables[(function, field)][:119])
        self.assertFalse(compare_replay(self.actual, self.native, self.cfg)[0])

    def test_missing_truncated_or_shifted_channel(self):
        for function, field in CHANNELS:
            with self.subTest(channel=(function, field)):
                values = self.tables[(function, field)]
                self.write(self.actual, function, field, values[:-1])
                self.assertFalse(compare_replay(self.actual, self.native, self.cfg)[0])
                shifted = values.copy()
                shifted[:, 0] += self.dt
                self.write(self.actual, function, field, shifted)
                self.assertFalse(compare_replay(self.actual, self.native, self.cfg)[0])
                self.write(self.actual, function, field, values)

    def test_merged_restart_tail_is_checked(self):
        values = self.tables[('flowOut', 'surfaceFieldValue.dat')].copy()
        self.write(self.actual, 'flowOut', 'surfaceFieldValue.dat', values[200:], segment='0.2')
        self.assertTrue(compare_replay(self.actual, self.native, self.cfg)[0])
        values[200:, 1] = 100
        self.write(self.actual, 'flowOut', 'surfaceFieldValue.dat', values[200:], segment='0.2')
        self.assertFalse(compare_replay(self.actual, self.native, self.cfg)[0])

    def test_nonfinite_or_wrong_cadence(self):
        values = self.tables[('forces', 'forces.dat')].copy()
        values[200:, 0] += self.dt
        self.write(self.actual, 'forces', 'forces.dat', values)
        with self.assertRaises(CandidateDataError):
            record_end(self.actual, self.cfg)
        values = self.tables[('forces', 'forces.dat')].copy()
        values[200:, 1] = np.nan
        self.write(self.actual, 'forces', 'forces.dat', values)
        self.assertFalse(compare_replay(self.actual, self.native, self.cfg)[0])

    def test_no_cap_on_replay_horizon(self):
        values = np.ones((15001, 13))
        values[:, 0] = np.arange(len(values)) * self.dt
        self.write(self.actual, 'forces', 'forces.dat', values)
        self.assertGreater(record_end(self.actual, self.cfg) / derived(self.cfg)['t_ref'], 200)

    def test_existing_tolerances(self):
        values = self.tables[('forces', 'forces.dat')]
        rounded = values.copy()
        rounded[:, 1:] += 0.99e-6
        self.assertTrue(compare_table(rounded, values, 1, self.dt)[0])
        rounded[:, 1:] += 0.02e-6
        self.assertFalse(compare_table(rounded, values, 1, self.dt)[0])

    def test_replay_edits_preserve_dictionary_precision(self):
        completed = SimpleNamespace(returncode=0, stdout='', stderr='')
        with patch.object(s1.foam, 'foam_env', return_value={}), \
                patch.object(s1.subprocess, 'run', return_value=completed) as edits, \
                patch.object(s1.foam, 'run', return_value=(0, 0)):
            self.assertEqual(s1.replay_record(self.actual, self.native, self.cfg, 15), self.native)
        for call in edits.call_args_list:
            command = call.args[0]
            self.assertEqual(command[command.index('-writePrecision') + 1], '17')
        self.assertEqual(edits.call_args_list[-1].args[0][-1], '15')

    def test_no_scientific_credit_without_authenticated_records(self):
        names = ['re100_L1', 're100_L2', 're100_L3', 're100_L1_dthalf',
                 're020_L1', 're020_L2', 're020_L3', 're020_L1_span0.1', 're020_L1_span4']
        for name in names:
            (self.root / 'submission/stage1/cases' / name).mkdir(parents=True)
        audit = {'input_ok': True, 'errors': [], 'mesh_ok': True, 'mesh': {},
                 'replay_ok': False, 'replay': {'error': 'forged tail'}, 'valid': False}
        report = Report()
        private = json.loads((Path(__file__).resolve().parents[1] / 'assets/private/protocol.json').read_text())
        with patch.object(s1, 'audit_case', return_value=audit):
            results = s1.score(self.root / 'submission', self.root / 'work', private, report)
        self.assertEqual(results, {})
        for item in report.items:
            if item['item'] not in {'S1.a.inputs', 'S1.a.mesh'}:
                self.assertEqual(item['points'], 0, item['item'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
