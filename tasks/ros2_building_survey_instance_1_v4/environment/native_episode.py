from __future__ import annotations

import fcntl
import ctypes
import hashlib
import json
import os
from pathlib import Path
import pwd
import resource
import shutil
import signal
import stat
import subprocess
import time
import xml.etree.ElementTree as ET

RUNTIME = Path('/opt/survey/runtime')
WORKSPACE = Path('/workspace')
OUTPUTS = Path('/outputs')
SOCKET = Path('/transport/ros.sock')
NS = 1_000_000_000


class CandidateError(ValueError):
    pass


def regular_tree(source):
    try:
        mode = source.lstat().st_mode
    except FileNotFoundError as error:
        raise CandidateError('Required deliverable directory is missing') from error
    if not stat.S_ISDIR(mode):
        raise CandidateError('Deliverable root must be a regular directory')
    for directory, folders, files in os.walk(source, followlinks=False):
        for name in folders + files:
            path = Path(directory) / name
            mode = path.lstat().st_mode
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise CandidateError('Submission contains a link or special file: ' + str(path.relative_to(source)))


def own_tree(root, account):
    identity = pwd.getpwnam(account)
    for directory, folders, files in os.walk(root):
        os.chown(directory, identity.pw_uid, identity.pw_gid, follow_symlinks=False)
        for name in files:
            os.chown(Path(directory) / name, identity.pw_uid, identity.pw_gid, follow_symlinks=False)


def environment(domain, home, partition):
    return {
        'PATH': '/usr/bin:/bin:' + os.environ['PATH'],
        'HOME': str(home), 'LANG': 'C.UTF-8', 'PYTHONUNBUFFERED': '1',
        'ROS_DOMAIN_ID': str(domain), 'ROS_AUTOMATIC_DISCOVERY_RANGE': 'SUBNET',
        'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp',
        'FASTRTPS_DEFAULT_PROFILES_FILE': '/opt/survey/dds.xml',
        'LD_PRELOAD': '/opt/survey/shm_files.so',
        'SURVEY_DDS_SHM_DIR': str(home / 'dds-shm'),
        'GZ_PARTITION': partition, 'GZ_IP': '127.0.0.1', 'LIBGL_ALWAYS_SOFTWARE': '1',
        'QT_QPA_PLATFORM': 'offscreen', 'OMP_NUM_THREADS': '1',
        'OPENBLAS_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1',
        'TMPDIR': str(home / 'tmp'), 'TMP': str(home / 'tmp'), 'TEMP': str(home / 'tmp'),
    }


def start(command, *, cwd, env, cpus, memory_gib, logfile, account=None):
    identity = pwd.getpwnam(account) if account else None

    def limits():
        os.sched_setaffinity(0, cpus)
        resource.setrlimit(resource.RLIMIT_AS, (memory_gib << 30, memory_gib << 30))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_NOFILE, (8192, 8192))
        if identity:
            os.setgroups([])
            os.setgid(identity.pw_gid)
            os.setuid(identity.pw_uid)

    return subprocess.Popen(command, cwd=cwd, env=env, stdout=logfile,
                            stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=limits)


def stop(process):
    if process is None or process.poll() is not None:
        return
    for sig, seconds in ((signal.SIGINT, 30), (signal.SIGTERM, 10), (signal.SIGKILL, 5)):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=seconds)
            return
        except subprocess.TimeoutExpired:
            continue
    raise RuntimeError('Owned episode process did not terminate')


def descendants(parent, proc_root=Path('/proc')):
    found = set()
    pending = [parent]
    while pending:
        current = pending.pop()
        try:
            children = (proc_root / str(current) / 'task' / str(current) / 'children').read_text()
        except FileNotFoundError:
            continue
        for value in children.split():
            child = int(value)
            if child not in found:
                found.add(child)
                pending.append(child)
    return found


def stop_owned_descendants(account=None):
    owner = pwd.getpwnam(account).pw_uid if account else None
    for sig in (signal.SIGTERM, signal.SIGKILL):
        selected = []
        for process_id in descendants(os.getpid()):
            try:
                if owner is None or Path('/proc', str(process_id)).stat().st_uid == owner:
                    os.kill(process_id, sig)
                    selected.append(process_id)
            except ProcessLookupError:
                pass
            except FileNotFoundError:
                pass
        if selected:
            time.sleep(1)
        for process_id in selected:
            try:
                os.waitpid(process_id, os.WNOHANG)
            except ChildProcessError:
                pass


