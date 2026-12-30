from pathlib import Path
import stat
import tempfile
import unittest

from starter import stage_probe


class ProbeStagingTests(unittest.TestCase):
    def test_only_required_trusted_files_are_staged_read_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary) / 'private-check'
            folder.mkdir(mode=0o700)
            probe = stage_probe(folder)
            source = Path(__file__).resolve().parents[1]
            expected = {'starter_probe.py', 'trusted_src/cwbench/__init__.py',
                        'trusted_src/cwbench/control/__init__.py',
                        'trusted_src/cwbench/control/worker.py'}
            observed = set()
            for path in probe.parent.rglob('*'):
                if path.is_file():
                    relative = str(path.relative_to(probe.parent))
                    observed.add(relative)
                    self.assertEqual(path.read_bytes(), (source / relative).read_bytes())
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
                else:
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o755)
            self.assertEqual(observed, expected)
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o755)
            self.assertEqual(stat.S_IMODE(probe.parent.stat().st_mode), 0o755)
            self.assertFalse((probe.parent / 'assets').exists())


if __name__ == '__main__':
    unittest.main()
