import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace


spec = importlib.util.spec_from_file_location('wrapper', Path(__file__).parents[1] / 'wmake-wrapper.py')
wrapper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wrapper)


class WrapperTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.project = self.base / 'project'
        (self.project / 'Make').mkdir(parents=True)
        (self.project / 'Make/files').write_text('LIB = test\n')
        (self.project / 'source.H').write_text('original\n')

    def test_local_and_explicit_build_roots(self):
        for arguments, current in (([], self.project), (['libso'], self.project),
                                   (['libso', str(self.project)], self.base),
                                   (['project'], self.base),
                                   (['-j', '2', '-s', 'libso', 'project'], self.base),
                                   (['-j2', '--', 'libso', 'project'], self.base)):
            with self.subTest(arguments=arguments):
                self.assertEqual(wrapper.build_root('wmake', arguments, current), self.project)

    def test_recursive_scope(self):
        for arguments in (['-all'], ['all'], ['-q'], ['-queue'], ['-update']):
            with self.subTest(arguments=arguments):
                self.assertEqual(wrapper.build_root('wmake', arguments, self.base), self.base)

    def test_parent_search_and_alternative_make_directory(self):
        nested = self.project / 'nested'
        nested.mkdir()
        self.assertEqual(wrapper.build_root('wmake', [], nested), self.project)
        (self.project / 'Make').rename(self.project / 'Custom')
        self.assertEqual(wrapper.build_root('wmake', ['libso', 'project', 'Custom'], self.base),
                         self.project)

    def test_include_scope(self):
        for arguments in (['project'], ['-u', 'project/lnInclude'],
                          ['-silent', 'project/lnInclude/lnInclude']):
            with self.subTest(arguments=arguments):
                self.assertEqual(wrapper.build_root('wmakeLnInclude', arguments, self.base), self.project)

    def test_invalid_and_help_do_not_mutate(self):
        for tool in ('wmake', 'wmakeLnInclude'):
            for arguments in (['-help'], ['-unknown'], ['missing-directory', 'extra']):
                with self.subTest(tool=tool, arguments=arguments):
                    self.assertIsNone(wrapper.build_root(tool, arguments, self.base))

    def test_materialize_absolute_and_relative_file_links(self):
        include = self.project / 'lnInclude'
        include.mkdir()
        (include / 'relative.H').symlink_to('../source.H')
        (include / 'absolute.H').symlink_to(self.project / 'source.H')
        wrapper.materialize_links(self.project)
        for path in include.iterdir():
            self.assertFalse(path.is_symlink())
            self.assertEqual(path.read_bytes(), (self.project / 'source.H').read_bytes())

    def test_unresolved_or_directory_links_fail_explicitly(self):
        link = self.project / 'bad'
        for target in ('missing', 'Make'):
            with self.subTest(target=target):
                link.symlink_to(target)
                with self.assertRaises(OSError):
                    wrapper.materialize_links(self.project)
                link.unlink()

    def test_refresh_removes_stale_regular_includes(self):
        include = self.project / 'lnInclude'
        include.mkdir()
        (include / 'deleted.H').write_text('stale')
        (include / 'source.H').write_text('outdated')

        def generate(command):
            self.assertEqual(command[1:], ['-silent', str(self.project)])
            self.assertFalse(include.exists())
            include.mkdir()
            (include / 'source.H').symlink_to('../source.H')
            return SimpleNamespace(returncode=0)

        with patch.object(wrapper.subprocess, 'run', side_effect=generate):
            self.assertEqual(wrapper.refresh_includes(self.project), 0)
        wrapper.materialize_links(self.project)
        self.assertFalse((include / 'deleted.H').exists())
        self.assertEqual((include / 'source.H').read_text(), 'original\n')

    def test_failure_status_preserved_and_links_still_materialized(self):
        def fail(command):
            (self.project / 'generated.H').symlink_to('source.H')
            return SimpleNamespace(returncode=7)

        with patch.object(wrapper, 'TOOLS', self.base / 'native/wmake'), \
                patch.object(wrapper.Path, 'cwd', return_value=self.project), \
                patch.object(wrapper.subprocess, 'run', side_effect=fail):
            self.assertEqual(wrapper.run('wmake', ['libso']), 7)
        self.assertFalse((self.project / 'generated.H').is_symlink())

    def test_materialization_failure_cannot_claim_success(self):
        (self.project / 'broken.H').symlink_to('missing')
        with patch.object(wrapper, 'TOOLS', self.base / 'native/wmake'), \
                patch.object(wrapper.Path, 'cwd', return_value=self.project), \
                patch.object(wrapper.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
            self.assertEqual(wrapper.run('wmake', ['libso']), 1)

    def test_installed_engine_tree_is_not_rewritten(self):
        with patch.object(wrapper, 'TOOLS', self.project / 'wmake'), \
                patch.object(wrapper.Path, 'cwd', return_value=self.project), \
                patch.object(wrapper, 'refresh_includes') as refresh, \
                patch.object(wrapper, 'materialize_links') as materialize, \
                patch.object(wrapper.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
            self.assertEqual(wrapper.run('wmake', ['libso']), 0)
            refresh.assert_not_called()
            materialize.assert_not_called()


if __name__ == '__main__':
    unittest.main()
