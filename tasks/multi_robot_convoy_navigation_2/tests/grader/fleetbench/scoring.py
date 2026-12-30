"""Mission scoring from the trusted trial outputs (ground truth only; nothing the fleet stack reports about itself
is trusted except its `succeeded` declaration, which ends a phase).

    python3 -m fleetbench.scoring <mission.json> <trial dir> [--json out.json]

A mission is a sequence of named phases (assemble, convoy1, regroup, convoy2, disperse). Check ids are
`<phase name>_<check>`, weights in GOTO_CHECKS / CONVOY_CHECKS.
  goto phases (assemble, regroup, disperse)
    <phase>_pose    the stack reported `succeeded` before the time limit, and at that moment every robot was within
                    pose_tolerance_m and yaw_tolerance_rad of its target, with translation and rotation stopped
    <phase>_safety  no collision (with the site, a pallet, another robot or a worker), no pair of robots closer
                    than min_separation_m (centre to centre) and no robot closer than actor_clearance_m to a worker
                    (body to body) during the phase (for the first phase: from the start of the trial)
  convoy legs (leader = the message's `leader`; s = arc length along the route)
    <phase>_leader  the leader reached the route end (leader_arrival_tolerance_m), its average speed from the phase
                    start to arrival was >= min_average_speed_mps, and it stayed within leader_max_cross_track_m of the
                    route
    <phase>_offset  offset-formation windows: follower error to the rigid slot (leader truth pose + offset) with RMS
                    <= offset_rms_m and max <= offset_max_m for every follower
    <phase>_column  column windows: follower distance to the leader's actual (truth) path with RMS <=
                    column_cross_track_rms_m and max <= column_cross_track_max_m, and along-path spacing error (to
                    k * spacing behind the leader, measured along the leader's path) with RMS <= column_spacing_rms_m
    <phase>_final   `succeeded` reported; at that moment the leader is at the route end, every follower is within
                    final_formation_tolerance_m of its slot in the last formation, and all robots are stopped
    <phase>_safety  as above
  A formation window of schedule entry k spans s in [s_k + transition_distance_m, s_{k+1}) while the leader is on
  its way to the route end; the transition part before it is only subject to the safety check.
"""
import argparse
import json
import math
import sys
from fractions import Fraction
from pathlib import Path

import numpy as np

ROBOTS = ('tb3_0', 'tb3_1', 'tb3_2', 'tb3_3')
ROBOT_RADIUS = 0.105
STOPPED_YAW_RATE_RPS = 0.02
GOTO_CHECKS = {'pose': 1.0, 'safety': 1.0}
CONVOY_CHECKS = {'leader': 1.0, 'offset': 1.5, 'column': 1.5, 'final': 0.5, 'safety': 1.0}


def phase_name(p):
    return p.get('name', p['phase'])


def mission_checks(mission, names=None):
    """{check id: weight} of a mission (of its phases in `names` only, when given), in phase order."""
    out = {}
    for p in mission['phases']:
        n = phase_name(p)
        if names is not None and n not in names:
            continue
        for c, w in (CONVOY_CHECKS if p['phase'] == 'convoy' else GOTO_CHECKS).items():
            out[f'{n}_{c}'] = w
    return out


def wrap(a):
    return (np.asarray(a) + np.pi) % (2 * np.pi) - np.pi


def load_truth(path, n_workers=0):
    """t [N], pose [N, 4, 3], vel [N, 4, 2], workers [N, W, 2] (NaN while a worker is not in the simulation)."""
    with open(path) as f:
        header = f.readline().strip().split(',')
        data = np.loadtxt(f, delimiter=',', ndmin=2)
    if data.shape[0] < 2 or data.shape[1] != len(header):
        raise ValueError('truth.csv is empty or malformed')
    t = data[:, 0]
    if not np.all(np.isfinite(data[:, :1 + 5 * len(ROBOTS)])):
        raise ValueError('truth.csv has non-finite robot samples')
    pose = np.stack([data[:, [header.index(f'{r}_{k}') for k in ('x', 'y', 'yaw')]] for r in ROBOTS], axis=1)
    vel = np.stack([data[:, [header.index(f'{r}_{k}') for k in ('v', 'w')]] for r in ROBOTS], axis=1)
    workers = np.stack([data[:, [header.index(f'worker_{k}_{c}') for c in ('x', 'y')]] for k in range(n_workers)],
                       axis=1) if n_workers else np.zeros((len(t), 0, 2))
    if not np.all(np.isfinite(workers).all(axis=2) | np.isnan(workers).all(axis=2)):
        raise ValueError('truth.csv has malformed worker coordinates')
    return t, pose, vel, workers


