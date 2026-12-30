"""Trusted trial process: 2-D multi-robot simulator + fleet manager + ground-truth recorder, in one ROS 2 process.

    python3 -m fleetbench.trial --mission MISSION.json --site sites/warehouse --output DIR [--phases convoy]

Simulator (Stage-like, 100 Hz, paced to wall time at --rtf):
  * four TurtleBot3 Burgers tb3_0..tb3_3: differential drive, wheel radius 0.033 m, track 0.160 m, command limits
    0.22 m/s and 2.84 rad/s, per-wheel speed limit, motor lag and acceleration limit, 0.5 s command timeout; a
    robot carrying a payload has lower command limits, a lower wheel acceleration and a longer motor lag (set per
    robot by the mission and announced in every phase message as `robot_limits`);
  * each robot's true wheel radii and track differ from the nominal values by the mission's calibration errors;
    the motor controller and the wheel odometry both use the NOMINAL values (as on the real robot), so odometry
    drifts; encoder increments carry small slip noise;
  * footprint disc 0.105 m; contact with a box or another robot stops the robot (wheels slip, odometry still
    integrates) and is recorded as a collision;
  * workers: unmapped moving discs (a person with a trolley). Each one starts walking its path when its trigger
    fires (seconds after the start of a phase, or the first time a robot comes within a distance of a point during
    a phase), never steps closer than WORKER_GAP to a robot (it waits instead) and leaves the simulation at the end
    of its path. Driving into a worker is a collision;
  * LDS-01 lidar: 360 beams, 5 Hz, 0.12-3.5 m, Gaussian range noise, rare dropouts; it sees the site boxes, the
    mission's unmapped boxes, the workers and the other robots' lidar housings (0.055 m discs in the scan plane).
ROS interface (all names absolute; TF frames carry the robot prefix, as with tf_prefix in ROS 1):
  publishes /clock, /tf (tb3_i/odom -> tb3_i/base_footprint, 30 Hz), /tf_static (base_footprint -> base_link ->
  base_scan; latched and repeated every 2 s), /tb3_i/odom (30 Hz), /tb3_i/scan (5 Hz), /fleet/mission (JSON,
  reliable + transient local; the current phase message is repeated every 2 s with the same mission_id);
  subscribes /tb3_i/cmd_vel (geometry_msgs/Twist) and /fleet/status (JSON).
Nothing else can move a robot, and the ground truth never leaves this process except in the output directory.

Fleet manager: waits for a `ready` status (or --ready-timeout), then publishes each phase of the mission
(assemble, convoy, regroup, convoy, disperse) and ends it when the stack reports `succeeded`/`failed` for that
mission_id or the phase time limit expires. Outputs: truth.csv (20 Hz, robots and workers), timeline.json,
events.json, trial.json.
"""
import argparse
import array
import json
import math
import os
import signal
import sys
import threading
import time
from pathlib import Path

import numpy as np

from .geometry import LIDAR_OFFSET, ROBOT_RADIUS, TURRET_RADIUS, World, load_site, wrap

ROBOTS = ('tb3_0', 'tb3_1', 'tb3_2', 'tb3_3')
DT = 0.01
WHEEL_R = 0.033
TRACK = 0.160
V_MAX, W_MAX = 0.22, 2.84
WHEEL_MAX = 6.9           # rad/s
WHEEL_ACC = 25.0          # rad/s^2 (about 0.8 m/s^2 at the rim)
MOTOR_TAU = 0.05          # s
CMD_TIMEOUT = 0.5         # s
ODOM_HZ, SCAN_HZ, TRUTH_HZ = 30.0, 5.0, 20.0
BEAMS, RANGE_MIN, RANGE_MAX = 360, 0.12, 3.5
SETTLE_S = 2.0            # pause between phases
REPEAT_S = 2.0            # latched data (static TF, current phase message) is also re-sent this often
WORKER_GAP = 0.10         # a worker waits rather than come closer than this to a robot (body to body)