def shell_command(setup, command):
    return ['/bin/bash', '-c', 'set -e; source /opt/ros/jazzy/setup.bash; '
            + (f'source {setup}; ' if setup else '') + 'exec "$@"', 'survey', *command]


def pause_world_command(world):
    element = ET.parse(world).getroot().find('world')
    if element is None or not element.get('name'):
        raise RuntimeError('Native world does not declare its control service name')
    return shell_command(None, ['gz', 'service', '-s', '/world/' + element.get('name') + '/control',
                               '--reqtype', 'gz.msgs.WorldControl', '--reptype', 'gz.msgs.Boolean',
                               '--timeout', '10000', '--req', 'pause: true'])


def pause_for_teardown(world, clock, *, env, cpus, logfile):
    with logfile.open('w') as output:
        control = start(pause_world_command(world), cwd=RUNTIME, env=env,
                        cpus=cpus, memory_gib=12, logfile=output)
        try:
            result = control.wait(timeout=30)
        finally:
            stop(control)
    if result != 0 or 'data: true' not in logfile.read_text():
        raise RuntimeError('Native physics pause was not acknowledged; see pause.log')
    started = stable_since = time.monotonic()
    previous = clock.read()['time_ns']
    while time.monotonic() - stable_since < 2.0:
        if time.monotonic() - started > 10.0:
            raise RuntimeError('Native physics clock continued after pause acknowledgement')
        time.sleep(0.1)
        current = clock.read()['time_ns']
        if current != previous:
            previous = current
            stable_since = time.monotonic()
    return previous


class Journal:
    def __init__(self, path):
        self.path = path
        self.offset = 0
        self.events = {}

    def update(self):
        if not self.path.exists():
            return
        with self.path.open('rb') as stream:
            stream.seek(self.offset)
            for line in stream:
                if not line.endswith(b'\n'):
                    break
                self.offset += len(line)
                row = json.loads(line)
                if row['event'] in ('client_connected', 'mission_budget_lock'):
                    self.events.setdefault(row['event'], row)


class Clock:
    def __init__(self, path, processes):
        self.path = path
        self.processes = processes
        self.previous = -1
        self.advanced = time.monotonic()

    def read(self):
        if any(process.poll() is not None for process in self.processes):
            raise RuntimeError('Trusted simulator or clock monitor exited unexpectedly')
        if not self.path.exists():
            if time.monotonic() - self.advanced > 240:
                raise RuntimeError('Simulator startup produced no clock evidence')
            return {'time_ns': 0, 'camera_messages': 0, 'odom_messages': 0}
        state = json.loads(self.path.read_text())
        now = state['time_ns']
        if now < self.previous:
            raise RuntimeError('Simulation clock moved backwards')
        if now > self.previous:
            self.advanced = time.monotonic()
            self.previous = now
        elif time.monotonic() - self.advanced > 240:
            raise RuntimeError('Simulation clock stalled for 240 wall seconds')
        return state

    def wait_until(self, target, watchdog=600):
        started = time.monotonic()
        while self.read()['time_ns'] < target:
            if time.monotonic() - started > watchdog:
                raise RuntimeError('Simulator did not complete its post-exit recording interval')
            time.sleep(0.25)
        return self.read()['time_ns']