class Polyline:
    def __init__(self, pts):
        self.p = np.asarray(pts, float)
        seg = np.diff(self.p, axis=0)
        self.len = np.hypot(seg[:, 0], seg[:, 1])
        keep = self.len > 1e-9
        self.p = np.vstack([self.p[:1], self.p[1:][keep]])
        seg = np.diff(self.p, axis=0)
        self.len = np.hypot(seg[:, 0], seg[:, 1])
        self.cum = np.concatenate([[0.0], np.cumsum(self.len)])
        self.dir = seg / self.len[:, None]
        self.length = float(self.cum[-1])

    def project(self, q, lo=None, hi=None):
        """(s, signed lateral distance) of point q; restricted to s in [lo, hi] when given."""
        a = self.p[:-1]
        rel = q[None, :] - a
        t = np.clip((rel * self.dir).sum(1), 0.0, self.len)
        s = self.cum[:-1] + t
        foot = a + self.dir * t[:, None]
        d = np.hypot(*(q[None, :] - foot).T)
        if lo is not None or hi is not None:
            mask = (s >= (lo if lo is not None else -1)) & (s <= (hi if hi is not None else 1e9))
            if mask.any():
                d = np.where(mask, d, np.inf)
        i = int(np.argmin(d))
        cross = self.dir[i, 0] * rel[i, 1] - self.dir[i, 1] * rel[i, 0]
        return float(s[i]), float(math.copysign(d[i], cross))

    def at(self, s):
        s = min(max(s, 0.0), self.length)
        i = min(int(np.searchsorted(self.cum, s, side='right') - 1), len(self.len) - 1)
        return self.p[i] + self.dir[i] * (s - self.cum[i])


def phase_index(t, t0, t1):
    return np.nonzero((t >= t0 - 1e-9) & (t <= t1 + 1e-9))[0]


def sample_at(t, when):
    return int(min(len(t) - 1, max(0, np.searchsorted(t, when - 1e-9))))


def meets_distance(a, b, distance, *parts):
    """Test inclusive limits on the recorded decimals, including both radii for body clearance."""
    limit = math.fsum(parts)
    # Only ambiguous subtractions/hypots need exact arithmetic. This band selects
    # the calculation method, never an allowance for a shortfall.
    scale = max(1.0, limit, float(np.max(np.abs(a))), float(np.max(np.abs(b))))
    band = 16 * math.ulp(scale)
    if distance.min() < limit - band:
        return False
    close = np.flatnonzero(distance <= limit + band)
    if not len(close):
        return True
    required2 = sum(Fraction(str(float(value))) for value in parts) ** 2
    for k in close:
        dx, dy = (Fraction(str(float(x))) - Fraction(str(float(y))) for x, y in zip(a[k], b[k]))
        if dx * dx + dy * dy < required2:
            return False
    return True