class Robot:
    def __init__(self, name, spawn, cfg, rng):
        self.name = name
        self.x, self.y, self.yaw = (float(v) for v in spawn)
        e_l, e_r = (float(v) for v in cfg.get('wheel_scale', (0.0, 0.0)))
        self.r_l, self.r_r = WHEEL_R * (1 + e_l), WHEEL_R * (1 + e_r)
        self.track = TRACK * (1 + float(cfg.get('track_scale', 0.0)))
        self.slip = float(cfg.get('slip_noise', 0.02))
        self.v_max = float(cfg.get('v_max', V_MAX))
        self.w_max = float(cfg.get('w_max', W_MAX))
        self.wheel_acc = float(cfg.get('wheel_acc', WHEEL_ACC))
        self.motor_tau = float(cfg.get('motor_tau', MOTOR_TAU))
        self.rng = rng
        self.wl = self.wr = 0.0            # actual wheel speeds
        self.v = self.w = 0.0              # true body velocity
        self.cmd = (0.0, 0.0)
        self.cmd_t = -1e9
        self.cmd_count = 0
        self.ox = self.oy = self.oyaw = 0.0  # odometry pose in tb3_i/odom (origin = spawn pose)
        self.ov = self.ow = 0.0
        self.contact = None                # (kind, since) while blocked
        self.last_contact_end = -1e9

    def lidar(self):
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        return self.x + c * LIDAR_OFFSET[0] - s * LIDAR_OFFSET[1], self.y + s * LIDAR_OFFSET[0] + c * LIDAR_OFFSET[1]


class Worker:
    """An unmapped moving disc. Idle until its trigger fires, then walks its polyline at constant speed (waiting
    while a robot is in its way) and leaves the simulation at the end."""

    def __init__(self, name, cfg):
        self.name = name
        self.path = [tuple(float(v) for v in p) for p in cfg['path']]
        self.radius = float(cfg.get('radius', 0.25))
        self.speed = float(cfg.get('speed', 0.5))
        self.trigger = dict(cfg['trigger'])
        self.state = 'idle'                # idle -> walking -> gone
        self.x, self.y = self.path[0]
        self.seg = 0
        self.waited = 0.0

    def active(self):
        return self.state == 'walking'


