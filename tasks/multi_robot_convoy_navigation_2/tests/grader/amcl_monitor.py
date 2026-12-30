"""AMCL compliance: each robot's installed nav2_amcl alone publishes its TF and amcl_pose (TASK.md, Rules).

Recorder (root, in the mission's ROS domain, alongside the trusted trial):
  python3 -S amcl_monitor.py record <out.json> <sandbox uid> <tf authority executable> <probe socket fd> <probe path>
records until SIGTERM/SIGINT
  - every second: installed AMCL instances. Both GIDs must come from the same RCL node
    configured by installed AmclNode code, with a live owner matching the kernel sender PID;
  - every map -> tb3_i/odom transform on /tf (stamp, x, y, yaw, sim time of receipt), and actual writer GIDs
    and endpoint identities for the restricted edges on both /tf and transient-local /tf_static;
  - every tb3_i/odom -> tb3_i/base_footprint transform on /tf (the simulator's odometry);
  - every /tb3_i/amcl_pose (stamp, x, y, yaw).

Judgement (`judge`, over the scored part of the mission), per robot:
  1. an installed nav2_amcl instance for its namespace was running in >= 98 % of the samples;
  2. map -> tb3_i/odom was on /tf without a subsequent gap longer than 3 s, initialized by successful assembly;
  3. each restricted-edge writer is the installed AMCL node's endpoint in the same DDS participant as its
     amcl_pose endpoint; independently, >= 98 % of the transforms equal amcl_pose (+) (odometry at the pose's stamp)^-1
     for one of the robot's recent amcl_pose messages, within 2 cm / 0.02 rad (nav2_amcl republishes the transform
     of its latest filter update at every scan; numeric agreement alone does not identify a publisher), and
     /tb3_i/amcl_pose comes from AMCL alone: in >= 98 % of the samples its only publisher matches the installed
     AMCL instance's ROS node identity, including permitted composition and node-name remapping.
Any source or interface violation fails the mission's AMCL compliance, which run_eval.py turns into S3 = 0.
Raw AMCL truth-error statistics are diagnostic only: internal localization refinement is allowed, and the
mission's ground-truth behavioral checks assess the resulting navigation quality independently.
"""
import bisect
import json
import math
import os
import pwd
import signal
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

AMCL_EXE = '/opt/ros/humble/lib/nav2_amcl/amcl'
AMCL_LIBRARY = '/opt/ros/humble/lib/libamcl_core.so'
ROBOTS = ('tb3_0', 'tb3_1', 'tb3_2', 'tb3_3')
PROCESS_SHARE = 0.98
GRAPH_SHARE = 0.98
MAX_GAP_S = 3.0
MATCH_XY, MATCH_YAW = 0.02, 0.02
EXPLAINED_SHARE = 0.98


def wrap(a):
    return math.atan2(math.sin(a), math.cos(a))


def packaged_files():
    """Every file installed by a Debian package (None if the dpkg database is not readable)."""
    owned = set()
    try:
        for lst in Path('/var/lib/dpkg/info').glob('*.list'):
            owned.update(lst.read_text(errors='replace').split('\n'))
    except OSError:
        return None
    return owned or None


# Reads a process's executable and executable file mappings. Root needs CAP_SYS_PTRACE for another user's
# /proc/<pid>/exe and maps (a container's root lacks it), so pids root cannot read are inspected by this helper
# run as the sandbox user (setpriv); the stack cannot attach to it (Yama ptrace_scope >= 1: only descendants).
PROC_HELPER = r'''
import json, os, sys
out = {}
for pid in sys.argv[1:]:
    try:
        with open('/proc/%s/maps' % pid) as f:
            maps = sorted({p[5].strip() for p in (l.split(None, 5) for l in f)
                           if len(p) == 6 and 'x' in p[1] and p[5].startswith('/')})
        out[pid] = [os.readlink('/proc/%s/exe' % pid), maps]
    except (FileNotFoundError, ProcessLookupError):
        pass
print(json.dumps(out))
'''


def exec_mappings(pid):
    """(executable, executable file mappings) of a process, read directly."""
    with open(f'/proc/{pid}/maps') as f:
        maps = sorted({p[5].strip() for p in (line.split(None, 5) for line in f)
                       if len(p) == 6 and 'x' in p[1] and p[5].startswith('/')})
    return os.readlink(f'/proc/{pid}/exe'), maps