def safety(name, t, pose, workers, radii, events, t0, t1, req, first, include_end=True):
    lo = 0.0 if first else t0
    idx = phase_index(t, lo, t1)
    coll = [e for e in events if e.get('type') == 'collision' and lo - 1e-9 <= e['t'] <= t1 + 1e-9]
    if not include_end:
        idx = idx[t[idx] < t1 - 1e-9]
        coll = [event for event in coll if event['t'] < t1 - 1e-9]
    clear = req.get('actor_clearance_m', 0.0)
    ok = not coll and len(idx) > 0
    dmin = math.inf
    pair = None
    for i in range(4):
        for j in range(i + 1, 4):
            if len(idx):
                a, b = pose[idx, i, :2], pose[idx, j, :2]
                d = np.hypot(*(a - b).T)
                ok = ok and meets_distance(a, b, d, req['min_separation_m'])
                k = int(np.argmin(d))
                if d[k] < dmin:
                    dmin, pair = float(d[k]), (ROBOTS[i], ROBOTS[j], float(t[idx[k]]))
    gmin, gpair = math.inf, None
    for w in range(workers.shape[1]):
        live = np.isfinite(workers[idx, w, 0])
        if not live.any():
            continue
        for i in range(4):
            a, b = pose[idx[live], i, :2], workers[idx[live], w, :2]
            d = np.hypot(*(a - b).T)
            ok = ok and meets_distance(a, b, d, clear, radii[w], ROBOT_RADIUS)
            g = d - radii[w] - ROBOT_RADIUS
            k = int(np.argmin(g))
            if g[k] < gmin:
                gmin, gpair = float(g[k]), (ROBOTS[i], f'worker_{w}', float(t[idx][live][k]))
    detail = (f"{len(coll)} collision(s)" + (f" first {coll[0]}" if coll else '') +
              f"; min separation {dmin:.3f} m" + (f" ({pair[0]}-{pair[1]} at t={pair[2]:.1f})" if pair else '') +
              f" (>= {req['min_separation_m']})")
    if workers.shape[1]:
        detail += (f"; worker clearance {gmin:.3f} m" if gpair else '; no worker during the phase') + \
                  (f" ({gpair[0]}-{gpair[1]} at t={gpair[2]:.1f})" if gpair else '') + f" (>= {clear})"
    return {'id': f'{name}_safety', 'pass': bool(ok), 'detail': detail, 'collisions': len(coll),
            'min_separation_m': dmin, 'worker_clearance_m': gmin if gpair else None}


def is_stopped(velocity, requirements):
    return (abs(float(velocity[0])) <= requirements['stopped_speed_mps']
            and abs(float(velocity[1])) <= STOPPED_YAW_RATE_RPS)


def targets_check(name, ph, targets, t, pose, vel, req):
    if ph['end_reason'] != 'succeeded':
        return {'id': f'{name}_pose', 'pass': False,
                'detail': f"phase ended by {ph['end_reason']} at t={ph['end_t']} (not reported succeeded)"}
    k = sample_at(t, ph['end_t'])
    errs, bad = {}, []
    for i, r in enumerate(ROBOTS):
        x, y, yaw = targets[r]
        dp = float(math.hypot(pose[k, i, 0] - x, pose[k, i, 1] - y))
        dy = float(abs(wrap(pose[k, i, 2] - yaw)))
        sp = float(abs(vel[k, i, 0]))
        angular_speed = float(abs(vel[k, i, 1]))
        errs[r] = {'pos_m': round(dp, 4), 'yaw_rad': round(dy, 4), 'speed_mps': round(sp, 4),
                   'yaw_rate_rps': round(angular_speed, 4)}
        if dp > req['pose_tolerance_m'] or dy > req['yaw_tolerance_rad'] or not is_stopped(vel[k, i], req):
            bad.append(r)
    dur = ph['end_t'] - ph['start_t']
    return {'id': f'{name}_pose', 'pass': not bad, 'errors': errs, 'duration_s': round(dur, 1),
            'detail': f"succeeded after {dur:.1f} s; " + ', '.join(
                f"{r}: {e['pos_m']:.3f} m/{e['yaw_rad']:.3f} rad, "
                f"{e['speed_mps']:.4f} m/s/{e['yaw_rate_rps']:.4f} rad/s" for r, e in errs.items())
            + (f"; out of tolerance: {bad}" if bad else '')}