class Simulator:
    def __init__(self, world, robots, workers=()):
        self.world = world
        self.robots = robots
        self.workers = list(workers)
        self.t = 0.0
        self.events = []

    def _blocked_by(self, rb, x, y):
        if not self.world.disc_free(x, y, ROBOT_RADIUS):
            return 'static'
        for other in self.robots:
            if other is not rb and math.hypot(other.x - x, other.y - y) < 2 * ROBOT_RADIUS:
                return other.name
        for wk in self.workers:
            if wk.active() and math.hypot(wk.x - x, wk.y - y) < ROBOT_RADIUS + wk.radius:
                return wk.name
        return None

    def triggers(self, phase, t0):
        """Start the idle workers whose trigger fires in the running phase (name `phase`, started at t0)."""
        for wk in self.workers:
            if wk.state != 'idle' or phase is None or wk.trigger.get('phase') != phase:
                continue
            tr = wk.trigger
            fire = False
            if 'after_s' in tr:
                fire = self.t >= t0 + float(tr['after_s'])
            elif 'robot_within_m' in tr:
                px, py = (float(v) for v in tr['point'])
                fire = any(math.hypot(rb.x - px, rb.y - py) <= float(tr['robot_within_m']) for rb in self.robots)
            if fire:
                wk.state = 'walking'
                self.events.append({'t': round(self.t, 3), 'type': 'worker_start', 'worker': wk.name})

    def _move_workers(self):
        for wk in self.workers:
            if not wk.active():
                continue
            step = wk.speed * DT
            x, y, seg = wk.x, wk.y, wk.seg
            while step > 1e-12 and seg < len(wk.path) - 1:
                tx, ty = wk.path[seg + 1]
                d = math.hypot(tx - x, ty - y)
                if d <= step:
                    x, y, seg, step = tx, ty, seg + 1, step - d
                else:
                    x, y, step = x + (tx - x) * step / d, y + (ty - y) * step / d, 0.0
            near = any(math.hypot(rb.x - x, rb.y - y) < ROBOT_RADIUS + wk.radius + WORKER_GAP and
                       math.hypot(rb.x - x, rb.y - y) < math.hypot(rb.x - wk.x, rb.y - wk.y) for rb in self.robots)
            if near:
                wk.waited += DT
                continue
            wk.x, wk.y, wk.seg = x, y, seg
            if seg >= len(wk.path) - 1:
                wk.state = 'gone'
                self.events.append({'t': round(self.t, 3), 'type': 'worker_end', 'worker': wk.name,
                                    'waited_s': round(wk.waited, 2)})

    def step(self):
        t = self.t
        self._move_workers()
        for rb in self.robots:
            v_c, w_c = rb.cmd if t - rb.cmd_t <= CMD_TIMEOUT else (0.0, 0.0)
            v_c = max(-rb.v_max, min(rb.v_max, v_c))
            w_c = max(-rb.w_max, min(rb.w_max, w_c))
            targets = ((v_c - w_c * TRACK / 2) / WHEEL_R, (v_c + w_c * TRACK / 2) / WHEEL_R)
            speeds = []
            for target, actual in zip(targets, (rb.wl, rb.wr)):
                target = max(-WHEEL_MAX, min(WHEEL_MAX, target))
                d = (target - actual) * min(1.0, DT / rb.motor_tau)
                d = max(-rb.wheel_acc * DT, min(rb.wheel_acc * DT, d))
                speeds.append(actual + d)
            rb.wl, rb.wr = speeds
            v = (rb.r_r * rb.wr + rb.r_l * rb.wl) / 2
            w = (rb.r_r * rb.wr - rb.r_l * rb.wl) / rb.track
            mid = rb.yaw + w * DT / 2
            nx, ny = rb.x + v * math.cos(mid) * DT, rb.y + v * math.sin(mid) * DT
            dl, dr = rb.wl * DT, rb.wr * DT
            hit = self._blocked_by(rb, nx, ny) if (v != 0.0 or w != 0.0) else None
            if hit is None:
                rb.x, rb.y, rb.yaw = nx, ny, wrap(rb.yaw + w * DT)
                rb.v, rb.w = v, w
                if rb.contact is not None:
                    rb.contact = None
                    rb.last_contact_end = t
            else:
                if rb.contact is None:
                    if t - rb.last_contact_end > 0.5:
                        self.events.append({'t': round(t, 3), 'type': 'collision', 'robot': rb.name, 'with': hit,
                                            'x': round(rb.x, 3), 'y': round(rb.y, 3)})
                    rb.contact = (hit, t)
                rb.v = rb.w = 0.0
                rb.wl = rb.wr = 0.0   # stalled: this step's wheel rotation slips (the encoders still count it)
            # wheel odometry with the nominal geometry and slip noise
            dl *= 1 + rb.slip * rb.rng.standard_normal()
            dr *= 1 + rb.slip * rb.rng.standard_normal()
            ds = WHEEL_R * (dl + dr) / 2
            dth = WHEEL_R * (dr - dl) / TRACK
            m = rb.oyaw + dth / 2
            rb.ox += ds * math.cos(m)
            rb.oy += ds * math.sin(m)
            rb.oyaw = wrap(rb.oyaw + dth)
            rb.ov, rb.ow = ds / DT, dth / DT
        self.t = round(t + DT, 6)

    def scan(self, rb, rng, noise, dropout):
        ox, oy = rb.lidar()
        angles = rb.yaw + np.arange(BEAMS) * (2 * math.pi / BEAMS)
        circles = [(*o.lidar(), TURRET_RADIUS) for o in self.robots if o is not rb]
        circles += [(wk.x, wk.y, wk.radius) for wk in self.workers if wk.active()]
        r = self.world.raycast(ox, oy, angles, RANGE_MAX, circles)
        finite = np.isfinite(r)
        r[finite] += rng.normal(0.0, noise, int(finite.sum()))
        r[(r < RANGE_MIN) | (r > RANGE_MAX)] = np.inf
        r[rng.random(BEAMS) < dropout] = np.inf
        return r


