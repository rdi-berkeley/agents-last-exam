"""Held-out re-execution: build the submitted fleet packages, run the hidden missions against them, score.

Trust split for every mission (one private ROS domain per mission, FastDDS over loopback UDP only):
  * sandbox user  -> `ros2 launch mbot fleet.launch.py map:=<map.yaml> use_sim_time:=true` from the sandbox build.
                     `<map.yaml>` is an ordinary, WORLD-READABLE copy of the site map made fresh for this launch
                     (site_pub/ below) - the same map.yaml/map.pgm pair as sites/warehouse/, so nav2_map_server and
                     AMCL work exactly as they would for any ROS 2 stack. This is not the same thing as the sealed
                     reference/site/ copy: that one is used only to build the hidden bags and ground truth, lives in
                     the root-only work dir, and the sandbox user cannot read it. The sandbox user also cannot read
                     the mission file, the ground truth or any evaluator output.
  * root          -> fleetbench.trial (the public simulator + fleet manager + recorder, verbatim, `python3 -S`):
                     simulates the four robots, publishes each phase of the hidden mission when it starts, records
                     the ground truth. Its output directory is root-only.
  * root          -> amcl_monitor.py record: the AMCL compliance recorder (nav2_amcl processes of the sandbox user,
                     map -> tb3_i/odom and the odometry on /tf, /tb3_i/amcl_pose), judged after the mission.
The score uses only what the trusted trial recorded. Missions run one after another (each needs about 3-4 cores).
"""
import fcntl
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from amcl_monitor import judge_run
from common import PACKAGES, EDITABLE, read_json, write_json
from fleetbench.scoring import score
from sandbox import kill_group, kill_user

DDS_PROFILE = '''<?xml version="1.0" encoding="UTF-8"?>
<profiles xmlns="http://www.eprosima.com/XMLSchemas/fastRTPS_Profiles">
<transport_descriptors><transport_descriptor><transport_id>loopback_udp</transport_id><type>UDPv4</type><interfaceWhiteList><address>127.0.0.1</address></interfaceWhiteList></transport_descriptor></transport_descriptors>
<participant profile_name="participant" is_default_profile="true"><rtps><userTransports><transport_id>loopback_udp</transport_id></userTransports><useBuiltinTransports>false</useBuiltinTransports></rtps></participant>
</profiles>
'''
GRADER_DIR = Path(__file__).resolve().parent
READY_TIMEOUT_S = 90.0