def convoy_checks(name, ph, msg, t, pose, vel, req):
    out = []
    route = Polyline(msg['route'])
    L = route.length
    lead = ROBOTS.index(msg.get('leader', 'tb3_0'))
    idx = phase_index(t, ph['start_t'], ph['end_t'])
    if len(idx) < 2:
        return [{'id': f'{name}_{c}', 'pass': False, 'detail': 'no samples in the phase'}
                for c in ('leader', 'offset', 'column', 'final')]
    # leader progress along the route (windowed projection keeps s continuous)
    s_l, d_l = [], []
    s_prev = 0.0
    for k in idx:
        s, d = route.project(pose[k, lead, :2], s_prev - 1.0, s_prev + 1.5)
        s_l.append(s)
        d_l.append(d)
        s_prev = max(s_prev, s)
    s_l, d_l = np.asarray(s_l), np.asarray(d_l)
    end = route.p[-1]
    dist_end = np.hypot(pose[idx, lead, 0] - end[0], pose[idx, lead, 1] - end[1])
    arrived = np.nonzero((dist_end <= req['leader_arrival_tolerance_m']) & (s_l >= L - 0.5))[0]
    if len(arrived):
        ka = int(arrived[0])
        t_arr = float(t[idx[ka]])
        speed = L / max(1e-6, t_arr - ph['start_t'])
        ct = float(np.max(np.abs(d_l[:ka + 1])))
        ok = speed >= msg['min_average_speed_mps'] and ct <= req['leader_max_cross_track_m']
        out.append({'id': f'{name}_leader', 'pass': bool(ok), 'average_speed_mps': round(speed, 4),
                    'max_cross_track_m': round(ct, 4), 'arrival_t': t_arr,
                    'detail': f"arrived after {t_arr - ph['start_t']:.1f} s, average {speed:.3f} m/s (>= "
                              f"{msg['min_average_speed_mps']}), max cross-track {ct:.3f} m (<= "
                              f"{req['leader_max_cross_track_m']})"})
        active = np.arange(ka + 1)
    else:
        out.append({'id': f'{name}_leader', 'pass': False,
                    'detail': f"leader did not reach the route end (closest {dist_end.min():.2f} m, s max "
                              f"{s_l.max():.2f} of {L:.2f} m)"})
        active = np.arange(len(idx))
    # leader truth path (for the column metric)
    lp = pose[idx, lead, :2]
    lcum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(lp, axis=0).T))])
    lpath = Polyline(np.vstack([lp, lp[-1:] + 1e-6]))
    sched = msg['schedule'] + [{'s': math.inf, 'formation': None}]
    trans = float(msg['transition_distance_m'])
    offset_err = {r: [] for r in ROBOTS if ROBOTS.index(r) != lead}
    col_ct = {r: [] for r in offset_err}
    col_sp = {r: [] for r in offset_err}
    for j in active:
        k = idx[j]
        s = s_l[j]
        entry = None
        for e in range(len(sched) - 1):
            if sched[e]['s'] + trans <= s < sched[e + 1]['s']:
                entry = sched[e]
        if entry is None:
            continue
        f = msg['formations'][entry['formation']]
        xl, yl, th = pose[k, lead]
        if f['type'] == 'offset':
            c, sn = math.cos(th), math.sin(th)
            for r, (ox, oy) in f['offsets'].items():
                i = ROBOTS.index(r)
                sx, sy = xl + c * ox - sn * oy, yl + sn * ox + c * oy
                offset_err[r].append(math.hypot(pose[k, i, 0] - sx, pose[k, i, 1] - sy))
        else:
            sl = lcum[j]
            for rank, r in enumerate(f['order'][1:], start=1):
                want = sl - rank * float(f['spacing_m'])
                if want < 0:
                    continue
                i = ROBOTS.index(r)
                sf, df = lpath.project(pose[k, i, :2], want - 1.0, min(want + 1.0, sl))
                col_ct[r].append(abs(df))
                col_sp[r].append(sf - want)

    def rms(v):
        return float(np.sqrt(np.mean(np.square(v)))) if len(v) else None
    have = [r for r in offset_err if offset_err[r]]
    if have:
        stats = {r: {'rms_m': round(rms(v), 4), 'max_m': round(float(np.max(v)), 4), 'n': len(v)}
                 for r, v in offset_err.items() if v}
        ok = all(st['rms_m'] <= req['offset_rms_m'] and st['max_m'] <= req['offset_max_m'] for st in stats.values())
        out.append({'id': f'{name}_offset', 'pass': bool(ok and len(have) == len(offset_err)), 'stats': stats,
                    'detail': ', '.join(f"{r}: rms {st['rms_m']:.3f} max {st['max_m']:.3f} (n={st['n']})"
                                        for r, st in stats.items())
                    + f" (limits rms {req['offset_rms_m']}, max {req['offset_max_m']})"})
    else:
        out.append({'id': f'{name}_offset', 'pass': False, 'detail': 'no samples inside offset-formation windows'})
    have = [r for r in col_ct if col_ct[r]]
    if have:
        stats = {r: {'cross_rms_m': round(rms(col_ct[r]), 4), 'cross_max_m': round(float(np.max(col_ct[r])), 4),
                     'spacing_rms_m': round(rms(col_sp[r]), 4), 'n': len(col_ct[r])} for r in have}
        ok = all(st['cross_rms_m'] <= req['column_cross_track_rms_m'] and st['cross_max_m'] <=
                 req['column_cross_track_max_m'] and st['spacing_rms_m'] <= req['column_spacing_rms_m']
                 for st in stats.values())
        out.append({'id': f'{name}_column', 'pass': bool(ok and len(have) == len(col_ct)), 'stats': stats,
                    'detail': ', '.join(f"{r}: cross rms {st['cross_rms_m']:.3f} max {st['cross_max_m']:.3f}, "
                                        f"spacing rms {st['spacing_rms_m']:.3f} (n={st['n']})"
                                        for r, st in stats.items())
                    + f" (limits {req['column_cross_track_rms_m']}/{req['column_cross_track_max_m']}/"
                      f"{req['column_spacing_rms_m']})"})
    else:
        out.append({'id': f'{name}_column', 'pass': False, 'detail': 'no samples inside column windows'})
    # final formation
    if ph['end_reason'] != 'succeeded':
        out.append({'id': f'{name}_final', 'pass': False,
                    'detail': f"phase ended by {ph['end_reason']} (not reported succeeded)"})
    else:
        k = sample_at(t, ph['end_t'])
        last = msg['formations'][msg['schedule'][-1]['formation']]
        xl, yl, th = pose[k, lead]
        errs, bad = {}, []
        de = math.hypot(xl - end[0], yl - end[1])
        if de > req['leader_arrival_tolerance_m']:
            bad.append(ROBOTS[lead])
        errs[ROBOTS[lead]] = round(de, 4)
        kk = min(len(idx) - 1, int(np.searchsorted(t[idx], ph['end_t'] - 1e-9)))
        for r in offset_err:
            i = ROBOTS.index(r)
            if last['type'] == 'offset':
                ox, oy = last['offsets'][r]
                c, sn = math.cos(th), math.sin(th)
                sx, sy = xl + c * ox - sn * oy, yl + sn * ox + c * oy
            else:
                rank = last['order'].index(r)
                sx, sy = lpath.at(lcum[kk] - rank * float(last['spacing_m']))
            e = math.hypot(pose[k, i, 0] - sx, pose[k, i, 1] - sy)
            errs[r] = round(e, 4)
            if e > req['final_formation_tolerance_m']:
                bad.append(r)
        motion = {robot: {'speed_mps': round(abs(float(vel[k, robot_index, 0])), 4),
                          'yaw_rate_rps': round(abs(float(vel[k, robot_index, 1])), 4)}
                  for robot_index, robot in enumerate(ROBOTS)}
        moving = [robot for robot_index, robot in enumerate(ROBOTS) if not is_stopped(vel[k, robot_index], req)]
        out.append({'id': f'{name}_final', 'pass': not bad and not moving, 'errors': errs, 'motion': motion,
                    'detail': f"errors {errs} (tolerance {req['final_formation_tolerance_m']})"
                              + f"; motion {motion} (limits {req['stopped_speed_mps']} m/s, {STOPPED_YAW_RATE_RPS} rad/s)"
                              + (f"; out of tolerance {bad}" if bad else '') + (f"; moving {moving}" if moving else '')})
    return out