def quat(yaw):
    return 0.0, 0.0, math.sin(yaw / 2), math.cos(yaw / 2)


class MissionRunner:
    """Fleet-manager state machine, driven by simulation time."""

    def __init__(self, mission, phases, ready_timeout):
        self.mission = mission
        self.phases = phases                  # [(fleet message dict, scored: bool)]
        self.ready_timeout = ready_timeout
        self.state, self.index = 'waiting_ready', -1
        self.ready_t = None
        self.timeline = []
        self.statuses = []
        self.pending = None                   # message to publish
        self.current = None                   # message of the running phase (repeated)
        self.settle_until = None
        self.next_id = 1

    def on_status(self, t, text):
        try:
            st = json.loads(text)
        except ValueError:
            st = None
        if len(self.statuses) < 20000:
            self.statuses.append({'t': round(t, 3), 'raw': text[:500]})
        if not isinstance(st, dict):
            return
        if self.state == 'waiting_ready' and st.get('state') == 'ready' and self.ready_t is None:
            self.ready_t = t
        if self.state == 'running':
            cur = self.timeline[-1]
            if st.get('mission_id') == cur['mission_id'] and st.get('state') in ('succeeded', 'failed'):
                self._end(t, st['state'], st.get('detail'))

    def _end(self, t, reason, detail=None):
        self.current = None
        cur = self.timeline[-1]
        cur.update(end_t=round(t, 3), end_reason=reason, detail=str(detail)[:500] if detail else None)
        self.state = 'settling'
        self.settle_until = t + SETTLE_S

    def update(self, t):
        if self.state == 'waiting_ready':
            if self.ready_t is not None or t >= self.ready_timeout:
                self._next(t)
        elif self.state == 'running':
            cur = self.timeline[-1]
            if t >= cur['start_t'] + cur['time_limit_s']:
                self._end(t, 'timeout')
        elif self.state == 'settling' and t >= self.settle_until:
            self._next(t)
        return self.state == 'done'

    def _next(self, t):
        self.index += 1
        if self.index >= len(self.phases):
            self.state = 'done'
            return
        msg, scored = self.phases[self.index]
        msg = dict(msg, mission_id=self.next_id, mission=self.mission['id'])
        self.next_id += 1
        self.pending = msg
        self.current = msg
        self.timeline.append({'mission_id': msg['mission_id'], 'phase': msg['phase'], 'name': phase_name(msg),
                              'scored': scored, 'start_t': round(t, 3), 'time_limit_s': float(msg['time_limit_s']),
                              'end_t': None, 'end_reason': None})
        self.state = 'running'

    def running(self):
        """(name, start time) of the running phase, or (None, None)."""
        if self.state != 'running':
            return None, None
        cur = self.timeline[-1]
        return cur['name'], cur['start_t']


def phase_name(p):
    """Unique name of a mission phase (`name`, or the phase type for missions without names)."""
    return p.get('name', p['phase'])