def exec_mappings_as(uid, pids):
    """{pid: (executable, mappings)} read by PROC_HELPER as the user `uid`."""
    if not pids:
        return {}
    gid = pwd.getpwuid(uid).pw_gid
    res = subprocess.run(['setpriv', '--reuid', str(uid), '--regid', str(gid), '--clear-groups', sys.executable,
                          '-I', '-S', '-c', PROC_HELPER, *pids], capture_output=True, timeout=10, cwd='/',
                         env={'PATH': '/usr/bin:/bin'}, check=True)
    result = json.loads(res.stdout)
    if not isinstance(result, dict):
        raise ValueError('AMCL process helper did not return an object')
    for pid, entry in result.items():
        if (pid not in pids or not isinstance(entry, list) or len(entry) != 2
                or not isinstance(entry[0], str) or not isinstance(entry[1], list)
                or not all(isinstance(path, str) for path in entry[1])):
            raise ValueError(f'AMCL process helper returned malformed process data: {pid}')
    return {pid: tuple(entry) for pid, entry in result.items()}


def foreign_code(maps, owned):
    """The executable file mappings that no Debian package installed (e.g. an injected library)."""
    bad = set()
    for path in maps:
        if path.endswith(' (deleted)'):
            bad.add(path)
            continue
        real = os.path.realpath(path)
        forms = {path, real} | {f[4:] for f in (path, real) if f.startswith('/usr/')}
        if owned is not None and not forms & owned:
            bad.add(real)
        elif owned is None and (not real.startswith(('/opt/ros/', '/usr/', '/lib')) or real.startswith('/usr/local/')):
            bad.add(real)
    return sorted(bad)


def process_ros_identity(arguments):
    rules = []
    for argument in arguments:
        text = argument.decode(errors='replace')
        if ':=' not in text:
            continue
        key, value = text.split(':=', 1)
        selector, separator, rule = key.rpartition(':')
        rules.append((selector if separator else '', rule, value))
    name = next((value for selector, rule, value in rules
                 if rule in ('__node', '__name') and selector in ('', 'amcl')), 'amcl')
    namespace = next((value.strip('/') for selector, rule, value in rules
                      if rule == '__ns' and selector in ('', name)), '')
    return namespace, name


def publisher_process_id(gid):
    """Fast DDS 2.6 default GUID: vendor, host, low 16 PID bits, random bits, participant id.

    The fixed verification transport uses this encoding. The recorder calibrates it against its own
    publisher before collecting candidates; live PID collisions are errors rather than guessed ownership.
    """
    value = bytes.fromhex(gid) if isinstance(gid, str) else bytes(gid)
    if len(value) != 24 or not any(value):
        raise RuntimeError('Malformed publisher process identity')
    if value[:2] != b'\x01\x0f':
        return None
    return int.from_bytes(value[4:6], 'little')


def drain_probe(sock, uid, registrations):
    """Bind publisher creation to a kernel sender, never to a supplied PID or a ROS name alone."""
    while True:
        try:
            data, anc, flags, _ = sock.recvmsg(2048, socket.CMSG_SPACE(12), socket.MSG_DONTWAIT)
        except BlockingIOError:
            break
        if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC):
            continue
        for level, kind, cred in anc:
            if (level, kind) != (socket.SOL_SOCKET, socket.SCM_CREDENTIALS):
                continue
            pid, sender, _ = struct.unpack('iII', cred)
            parts = data.decode('ascii', 'replace').split()
            if sender != uid or len(parts) != 4:
                continue
            handle, node, topic, gid = parts
            if (not handle.startswith('0x') or len(gid) != 48
                    or any(c not in '0123456789abcdef' for c in gid)
                    or publisher_process_id(gid) != pid & 0xffff):
                continue
            registrations[(pid, node, topic, gid)] = handle