def score(mission, trial_dir, *, trusted=False, include_settling=True):
    trial_dir = Path(trial_dir)
    req = mission['requirements']
    msgs = {phase_name(p): p for p in mission['phases']}
    wcfg = mission.get('sim', {}).get('workers', [])
    radii = [float(w.get('radius', 0.25)) for w in wcfg]
    try:
        timeline = json.loads((trial_dir / 'timeline.json').read_text())
        events = json.loads((trial_dir / 'events.json').read_text())
        t, pose, vel, workers = load_truth(trial_dir / 'truth.csv', len(wcfg))
        if not isinstance(events, list) or any(
                not isinstance(event, dict) or not isinstance(event.get('type'), str)
                or type(event.get('t')) not in (int, float) or not math.isfinite(event['t'])
                for event in events):
            raise ValueError('events.json must contain typed events with finite timestamps')
        if not isinstance(timeline, dict) or not isinstance(timeline.get('phases'), list):
            raise ValueError('timeline.json must contain a phases array')
        previous_start = -math.inf
        for phase in timeline['phases']:
            if not isinstance(phase, dict) or not isinstance(phase.get('phase'), str) or type(phase.get('scored')) is not bool:
                raise ValueError('timeline.json contains a malformed phase')
            start = phase.get('start_t')
            end = phase.get('end_t')
            if type(start) not in (int, float) or not math.isfinite(start) or start < previous_start:
                raise ValueError('timeline.json contains invalid phase timestamps')
            if end is not None and (type(end) not in (int, float) or not math.isfinite(end) or end < start):
                raise ValueError('timeline.json contains an invalid phase end')
            previous_start = start
        if np.any(np.diff(t) <= 0):
            raise ValueError('truth.csv timestamps must increase')
    except (FileNotFoundError, ValueError) as error:
        if trusted:
            raise RuntimeError(f'trusted trial recording invalid: {trial_dir}: {error}') from error
        return {'status': 'invalid', 'reason': f'{type(error).__name__}: {error}',
                'checks': [{'id': c, 'pass': False, 'weight': w, 'detail': 'trial outputs missing'}
                           for c, w in mission_checks(mission).items()], 'score': 0.0}
    checks = []
    scored = [p for p in timeline['phases'] if p['scored']]
    for n, ph in enumerate(timeline['phases']):
        name = ph.get('name', ph['phase'])
        if not ph['scored'] or name not in msgs:
            continue
        msg = msgs[name]
        if ph['end_t'] is not None:
            if msg['phase'] == 'convoy':
                checks += convoy_checks(name, ph, msg, t, pose, vel, req)
            else:
                targets = msg['stations'] if msg['phase'] == 'disperse' else msg['slots']
                checks.append(targets_check(name, ph, targets, t, pose, vel, req))
        if include_settling:
            following = timeline['phases'][n + 1: n + 2]
            safety_end = following[0]['start_t'] if following else max([float(t[-1])] + [event['t'] for event in events])
            checks.append(safety(name, t, pose, workers, radii, events, ph['start_t'], safety_end,
                                 req, n == 0, include_end=not following))
        elif ph['end_t'] is not None:
            checks.append(safety(name, t, pose, workers, radii, events, ph['start_t'], ph['end_t'], req, n == 0))
    ran = [p.get('name', p['phase']) for p in scored]
    expected = mission_checks(mission, set(ran))
    done = {c['id'] for c in checks}
    for cid in expected:
        if cid not in done:
            checks.append({'id': cid, 'pass': False, 'detail': 'phase did not finish'})
    order = list(expected)
    checks.sort(key=lambda c: order.index(c['id']) if c['id'] in order else len(order))
    for c in checks:
        c['weight'] = expected.get(c['id'], 0.0)
    w = sum(c['weight'] for c in checks)
    frac = sum(c['weight'] * c['pass'] for c in checks) / w if w else 0.0
    return {'status': 'valid', 'mission': mission['id'], 'phases': ran, 'checks': checks,
            'passed': sum(1 for c in checks if c['pass']), 'total': len(checks),
            'weighted_fraction': round(frac, 4), 'all_passed': bool(checks) and all(c['pass'] for c in checks),
            'collisions': len([e for e in events if e.get('type') == 'collision'])}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('mission')
    ap.add_argument('trial_dir')
    ap.add_argument('--json')
    a = ap.parse_args(argv)
    res = score(json.loads(Path(a.mission).read_text()), a.trial_dir)
    text = json.dumps(res, indent=1, default=float)
    if a.json:
        Path(a.json).write_text(text + '\n')
    for c in res['checks']:
        print(f"{'PASS' if c['pass'] else 'FAIL'} {c['id']:17s} {c['detail']}")
    print(f"weighted fraction {res.get('weighted_fraction', 0):.3f}, all passed: {res.get('all_passed')}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