def build(sandbox, source, work, timeout=1200):
    """colcon build of ONLY the two submitted packages on top of /opt/ros/humble, as the sandbox user, offline."""
    ws = Path(sandbox.user_dir('ws', 0o755))
    src = ws / 'src'
    if src.exists():
        shutil.rmtree(src)
    for pkg, rel in zip(PACKAGES, EDITABLE):
        # symlinks are copied as links (never followed by root) and then rejected
        shutil.copytree(source / rel, src / pkg, symlinks=True,
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', '.pytest_cache'))
    links = [str(p.relative_to(src)) for p in src.rglob('*') if p.is_symlink() or not (p.is_dir() or p.is_file())]
    if links:
        return False, ws, 'symlinks or special files in the submitted packages: ' + ', '.join(links[:10])
    sandbox.chown_tree(ws)
    log = Path(work) / 'build.log'
    rc = sandbox.run(['bash', '-c', 'source /opt/ros/humble/setup.bash && cd "$1" && colcon build --base-paths src '
                      '--parallel-workers 4 --event-handlers console_direct+', 'build', str(ws)],
                     timeout, tag='build', isolate_net=True, log=str(log))
    tail = log.read_text(errors='replace')[-1500:] if log.exists() else ''
    ok = rc == 0 and all((ws / 'install' / pkg / 'share' / pkg / 'package.xml').is_file() for pkg in PACKAGES)
    launch_installed = any(path.is_file() for path in (ws / 'install/mbot/share/mbot').rglob('fleet.launch.py'))
    ok = ok and launch_installed
    if not launch_installed:
        tail += '; installed fleet.launch.py entry point is missing'
    return ok, ws, f'colcon rc={rc}; ' + tail


class DomainLease:
    def __init__(self, lock_dir):
        self.lock_dir = Path(lock_dir)
        self.lock_dir.mkdir(mode=0o700, exist_ok=True)
        self.handle, self.domain = None, None

    def __enter__(self):
        for domain in range(150, 230):
            handle = open(self.lock_dir / str(domain), 'a')
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.handle, self.domain = handle, domain
                return domain
            except BlockingIOError:
                handle.close()
        raise RuntimeError('no free ROS_DOMAIN_ID for the held-out missions')

    def __exit__(self, *exc):
        self.handle.close()


def wall_budget(mission):
    total = READY_TIMEOUT_S + 60.0 + sum(float(p['time_limit_s']) + 5.0 for p in mission['phases'])
    return total * 1.6 + 120.0


def run_mission(sandbox, ws, mission_path, site, out, locks, profile, authority_executable):
    """Run one hidden mission; returns a dict with status and failure reason (artifacts land in `out`)."""
    out.mkdir(parents=True, exist_ok=False)
    os.chmod(out, 0o700)
    mission = read_json(mission_path)
    tag = f'fleet_{mission["id"]}'
    stack_dir = Path(sandbox.user_dir(f'stack_{mission["id"]}'))
    site_pub = Path(sandbox.user_dir('site', 0o755))
    for name in ('map.yaml', 'map.pgm'):
        shutil.copy2(site / name, site_pub / name)
        os.chmod(site_pub / name, 0o644)
    budget = wall_budget(mission)
    with DomainLease(locks) as domain:
        dds = {'ROS_DOMAIN_ID': str(domain), 'ROS_LOCALHOST_ONLY': '0', 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp',
               'FASTRTPS_DEFAULT_PROFILES_FILE': profile, 'FASTDDS_DEFAULT_PROFILES_FILE': profile}
        env = dict(os.environ, **dds, ROS_LOG_DIR=str(out / 'ros_logs'), ROS_HOME=str(out / 'ros_home'),
                   PYTHONPATH=os.pathsep.join([str(GRADER_DIR), os.environ.get('PYTHONPATH', '')]))
        trial_log = open(out / 'trial.log', 'wb')
        # -S: no site hooks (.pth/sitecustomize) in the trusted trial; ROS and numpy come from PYTHONPATH
        trial = subprocess.Popen([sys.executable, '-S', '-m', 'fleetbench.trial', '--mission', str(mission_path),
                                  '--site', str(site), '--output', str(out / 'trial'),
                                  '--ready-timeout', str(READY_TIMEOUT_S), '--wall-timeout', str(budget)],
                                 cwd=str(GRADER_DIR), env=env, stdin=subprocess.DEVNULL, stdout=trial_log,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        monitor_log = open(out / 'amcl_monitor.log', 'wb')
        # Create the receiver before launch. Only the root recorder inherits it.
        probe = Path(sandbox.xchg) / 'libamcl_probe.so'
        address = str(Path(sandbox.xchg) / f'{tag}.sock')
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
            receiver.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
            receiver.bind(address)
            os.chmod(address, 0o622)
            monitor = subprocess.Popen([sys.executable, '-S', str(GRADER_DIR / 'amcl_monitor.py'), 'record',
                                        str(out / 'amcl_monitor.json'), str(sandbox.uid), str(authority_executable),
                                        str(receiver.fileno()), str(probe)],
                                       cwd=str(GRADER_DIR), env=env, stdin=subprocess.DEVNULL, stdout=monitor_log,
                                       stderr=subprocess.STDOUT, start_new_session=True, pass_fds=(receiver.fileno(),))
        time.sleep(1.0)
        stack_log = open(stack_dir / 'stack.log', 'wb')
        stack = sandbox.popen(['bash', '-c', 'source /opt/ros/humble/setup.bash && source "$1/install/setup.bash" && '
                               'export LD_PRELOAD="$3${LD_PRELOAD:+:$LD_PRELOAD}" FLEET_PROBE_SOCKET="$4" && '
                               'exec ros2 launch mbot fleet.launch.py map:="$2/map.yaml" use_sim_time:=true',
                               'fleet', str(ws), str(site_pub), str(probe), address],
                              tag=tag, env=dict(dds, ROS_LOG_DIR=str(stack_dir / 'ros_logs')),
                              stdout=stack_log, stderr=subprocess.STDOUT, cwd=str(stack_dir))
        started, note = time.monotonic(), None
        monitor_error = None
        try:
            while trial.poll() is None:
                if stack.poll() is not None and note is None:
                    note = f'fleet stack exited with code {stack.returncode} after {time.monotonic() - started:.0f} s'
                if time.monotonic() - started > budget + 60:
                    note = (note or '') + f'; wall budget {budget:.0f} s exceeded'
                    break
                time.sleep(1.0)
        finally:
            try:                                  # the recorder writes its JSON on SIGTERM
                monitor.send_signal(signal.SIGTERM)
                monitor.wait(timeout=30)
            except (OSError, subprocess.TimeoutExpired) as error:
                monitor_error = f'AMCL monitor shutdown failed: {type(error).__name__}: {error}'
            kill_group(monitor)
            kill_group(trial)
            kill_group(stack)
            kill_user(sandbox.uid)
            trial_log.close()
            stack_log.close()
            monitor_log.close()
    elapsed = time.monotonic() - started
    with open(stack_dir / 'stack.log', 'rb') as f:   # size-capped copy of the submitted process log
        f.seek(max(0, os.path.getsize(stack_dir / 'stack.log') - 2_000_000))
        (out / 'stack.log').write_bytes(f.read())
    shutil.rmtree(stack_dir, ignore_errors=True)
    reason = monitor_error
    if monitor.returncode != 0:
        reason = reason or f'AMCL monitor failed (rc={monitor.returncode}); see amcl_monitor.log'
    if trial.returncode not in (0, 2):
        reason = reason or f'trusted trial failed (rc={trial.returncode}); see trial.log'
    if not all((out / 'trial' / n).is_file() for n in ('truth.csv', 'timeline.json', 'events.json', 'trial.json')):
        reason = f'trial produced no outputs (rc={trial.returncode})'
    else:
        tj = read_json(out / 'trial' / 'trial.json')
        if not tj.get('completed'):
            # e.g. the fleet stack starved the simulator of CPU until the wall budget ran out: the unfinished
            # phases are scored as failed (the submission's fault, not the evaluator's)
            note = (note or '') + f"; trial stopped early: {tj.get('aborted')}"
    return {'status': 'failed' if reason else 'completed', 'reason': reason, 'note': note,
            'wall_s': round(elapsed, 1), 'domain': domain, 'evaluator_error': bool(reason)}


def run_all(sandbox, ws, missions, reference, work):
    """missions: [mission id] -> {mission id: record with the scorer's checks}"""
    from amcl_monitor import build_authority
    authority_executable = build_authority(work)
    probe = Path(sandbox.xchg) / 'libamcl_probe.so'
    shutil.copyfile(authority_executable.with_name(probe.name), probe)
    probe.chmod(0o555)
    locks = Path(work) / 'domain_locks'
    with DomainLease(locks) as domain, (Path(work) / 'amcl_probe.log').open('w') as log:
        env = dict(os.environ, ROS_DOMAIN_ID=str(domain), ROS_LOCALHOST_ONLY='1',
                   RMW_IMPLEMENTATION='rmw_fastrtps_cpp', ROS_HOME=str(Path(work) / 'probe_home'))
        subprocess.run([sys.executable, '-S', str(GRADER_DIR / 'amcl_monitor.py'), 'calibrate',
                        str(authority_executable.with_name(probe.name)), str(work)],
                       env=env, check=True, timeout=35, stdout=log, stderr=subprocess.STDOUT)
    profile = os.path.join(sandbox.user_dir('dds', 0o755), 'loopback_udp.xml')
    Path(profile).write_text(DDS_PROFILE)
    os.chmod(profile, 0o644)
    results = {}
    for mid in missions:
        out = Path(work) / 'runs' / mid
        mpath = reference / 'missions' / f'{mid}.json'
        try:
            run = run_mission(sandbox, ws, mpath, reference / 'site', out, locks, profile, authority_executable)
        except Exception as error:
            run = {'status': 'failed', 'reason': f'evaluator: {type(error).__name__}: {error}',
                   'evaluator_error': True}
        rec = dict(run)
        if run['status'] == 'completed':
            try:
                res = score(read_json(mpath), out / 'trial', trusted=True)
                if res.get('status') != 'valid':
                    raise RuntimeError(f'trusted scoring returned invalid result: {res.get("reason")}')
                rec.update(checks=res['checks'], weighted_fraction=res['weighted_fraction'],
                           all_passed=res['all_passed'], collisions=res['collisions'])
                ok, problems, stats = judge_run(out / 'amcl_monitor.json', out / 'trial')
                rec.update(amcl_ok=ok, amcl_problems=problems, amcl_stats=stats)
                tj = read_json(out / 'trial' / 'trial.json')
                rec.update(rtf=tj.get('rtf'), sim_s=tj.get('sim_s'))
            except Exception as error:
                rec.update(status='failed', evaluator_error=True,
                           reason=f'evaluator: trusted recording failed: {type(error).__name__}: {error}')
        write_json(Path(work) / 'runs' / f'{mid}.json', rec)
        results[mid] = rec
    return results