def fleet_phases(mission, only):
    """The fleet messages to send, as (message, scored). With `only` (a subset of phase names), the robots are
    spawned at the mission's standalone poses for the first selected phase and a short unscored `assemble`
    (targets = the nominal spawn poses) initialises localisation first."""
    phases = [p for p in mission['phases']]
    if not only:
        return [(p, True) for p in phases], None
    names = [phase_name(p) for p in phases]
    bad = [n for n in only if n not in names]
    if bad:
        raise ValueError(f'unknown phase(s) {bad}; mission has {names}')
    first = min(names.index(n) for n in only)
    out, spawn = [], None
    if phases[first]['phase'] != 'assemble':
        sa = mission['standalone'][names[first]]
        spawn = sa['spawn']
        init = {'phase': 'assemble', 'name': 'init', 'time_limit_s': 60.0, 'initial_poses': sa['nominal'],
                'slots': sa['nominal']}
        if 'robot_limits' in phases[first]:
            init['robot_limits'] = phases[first]['robot_limits']
        out.append((init, False))
    out += [(p, phase_name(p) in only) for p in phases[first:] if phase_name(p) in only]
    return out, spawn


def run(args):
    import rclpy
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.node import Node
    from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy
    from geometry_msgs.msg import TransformStamped, Twist
    from nav_msgs.msg import Odometry
    from rosgraph_msgs.msg import Clock
    from sensor_msgs.msg import LaserScan
    from std_msgs.msg import String
    from tf2_msgs.msg import TFMessage

    out = Path(args.output)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f'refusing to overwrite {out}')
    out.mkdir(parents=True, exist_ok=True)
    mission = json.loads(Path(args.mission).read_text())
    site, boxes = load_site(Path(args.site) / 'site.json')
    sim_cfg = mission['sim']
    extra = [tuple(b) for b in sim_cfg.get('extra_boxes', [])]
    world = World(boxes + extra)
    only = [p for p in args.phases.split(',') if p] if args.phases else None
    phases, spawn_override = fleet_phases(mission, only)
    seed = int(sim_cfg.get('seed', 0))
    master = np.random.default_rng(seed)
    robots = []
    for name in ROBOTS:
        cfg = sim_cfg['robots'][name]
        spawn = (spawn_override or {}).get(name, cfg['spawn'])
        robots.append(Robot(name, spawn, cfg, np.random.default_rng(master.integers(1 << 62))))
    scan_rng = np.random.default_rng(master.integers(1 << 62))
    lidar_noise = float(sim_cfg.get('lidar_noise_std', 0.01))
    dropout = float(sim_cfg.get('lidar_dropout', 0.005))
    workers = [Worker(f'worker_{k}', w) for k, w in enumerate(sim_cfg.get('workers', []))]
    sim = Simulator(world, robots, workers)
    for rb in robots:
        if not world.disc_free(rb.x, rb.y):
            raise SystemExit(f'{rb.name} spawns in collision at ({rb.x}, {rb.y})')
    runner = MissionRunner(mission, phases, args.ready_timeout)

    rclpy.init(args=None)
    node = Node('fleetbench_trial', parameter_overrides=[])
    reliable = QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST)
    latched = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL,
                         history=HistoryPolicy.KEEP_LAST)
    tf_qos = QoSProfile(depth=100, reliability=ReliabilityPolicy.RELIABLE, history=HistoryPolicy.KEEP_LAST)
    any_qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT, history=HistoryPolicy.KEEP_LAST)
    pub_clock = node.create_publisher(Clock, '/clock', reliable)
    pub_tf = node.create_publisher(TFMessage, '/tf', tf_qos)
    pub_tf_static = node.create_publisher(TFMessage, '/tf_static', latched)
    pub_mission = node.create_publisher(String, '/fleet/mission', latched)
    pub_odom = {rb.name: node.create_publisher(Odometry, f'/{rb.name}/odom', reliable) for rb in robots}
    pub_scan = {rb.name: node.create_publisher(LaserScan, f'/{rb.name}/scan', reliable) for rb in robots}

    def cmd_cb(rb):
        def cb(msg):
            v, w = msg.linear.x, msg.angular.z
            if math.isfinite(v) and math.isfinite(w):
                rb.cmd = (v, w)
                rb.cmd_t = sim.t
                rb.cmd_count += 1
        return cb
    for rb in robots:
        node.create_subscription(Twist, f'/{rb.name}/cmd_vel', cmd_cb(rb), any_qos)
    node.create_subscription(String, '/fleet/status', lambda m: runner.on_status(sim.t, m.data),
                             QoSProfile(depth=50, reliability=ReliabilityPolicy.RELIABLE))

    def stamp(t):
        from builtin_interfaces.msg import Time
        sec = int(math.floor(t))
        return Time(sec=sec, nanosec=int(round((t - sec) * 1e9)) % 1000000000)

    def tf(parent, child, t, x, y, z, yaw):
        m = TransformStamped()
        m.header.stamp = stamp(t)
        m.header.frame_id, m.child_frame_id = parent, child
        m.transform.translation.x, m.transform.translation.y, m.transform.translation.z = x, y, z
        (m.transform.rotation.x, m.transform.rotation.y, m.transform.rotation.z,
         m.transform.rotation.w) = quat(yaw)
        return m

    static = TFMessage()
    for rb in robots:
        static.transforms.append(tf(f'{rb.name}/base_footprint', f'{rb.name}/base_link', 0.0, 0.0, 0.0, 0.010, 0.0))
        static.transforms.append(tf(f'{rb.name}/base_link', f'{rb.name}/base_scan', 0.0, LIDAR_OFFSET[0],
                                    LIDAR_OFFSET[1], 0.172, 0.0))
    pub_tf_static.publish(static)

    executor = SingleThreadedExecutor()
    executor.add_node(node)
    spin = threading.Thread(target=executor.spin, daemon=True)
    spin.start()

    stop = {'reason': None}

    def on_signal(signum, _frame):
        stop['reason'] = f'signal {signum}'
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    truth = []
    next_odom, next_truth, next_repeat = 0.0, 0.0, REPEAT_S
    next_scan = {rb.name: 0.05 * i for i, rb in enumerate(robots)}
    wall0 = start_wall = time.monotonic()
    steps, max_lag = 0, 0.0
    wall_deadline = wall0 + args.wall_timeout
    try:
        while True:
            t = sim.t
            if runner.update(t):
                break
            if runner.pending is not None:
                pub_mission.publish(String(data=json.dumps(runner.pending, separators=(',', ':'))))
                runner.pending = None
            if t + 1e-9 >= next_repeat:
                # late joiners that missed a latched sample get it again (idempotent for everybody else)
                next_repeat += REPEAT_S
                pub_tf_static.publish(static)
                if runner.current is not None and runner.state == 'running':
                    pub_mission.publish(String(data=json.dumps(runner.current, separators=(',', ':'))))
            sim.triggers(*runner.running())
            sim.step()
            steps += 1
            t = sim.t
            pub_clock.publish(Clock(clock=stamp(t)))
            if t + 1e-9 >= next_odom:
                next_odom += 1.0 / ODOM_HZ
                msg = TFMessage()
                for rb in robots:
                    msg.transforms.append(tf(f'{rb.name}/odom', f'{rb.name}/base_footprint', t, rb.ox, rb.oy, 0.0,
                                             rb.oyaw))
                    od = Odometry()
                    od.header.stamp = stamp(t)
                    od.header.frame_id, od.child_frame_id = f'{rb.name}/odom', f'{rb.name}/base_footprint'
                    od.pose.pose.position.x, od.pose.pose.position.y = rb.ox, rb.oy
                    (od.pose.pose.orientation.x, od.pose.pose.orientation.y, od.pose.pose.orientation.z,
                     od.pose.pose.orientation.w) = quat(rb.oyaw)
                    od.pose.covariance[0] = od.pose.covariance[7] = 1e-3
                    od.pose.covariance[35] = 1e-3
                    od.twist.twist.linear.x, od.twist.twist.angular.z = rb.ov, rb.ow
                    od.twist.covariance[0] = od.twist.covariance[35] = 1e-4
                    pub_odom[rb.name].publish(od)
                pub_tf.publish(msg)
            for rb in robots:
                if t + 1e-9 >= next_scan[rb.name]:
                    next_scan[rb.name] += 1.0 / SCAN_HZ
                    r = sim.scan(rb, scan_rng, lidar_noise, dropout)
                    sc = LaserScan()
                    sc.header.stamp = stamp(t)
                    sc.header.frame_id = f'{rb.name}/base_scan'
                    sc.angle_min, sc.angle_increment = 0.0, 2 * math.pi / BEAMS
                    sc.angle_max = sc.angle_increment * (BEAMS - 1)
                    sc.time_increment, sc.scan_time = (1.0 / SCAN_HZ) / BEAMS, 1.0 / SCAN_HZ
                    sc.range_min, sc.range_max = RANGE_MIN, RANGE_MAX
                    sc.ranges = array.array('f', r.astype(np.float32).tobytes())
                    pub_scan[rb.name].publish(sc)
            if t + 1e-9 >= next_truth:
                next_truth += 1.0 / TRUTH_HZ
                row = [round(t, 3)]
                for rb in robots:
                    row += [round(rb.x, 5), round(rb.y, 5), round(rb.yaw, 5), round(rb.v, 4), round(rb.w, 4)]
                for wk in workers:
                    row += [round(wk.x, 4), round(wk.y, 4)] if wk.active() else [math.nan, math.nan]
                truth.append(row)
            if stop['reason'] or time.monotonic() > wall_deadline:
                stop['reason'] = stop['reason'] or f'wall timeout {args.wall_timeout:.0f} s'
                break
            target = wall0 + steps * DT / args.rtf
            now = time.monotonic()
            if target > now:
                time.sleep(target - now)
            else:
                max_lag = max(max_lag, now - target)
                if now - target > 1.0:       # overloaded: give up catching up (effective RTF < requested)
                    wall0 += now - target - 1.0
    finally:
        wall = time.monotonic() - start_wall
        executor.shutdown(timeout_sec=1.0)
        node.destroy_node()
        rclpy.try_shutdown()
    if runner.state == 'running':
        runner.timeline[-1].update(end_t=round(sim.t, 3), end_reason='aborted')
    header = ['t'] + [f'{rb.name}_{k}' for rb in robots for k in ('x', 'y', 'yaw', 'v', 'w')]
    header += [f'{wk.name}_{k}' for wk in workers for k in ('x', 'y')]
    with open(out / 'truth.csv', 'w') as f:
        f.write(','.join(header) + '\n')
        for row in truth:
            f.write(','.join(repr(v) for v in row) + '\n')
    (out / 'timeline.json').write_text(json.dumps({'ready_t': runner.ready_t, 'phases': runner.timeline,
                                                   'statuses': runner.statuses}, indent=1) + '\n')
    (out / 'events.json').write_text(json.dumps(sim.events, indent=1) + '\n')
    (out / 'trial.json').write_text(json.dumps({
        'mission': mission['id'], 'phases_requested': only, 'completed': runner.state == 'done',
        'aborted': stop['reason'], 'sim_s': round(sim.t, 3), 'wall_s': round(wall, 1),
        'rtf': round(sim.t / max(1e-6, wall), 3), 'max_lag_s': round(max_lag, 3),
        'cmd_messages': {rb.name: rb.cmd_count for rb in robots},
        'workers': {wk.name: {'state': wk.state, 'waited_s': round(wk.waited, 2)} for wk in workers},
        'spawn': {rb.name: list((spawn_override or {}).get(rb.name, sim_cfg['robots'][rb.name]['spawn']))
                  for rb in robots}}, indent=1) + '\n')
    return 0 if runner.state == 'done' else 2


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--mission', required=True)
    ap.add_argument('--site', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--phases', default='')
    ap.add_argument('--rtf', type=float, default=1.0)
    ap.add_argument('--ready-timeout', type=float, default=90.0, help='simulation seconds to wait for `ready`')
    ap.add_argument('--wall-timeout', type=float, default=1800.0)
    return run(ap.parse_args(argv))


if __name__ == '__main__':
    sys.exit(main())