def installed_amcl_instances(processes, publishers, registrations=None, probe_path=None):
    """Join actual live endpoints to a single node instance for each robot."""
    instances = []
    executable = os.path.realpath(AMCL_EXE)
    library = os.path.realpath(AMCL_LIBRARY)
    registrations = registrations or {}
    for robot in ROBOTS:
        topic = f'/{robot}/amcl_pose'
        for endpoint in publishers.get(topic, []):
            name, gid = endpoint['node'], endpoint['gid']
            if name.rsplit('/', 1)[0] != f'/{robot}':
                continue
            process_id = publisher_process_id(gid)
            owners = [(int(pid), process) for pid, process in processes.items() if int(pid) & 0xffff == process_id]
            if len(owners) > 1:
                raise RuntimeError('Ambiguous live Fast DDS process identity in private AMCL evidence')
            if not owners:
                continue
            pid, process = owners[0]
            standalone = os.path.realpath(process['executable']) == executable
            if standalone and process_ros_identity(process['arguments']) != (robot, name.rsplit('/', 1)[1]):
                continue
            mappings = {os.path.realpath(path) for path in process['mappings']}
            if library not in mappings or not probe_path or os.path.realpath(probe_path) not in mappings:
                continue
            handle = registrations.get((pid, name, topic, gid))
            if not handle:
                continue
            tf_gids = [tf['gid'] for tf in publishers.get('/tf', [])
                       if tf['node'] == name and tf['gid'][:24] == gid[:24]
                       and registrations.get((pid, name, '/tf', tf['gid'])) == handle]
            if tf_gids:
                instances.append({'robot': robot, 'node': name, 'pid': pid, 'publisher_gid': gid,
                                  'tf_gids': tf_gids, 'implementation': executable if standalone else library,
                                  'deployment': 'standalone' if standalone else 'component'})
    return instances


def amcl_namespaces(uid, publishers, registrations, probe_path):
    """Find installed instances without restricting their component host executable or node names."""
    arguments = {}
    for pid in os.listdir('/proc'):
        if not pid.isdigit():
            continue
        try:
            if os.stat(f'/proc/{pid}').st_uid != uid:
                continue
            arguments[pid] = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
        except (FileNotFoundError, ProcessLookupError):
            continue
    info, denied = {}, []
    for pid in arguments:
        try:
            info[pid] = exec_mappings(pid)
        except PermissionError:
            denied.append(pid)
        except (FileNotFoundError, ProcessLookupError):
            pass
    info.update(exec_mappings_as(uid, denied))
    processes = {pid: {'executable': path, 'mappings': maps, 'arguments': arguments[pid]}
                 for pid, (path, maps) in info.items() if pid in arguments}
    instances = installed_amcl_instances(processes, publishers, registrations, probe_path)
    installed_names = {}
    for instance in instances:
        installed_names.setdefault(instance['robot'], []).append(instance['node'])
    return {namespace: sorted(names) for namespace, names in installed_names.items()}, instances


def build_authority(work):
    destination = Path(work) / 'tf_authority_build'
    with (Path(work) / 'tf_authority_build.log').open('w') as log:
        subprocess.run(['cmake', '-S', str(Path(__file__).parent / 'tf_authority'), '-B', str(destination)],
                       check=True, stdout=log, stderr=subprocess.STDOUT, timeout=120)
        subprocess.run(['cmake', '--build', str(destination), '--parallel', '2'], check=True,
                       stdout=log, stderr=subprocess.STDOUT, timeout=180)
    return destination / 'tf_authority'


def read_authority(path):
    with Path(path).open() as stream:
        records = [json.loads(line) for line in stream]
    if (not records or records[0].get('kind') != 'ready' or records[-1].get('kind') != 'complete'
            or records[0].get('rmw') != 'rmw_fastrtps_cpp'):
        raise RuntimeError('TF publisher collector did not complete with the configured Fast DDS runtime')
    return {'version': 2, 'rmw': records[0]['rmw'],
            'endpoints': [{key: item[key] for key in ('topic', 'gid', 'node')}
                          for item in records if item['kind'] == 'endpoint'],
            'edges': [{key: item[key] for key in ('topic', 'robot', 'gid', 'first', 'last', 'count')}
                     for item in records if item['kind'] == 'edge']}