def asset_bindings(source_root, world, scenario, scene):
    def record(path):
        return {'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}

    return {
        'world': record(world), 'scenario': record(scenario), 'scene': record(scene),
        'files': {path.relative_to(source_root).as_posix(): record(path)
                  for path in source_root.rglob('*') if path.is_file()},
    }


def shared_memory_usage(directory):
    count = allocated = 0
    for path in directory.glob('fastrtps_*'):
        try:
            status = path.stat(follow_symlinks=False)
        except FileNotFoundError:
            continue
        if stat.S_ISREG(status.st_mode):
            count += 1
            allocated += status.st_blocks * 512
    return {'files': count, 'allocated_bytes': allocated}


def execute(source, destination, *, case_id, world, scenario, scene, resources,
            source_root, wall_timeout=10800, physics_seed=4200):
    destination.mkdir(parents=True, exist_ok=False)
    lockfile = open('/opt/survey/episode.lock', 'w')
    try:
        fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        lockfile.close()
        raise RuntimeError('Another owned survey trial is running') from error
    try:
        if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), 'Could not own orphaned episode descendants')
        return _execute(source, destination, case_id=case_id, world=world,
                        scenario=scenario, scene=scene, resources=resources,
                        source_root=source_root, wall_timeout=wall_timeout, physics_seed=physics_seed)
    finally:
        try:
            stop_owned_descendants()
        finally:
            lockfile.close()


