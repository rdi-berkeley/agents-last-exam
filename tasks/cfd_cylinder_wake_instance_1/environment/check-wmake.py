import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def execute(arguments, directory, environment, expected_success=True):
    result = subprocess.run(arguments, cwd=directory, env=environment, capture_output=True,
                            text=True, timeout=180)
    if (result.returncode == 0) != expected_success:
        raise RuntimeError(result.stdout + result.stderr)
    return result


def links(root):
    return [str(path) for path in root.rglob('*') if path.is_symlink()]


def protected_bytes(root):
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob('*') if path.is_file()
            and 'lnInclude' not in path.parts
            and not any(part.startswith('linux') for part in path.parts)}


def main():
    starter = Path('/home/user/input')
    source = starter / 'src/foam/cwbControl'
    original = protected_bytes(source)
    payload = subprocess.check_output(
        ['bash', '-c', 'source /opt/openfoam12/etc/bashrc >/dev/null; env -0'])
    environment = dict(item.decode().split('=', 1) for item in payload.split(b'\0') if b'=' in item)
    for tool in ('wmake', 'wmakeLnInclude'):
        assert shutil.which(tool, path=environment['PATH']) == '/opt/cwb/bin/' + tool
    assert not links(starter)
    execute(['wmakeLnInclude', '-update', str(source)], source, environment)
    assert not links(starter)
    for include in (source / 'lnInclude').iterdir():
        assert include.read_bytes() == (source / include.name).read_bytes()
    with tempfile.TemporaryDirectory(prefix='cwb-build-check-', dir='/home/user/work') as temporary:
        work = Path(temporary)
        project = work / 'project'
        shutil.copytree(source, project, ignore=shutil.ignore_patterns('lnInclude', 'linux*'))
        (work / 'lib').mkdir()
        environment['CWB_LIBDIR'] = str(work / 'lib')
        execute(['wmake', '-s', 'libso', str(project)], work, environment)
        assert (work / 'lib/libcwbControl.so').is_file()
        assert not links(project)
        header = project / 'cwbControlInterface.H'
        header.write_bytes(header.read_bytes() + b'\n')
        execute(['wmake', '-s', 'libso'], project, environment)
        assert (project / 'lnInclude' / header.name).read_bytes() == header.read_bytes()
        assert not links(project)
        (project / 'bad.C').write_text('this is not valid C++\n')
        (project / 'Make/files').write_text('bad.C\nLIB = $(CWB_LIBDIR)/libbad\n')
        execute(['wmake', '-s', 'libso'], project, environment, expected_success=False)
        assert not links(project)
    assert protected_bytes(source) == original
    assert not links(starter)
    print(json.dumps({'wrapper_path_priority': True, 'direct_include_copies': True,
                      'explicit_build_directory': True, 'repeated_build_refresh': True,
                      'failed_build_cleanup': True, 'protected_sources_unchanged': True,
                      'starter_symlinks': links(starter)}))


if __name__ == '__main__':
    main()
