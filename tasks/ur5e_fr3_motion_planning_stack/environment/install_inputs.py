import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import zipfile
import sys
from public_descriptions import neutralize_descriptions

home = Path('/home/user')
prefix = 'engineering/ur5e_fr3_motion_planning_stack/base/'
with zipfile.ZipFile('/opt/task-build/inputs.zip') as archive:
    for entry in archive.infolist():
        relative = entry.filename.removeprefix(prefix)
        if relative == entry.filename or '..' in Path(relative).parts:
            raise ValueError(entry.filename)
        destination = home / relative
        if entry.is_dir():
            destination.mkdir(parents=True, exist_ok=True)
        else:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(entry) as source, destination.open('wb') as target:
                shutil.copyfileobj(source, target)
            destination.chmod((entry.external_attr >> 16) & 0o777 or 0o644)
neutralize_descriptions(home / 'input')
shutil.copyfile('/opt/task-build/TASK.md', home / 'input/TASK.md')
shutil.copyfile('/opt/task-build/materialize_output.py', home / 'software/materialize_output.py')
helper = home / 'software/make_python_env.sh'
helper.write_text(helper.read_text().replace('python3 -m venv', '/usr/bin/python3.10 -m venv'))
with tarfile.open(home / 'software/seed/legacy_ros2_ws.tar.gz') as archive:
    archive.extractall(home)
legacy = Path('/media/user/data/agenthle/engineering/ur5e_fr3_motion_planning_stack/base')
legacy.parent.mkdir(parents=True, exist_ok=True)
legacy.symlink_to(home, target_is_directory=True)
for repository in sorted((home / 'input/sources').glob('*.git')):
    (repository / 'refs').mkdir(exist_ok=True)
    subprocess.run(['git', 'config', '--system', '--add', 'safe.directory', str(repository)], check=True)
    subprocess.run(['git', 'config', '--system', '--add', 'safe.directory', str(legacy / 'input/sources' / repository.name)], check=True)
with (home / '.bashrc').open('a') as handle:
    handle.write('\nexport PATH=/usr/bin:/bin:$PATH\nsource /opt/ros/humble/setup.bash\nsource /home/user/ros2_ws/install/setup.bash\n')
(home / 'output').mkdir(exist_ok=True)
subprocess.run(['chown', '-R', 'user:user', str(home / 'output'), str(home / 'ros2_ws')], check=True)
for directory in (home / 'input', home / 'software'):
    subprocess.run(['chmod', '-R', 'a+rX,go-w', str(directory)], check=True)
subprocess.run(['chmod', 'a+rx', str(home)], check=True)
sys.path.insert(0, '/opt/task-build')
from materialize_output import materialize
materialize(home / 'ros2_ws')
for name, content in (('.profile', ''), ('.bash_profile', 'if [ -f "$HOME/.profile" ]; then . "$HOME/.profile"; fi\n')):
    if not (home / name).exists():
        (home / name).write_text(content)
        subprocess.run(['chown', 'user:user', str(home / name)], check=True)
sys.path.insert(0, '/opt/task-protected')
from protected_state import record_baseline
record_baseline(home, Path('/opt/task-protected'))