def _execute(source, destination, *, case_id, world, scenario, scene, resources,
             source_root, wall_timeout, physics_seed):
    import yaml

    regular_tree(source)
    available = sorted(os.sched_getaffinity(0))
    if len(available) < 16:
        raise RuntimeError('Native mission needs 16 available CPU affinity slots')
    runtime_cpus, controller_cpus = available[:10], available[10:16]
    if WORKSPACE.exists():
        shutil.rmtree(WORKSPACE)
    shutil.copytree(source, WORKSPACE, ignore=shutil.ignore_patterns('build', 'install', 'log', '.git'))
    own_tree(WORKSPACE, 'robot')
    if OUTPUTS.exists():
        shutil.rmtree(OUTPUTS)
    OUTPUTS.mkdir()
    own_tree(OUTPUTS, 'robot')
    SOCKET.unlink(missing_ok=True)
    private = destination / 'private'
    private.mkdir(mode=0o700)
    runtime_home = destination / 'runtime-home'
    runtime_home.mkdir(mode=0o700)
    (runtime_home / 'tmp').mkdir()
    (runtime_home / 'dds-shm').mkdir(mode=0o700)
    agent_home = Path('/home/robot')
    (agent_home / 'tmp').mkdir(exist_ok=True)
    (agent_home / '.ros').mkdir(exist_ok=True)
    agent_shm = agent_home / 'dds-shm'
    if agent_shm.exists():
        shutil.rmtree(agent_shm)
    agent_shm.mkdir(mode=0o700)
    own_tree(agent_home, 'robot')
    partition = 'survey_' + str(os.getpid())
    runtime_env = environment(80, runtime_home, partition)
    runtime_env['LD_PRELOAD'] += ':/opt/survey/private/egl_software.so'
    agent_env = environment(81, agent_home, partition + '_controller')
    agent_env['ROS_LOG_DIR'] = str(agent_home / 'ros-log')
    runtime_env['GZ_SIM_RESOURCE_PATH'] = str(resources)
    with (destination / 'build.log').open('w') as build_log:
        build = start(shell_command(None, ['colcon', 'build', '--merge-install', '--executor', 'sequential']),
                      cwd=WORKSPACE, env=agent_env, cpus=controller_cpus, memory_gib=16,
                      logfile=build_log, account='robot')
        try:
            build_code = build.wait(timeout=1200)
        except subprocess.TimeoutExpired as error:
            stop(build)
            raise RuntimeError('Build watchdog expired; source assessment is incomplete') from error
        if build_code:
            raise CandidateError('Source workspace failed to build; see build.log')
    scenario_data = yaml.safe_load(scenario.read_text())
    budget_ns = round(float(scenario_data['mission']['budget_s']) * NS)
    bindings = asset_bindings(source_root, world, scenario, scene)
    simulator = monitor = agent = None
    reason = None
    started = time.monotonic()
    episode = {'case_id': case_id, 'controller_started': False,
               'dds_backing_peak': {},
               'runtime_case_assets': bindings, 'harness_status': 'failed',
               'native_resources': {'runtime_cpus': runtime_cpus, 'agent_cpus': controller_cpus,
                                    'runtime_address_space_gib': 12, 'agent_address_space_gib': 16},
               'mission_budget_s': budget_ns / NS, 'grace_s': 60, 'post_exit_window_s': 15}
    try:
        with (destination / 'simulator.log').open('w') as simulator_log, \
                (destination / 'monitor.log').open('w') as monitor_log, \
                (destination / 'agent.log').open('w') as agent_log:
            command = ['ros2', 'launch', 'ale_bringup', 'benchmark.launch.py',
                       'world:=' + str(world), 'scenario_path:=' + str(scenario),
                       'scene_path:=' + str(scene), 'resource_path:=' + str(resources),
                       'socket_path:=' + str(SOCKET), 'episode_dir:=' + str(private),
                       'seed:=' + str(physics_seed), 'gui:=false']
            simulator = start(shell_command(RUNTIME / 'install/setup.bash', command),
                              cwd=RUNTIME, env=runtime_env, cpus=runtime_cpus,
                              memory_gib=12, logfile=simulator_log)
            clock_path = destination / 'clock.json'
            monitor = start(shell_command(RUNTIME / 'install/setup.bash',
                            ['/usr/bin/python3', '/opt/survey/private/clock_monitor.py', str(clock_path)]),
                            cwd=RUNTIME, env=runtime_env, cpus=runtime_cpus,
                            memory_gib=12, logfile=monitor_log)
            clock = Clock(clock_path, (simulator, monitor))
            while True:
                state = clock.read()
                if SOCKET.exists() and state['time_ns'] > NS and state['camera_messages'] and state['odom_messages']:
                    break
                if time.monotonic() - started > 300:
                    raise RuntimeError('Simulator failed to provide camera, odometry and transport at startup')
                time.sleep(0.5)
            os.chmod(SOCKET, 0o666)
            agent = start(shell_command(WORKSPACE / 'install/setup.bash',
                          ['/usr/bin/python3', str(WORKSPACE / 'scripts/run_agent.py')]),
                          cwd=WORKSPACE, env=agent_env, cpus=controller_cpus,
                          memory_gib=16, logfile=agent_log, account='robot')
            episode['controller_started'] = True
            episode['controller_start_sim_ns'] = clock.read()['time_ns']
            journal = Journal(private / 'events.jsonl')
            while agent.poll() is None:
                now = clock.read()['time_ns']
                for graph, directory in (('runtime', runtime_home / 'dds-shm'), ('controller', agent_shm)):
                    usage = shared_memory_usage(directory)
                    previous = episode['dds_backing_peak'].get(graph, {'allocated_bytes': -1})
                    if usage['allocated_bytes'] > previous['allocated_bytes']:
                        episode['dds_backing_peak'][graph] = usage
                journal.update()
                connection = journal.events.get('client_connected')
                lock = journal.events.get('mission_budget_lock')
                if connection is None and now >= episode['controller_start_sim_ns'] + 120 * NS:
                    reason = 'mission_budget'
                    break
                if lock is not None and now >= lock['time_ns'] + 60 * NS:
                    reason = 'mission_budget'
                    break
                if time.monotonic() - started > wall_timeout:
                    raise RuntimeError('Mission infrastructure watchdog expired before simulated-time completion')
                time.sleep(0.25)
            reason = reason or 'controller_exit'
            stop(agent)
            stop_owned_descendants('robot')
            episode['controller_exit_code'] = agent.returncode
            episode['stop_reason'] = reason
            journal.update()
            episode['mission_budget_lock'] = journal.events.get('mission_budget_lock')
            retention_start = clock.read()['time_ns']
            retention_end = clock.wait_until(retention_start + 16 * NS)
            episode['post_exit_window_sim_ns'] = [retention_start, retention_end]
            episode['physics_paused_sim_ns'] = pause_for_teardown(
                world, clock, env=runtime_env, cpus=runtime_cpus,
                logfile=destination / 'pause.log')
            episode['harness_status'] = 'measurement_complete'
    except BaseException as error:
        episode['harness_error'] = str(error)
        raise
    finally:
        stop(agent)
        stop(monitor)
        stop(simulator)
        stop_owned_descendants()
        episode['wall_seconds'] = time.monotonic() - started
        (destination / 'episode.json').write_text(json.dumps(episode, indent=2))
        if episode['harness_status'] == 'measurement_complete':
            regular_tree(OUTPUTS)
            shutil.copytree(OUTPUTS, destination / 'agent')
    return episode