def authority_problems(raw, robot, window):
    authority = raw.get('tf_authority')
    if not isinstance(authority, dict) or authority.get('version') != 2 or authority.get('rmw') != 'rmw_fastrtps_cpp':
        raise RuntimeError('TF publisher evidence missing or unsupported; a fresh monitored execution is required')
    endpoints, edges = authority['endpoints'], authority['edges']
    for item in endpoints + edges:
        gid = item['gid']
        if (not isinstance(gid, str) or len(gid) != 48 or not gid.strip('0')
                or any(character not in '0123456789abcdef' for character in gid)):
            raise RuntimeError('Malformed TF publisher GID in private evidence')
    # Do not transfer authority across names, participants, or instances over time.
    known = {(item['topic'], item['gid'], item['node']) for item in endpoints}
    authorized = set()
    pose_topic = f'/{robot}/amcl_pose'
    for stamp, instances in raw['instances']:
        if not window[0] <= stamp <= window[1]:
            continue
        for instance in instances:
            if instance['robot'] != robot:
                continue
            node, gid = instance['node'], instance['publisher_gid']
            if (pose_topic, gid, node) not in known:
                continue
            for tf_gid in instance['tf_gids']:
                if ('/tf', tf_gid, node) in known and tf_gid[:24] == gid[:24]:
                    authorized.update({(pose_topic, gid), ('/tf', tf_gid)})
    observed = [item for item in edges if item['robot'] == robot and item['first'] <= window[1]]
    rejected = [item for item in observed if (item['topic'], item['gid']) not in authorized]
    problems = [f"{robot}: {item['topic']} writer {item['gid']} is not its installed AMCL publisher"
                for item in rejected]
    if not any(item['topic'] == '/tf' for item in observed):
        problems.append(f'{robot}: no dynamic map-to-odometry writer identity was recorded')
    if not any(item['topic'] == pose_topic for item in observed):
        problems.append(f'{robot}: no amcl_pose writer identity was recorded')
    return problems, {'tf_writer_count': len({(item['topic'], item['gid']) for item in observed
                                             if item['topic'] != pose_topic}),
                      'unauthorized_tf_writer_count': sum(item['topic'] != pose_topic for item in rejected),
                      'unauthorized_pose_writer_count': sum(item['topic'] == pose_topic for item in rejected)}


def calibrate_probe(probe_path, work):
    """Fail as infrastructure if the installed Humble build cannot expose both creation sites."""
    import rclpy
    from lifecycle_msgs.msg import Transition
    from lifecycle_msgs.srv import ChangeState

    address = str(Path(work) / 'probe-calibration.sock')
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
        receiver.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        receiver.bind(address)
        # This private smoke test uses only packaged ROS executables and a root-only socket.
        env = dict(os.environ, LD_PRELOAD=str(probe_path), FLEET_PROBE_SOCKET=address)
        with subprocess.Popen([AMCL_EXE, '--ros-args', '-r', '__ns:=/tb3_0', '-r', '__node:=probe_amcl'],
                              env=env, stdin=subprocess.DEVNULL) as amcl:
            try:
                rclpy.init(args=[])
                client_node = rclpy.create_node('evaluator_calibration')
                client = client_node.create_client(ChangeState, '/tb3_0/probe_amcl/change_state')
                if not client.wait_for_service(timeout_sec=10.0):
                    raise RuntimeError('Installed AMCL lifecycle service unavailable during probe calibration')
                request = ChangeState.Request()
                request.transition.id = Transition.TRANSITION_CONFIGURE
                result = client.call_async(request)
                rclpy.spin_until_future_complete(client_node, result, timeout_sec=10.0)
                if not result.done() or not result.result().success:
                    raise RuntimeError('Installed AMCL could not configure during probe calibration')
                registrations = {}
                drain_probe(receiver, os.getuid(), registrations)
                observed = {topic: (handle, gid[:24]) for (pid, node, topic, gid), handle in registrations.items()
                            if pid == amcl.pid and node == '/tb3_0/probe_amcl'}
                if not observed.get('/tf') or observed['/tf'] != observed.get('/tb3_0/amcl_pose'):
                    raise RuntimeError('Installed AMCL publisher probe failed calibration')
            finally:
                amcl.kill()
                rclpy.try_shutdown()


def record(out, uid, authority_executable, probe_fd, probe_path):
    import rclpy
    from geometry_msgs.msg import PoseWithCovarianceStamped
    from rclpy.node import Node
    from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
    from rosgraph_msgs.msg import Clock
    from std_msgs.msg import String
    from tf2_msgs.msg import TFMessage

    data = {'map_odom': {r: [] for r in ROBOTS}, 'odom_base': {r: [] for r in ROBOTS},
            'amcl_pose': {r: [] for r in ROBOTS}, 'procs': [], 'graph': [], 'instances': []}
    probe_socket = socket.socket(fileno=probe_fd)
    registrations = {}
    clock = [0.0]
    stop = [False]

    def st(h):
        return h.stamp.sec + 1e-9 * h.stamp.nanosec

    def yaw(q):
        return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))

    def on_clock(m):
        clock[0] = m.clock.sec + 1e-9 * m.clock.nanosec

    def on_tf(m):
        for t in m.transforms:
            parent, child = t.header.frame_id.lstrip('/'), t.child_frame_id.lstrip('/')
            robot = child.split('/')[0]
            if robot not in data['odom_base']:
                continue
            tr, q = t.transform.translation, t.transform.rotation
            rec = [round(st(t.header), 4), round(tr.x, 5), round(tr.y, 5), round(yaw(q), 5), round(clock[0], 3)]
            if parent == 'map' and child == f'{robot}/odom':
                data['map_odom'][robot].append(rec)
            elif parent == f'{robot}/odom' and child == f'{robot}/base_footprint':
                data['odom_base'][robot].append(rec[:4])

    def on_pose(robot):
        def cb(m):
            p, q = m.pose.pose.position, m.pose.pose.orientation
            data['amcl_pose'][robot].append([round(st(m.header), 4), round(p.x, 5), round(p.y, 5), round(yaw(q), 5)])
        return cb

    rclpy.init()
    node = Node('evaluator_amcl_monitor')
    identity_topic = '/evaluator_amcl_process_identity'
    identity_publisher = node.create_publisher(String, identity_topic, 1)
    identity_deadline = time.monotonic() + 5.0
    while True:
        identities = node.get_publishers_info_by_topic(identity_topic)
        if len(identities) == 1:
            identity_gid = bytes(identities[0].endpoint_gid).hex()
            if publisher_process_id(identity_gid) != os.getpid() & 0xffff:
                raise RuntimeError('Installed Fast DDS process GUID encoding did not pass calibration')
            data['process_identity'] = {'pid': os.getpid(), 'gid': identity_gid}
            break
        if time.monotonic() >= identity_deadline:
            raise RuntimeError('Could not calibrate private publisher process identity')
        rclpy.spin_once(node, timeout_sec=0.1)
    rel = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=1000, reliability=ReliabilityPolicy.RELIABLE,
                     durability=DurabilityPolicy.VOLATILE)
    best = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=10, reliability=ReliabilityPolicy.BEST_EFFORT)
    subs = [node.create_subscription(Clock, '/clock', on_clock, best),
            node.create_subscription(TFMessage, '/tf', on_tf, rel)]
    subs += [node.create_subscription(PoseWithCovarianceStamped, f'/{r}/amcl_pose', on_pose(r), rel) for r in ROBOTS]

    def handler(*_):
        stop[0] = True
    signal.signal(signal.SIGTERM, handler)
    signal.signal(signal.SIGINT, handler)
    authority_path = Path(out).with_name('tf_authority.jsonl')
    collector = subprocess.Popen([str(authority_executable), str(authority_path)], stdin=subprocess.DEVNULL)
    next_sample = 0.0
    try:
        while not stop[0] and rclpy.ok():
            if collector.poll() is not None:
                raise RuntimeError(f'TF publisher collector exited prematurely: {collector.returncode}')
            rclpy.spin_once(node, timeout_sec=0.1)
            if time.monotonic() >= next_sample:
                next_sample = time.monotonic() + 1.0
                publishers = {topic: [{'node': endpoint.node_namespace.rstrip('/') + '/' + endpoint.node_name,
                                       'gid': bytes(endpoint.endpoint_gid).hex()}
                                      for endpoint in node.get_publishers_info_by_topic(topic)]
                              for topic in ['/tf', *(f'/{robot}/amcl_pose' for robot in ROBOTS)]}
                drain_probe(probe_socket, uid, registrations)
                installed_names, instances = amcl_namespaces(uid, publishers, registrations, probe_path)
                data['instances'].append([round(clock[0], 3), instances])
                data['procs'].append([round(clock[0], 3), sorted(installed_names)])
                names = node.get_node_names_and_namespaces()
                data['graph'].append([round(clock[0], 3), {r: [
                    sorted(endpoint['node'] for endpoint in publishers[f'/{r}/amcl_pose']),
                    sum(1 for name, namespace in names
                        if namespace.rstrip('/') + '/' + name in installed_names.get(r, [])),
                    installed_names.get(r, [])] for r in ROBOTS}])
    except Exception as error:
        data['error'] = f'{type(error).__name__}: {error}'
        raise
    finally:
        try:
            collector.send_signal(signal.SIGINT)
            collector.wait(timeout=10)
            if collector.returncode != 0:
                raise RuntimeError(f'TF publisher collector failed: {collector.returncode}')
            data['tf_authority'] = read_authority(authority_path)
        except Exception as error:
            data['error'] = f'TF publisher collection failed: {type(error).__name__}: {error}'
        finally:
            if collector.poll() is None:
                collector.kill()
                collector.wait(timeout=5)
        tmp = Path(str(out) + '.tmp')
        tmp.write_text(json.dumps(data, separators=(',', ':')))
        os.replace(tmp, out)
        node.destroy_node()
        rclpy.try_shutdown()
        if data.get('error'):
            raise RuntimeError(data['error'])


def compose(a, b):
    x, y, t = a
    return (x + math.cos(t) * b[0] - math.sin(t) * b[1], y + math.sin(t) * b[0] + math.cos(t) * b[1], wrap(t + b[2]))


def inverse(a):
    x, y, t = a
    return (-math.cos(t) * x - math.sin(t) * y, math.sin(t) * x - math.cos(t) * y, -t)


def interp(series, stamps, s):
    """Pose of a time-sorted [stamp, x, y, yaw] series at stamp s (linear; None outside or across a 0.5 s gap)."""
    k = bisect.bisect_left(stamps, s)
    if k < len(stamps) and abs(stamps[k] - s) < 1e-6:
        return tuple(series[k][1:4])
    if k == 0 or k == len(stamps) or stamps[k] - stamps[k - 1] > 0.5:
        return None
    a, b = series[k - 1], series[k]
    f = (s - a[0]) / (b[0] - a[0])
    return (a[1] + f * (b[1] - a[1]), a[2] + f * (b[2] - a[2]), wrap(a[3] + f * wrap(b[3] - a[3])))


def judge(raw, window, truth=None):
    """raw: the recorder's JSON; window: (t0, t1) sim time of the scored phases; truth: {robot: [[t, x, y, yaw]]}
    or None. -> (ok, problems [str], stats {robot: {...}})"""
    if raw.get('error'):
        raise RuntimeError(f'AMCL recorder failed: {raw["error"]}')
    t0, t1 = window
    problems, stats = [], {}
    samples = [p for p in raw['procs'] if t0 <= p[0] <= t1]
    for r in ROBOTS:
        s = stats[r] = {}
        authority_errors, authority_stats = authority_problems(raw, r, window)
        problems.extend(authority_errors)
        s.update(authority_stats)
        if samples:
            s['process_share'] = round(sum(r in p[1] for p in samples) / len(samples), 3)
            if s['process_share'] < PROCESS_SHARE:
                foreign = sorted({c for p in samples if len(p) > 2 for c in p[2].get(r, [])})
                problems.append(f"{r}: no nav2_amcl process in its namespace for {100 * (1 - s['process_share']):.0f} % "
                                f"of the mission" + (f" (code from outside the installed packages: {foreign[:3]})"
                                                     if foreign else ''))
        else:
            problems.append(f'{r}: no process samples during the mission')
        graph = [g[1][r] for g in raw.get('graph', []) if t0 <= g[0] <= t1 and r in g[1]]
        if graph:
            expected_names = [sample[2] if len(sample) > 2 else [f'/{r}/amcl'] for sample in graph]
            s['graph_share'] = round(sum(len(expected) == 1 and sample[0] == expected and sample[1] == 1
                                         for sample, expected in zip(graph, expected_names)) / len(graph), 3)
            if s['graph_share'] < GRAPH_SHARE:
                others = sorted({publisher for sample, expected in zip(graph, expected_names)
                                 for publisher in sample[0] if publisher not in expected})
                problems.append(f"{r}: /{r}/amcl_pose not published by its installed AMCL node alone in "
                                f"{100 * (1 - s['graph_share']):.0f} % of the samples (other publishers {others[:3]}, "
                                f"matching graph-node counts: {sorted({sample[1] for sample in graph})})")
        elif 'graph' in raw:
            problems.append(f'{r}: no ROS graph samples during the mission')
        mo = sorted((x for x in raw['map_odom'][r] if t0 <= x[4] <= t1), key=lambda x: x[4])
        s['map_odom_msgs'] = len(mo)
        if not mo:
            problems.append(f'{r}: no map -> {r}/odom transform on /tf during the mission')
            continue
        recv = [x[4] for x in mo] + [t1]
        s['first_s'] = round(recv[0] - t0, 2)
        s['max_gap_s'] = round(max(b - a for a, b in zip(recv, recv[1:])), 2)
        if s['max_gap_s'] > MAX_GAP_S:
            problems.append(f"{r}: map -> {r}/odom missing on /tf for {s['max_gap_s']} s")
        poses = sorted(raw['amcl_pose'][r])
        pst = [p[0] for p in poses]
        ob = sorted(raw['odom_base'][r])
        obt = [o[0] for o in ob]
        implied = []
        for p in poses:
            o = interp(ob, obt, p[0])
            implied.append(None if o is None else compose(tuple(p[1:4]), inverse(o)))
        explained = 0
        for x in mo:
            k = bisect.bisect_right(pst, x[0] + 1e-6)
            cands = [implied[j] for j in range(max(0, k - 40), k) if implied[j] is not None and pst[j] >= x[0] - 10.0]
            if k > 0 and implied[k - 1] is not None:
                cands.append(implied[k - 1])
            if any(math.hypot(c[0] - x[1], c[1] - x[2]) <= MATCH_XY and abs(wrap(c[2] - x[3])) <= MATCH_YAW
                   for c in cands):
                explained += 1
        s['explained_share'] = round(explained / len(mo), 3)
        if s['explained_share'] < EXPLAINED_SHARE:
            problems.append(f"{r}: only {100 * s['explained_share']:.0f} % of the map -> {r}/odom transforms match "
                            f"its amcl_pose (numeric inconsistency)")
        if truth and truth.get(r):
            rcv = [x[4] for x in mo]
            errs = []
            for tt, tx, ty, tyaw in truth[r]:
                if not t0 <= tt <= t1:
                    continue
                k = bisect.bisect_right(rcv, tt) - 1
                o = interp(ob, obt, tt)
                if k < 0 or o is None:
                    continue
                est = compose(tuple(mo[k][1:4]), o)
                errs.append(math.hypot(est[0] - tx, est[1] - ty))
            if errs:
                errs.sort()
                s['amcl_err_p95_m'] = round(errs[int(0.95 * (len(errs) - 1))], 3)
                s['amcl_err_median_m'] = round(errs[len(errs) // 2], 3)
    return not problems, problems, stats


def judge_run(monitor_json, trial_dir):
    """Judgement of a recorded mission: window = the scored phases of the trial's timeline, truth from truth.csv."""
    raw = json.loads(Path(monitor_json).read_text())
    tl = json.loads((Path(trial_dir) / 'timeline.json').read_text())
    scored = [p for p in tl['phases'] if p['scored']]
    if not scored:
        return False, ['no scored phase in the trial'], {}
    t0 = scored[0]['start_t']
    t1 = max((p['end_t'] if p['end_t'] is not None else p['start_t']) for p in scored)
    truth = {r: [] for r in ROBOTS}
    with open(Path(trial_dir) / 'truth.csv') as f:
        head = f.readline().strip().split(',')
        idx = {r: (head.index(f'{r}_x'), head.index(f'{r}_y'), head.index(f'{r}_yaw')) for r in ROBOTS}
        for line in f:
            v = line.rstrip().split(',')
            t = float(v[0])
            for r, (ix, iy, iw) in idx.items():
                truth[r].append([t, float(v[ix]), float(v[iy]), float(v[iw])])
    ok, problems, stats = judge(raw, (t0, t1), truth)
    assembly = next((phase for phase in scored if phase.get('name', phase['phase']) == 'assemble'), None)
    if assembly and assembly.get('end_reason') == 'succeeded':
        for robot in ROBOTS:
            if not any(t0 <= transform[4] <= assembly['end_t'] for transform in raw['map_odom'][robot]):
                problems.append(f'{robot}: no AMCL map-to-odometry transform by successful assembly')
    return not problems, problems, stats


if __name__ == '__main__':
    if len(sys.argv) == 7 and sys.argv[1] == 'record':
        record(sys.argv[2], int(sys.argv[3]), sys.argv[4], int(sys.argv[5]), sys.argv[6])
    elif len(sys.argv) == 4 and sys.argv[1] == 'calibrate':
        calibrate_probe(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == 'judge':
        ok, probs, st = judge_run(sys.argv[2], sys.argv[3])
        print(json.dumps({'ok': ok, 'problems': probs, 'stats': st}, indent=1))
    else:
        sys.exit(__doc__)
