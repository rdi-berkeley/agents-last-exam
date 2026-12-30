#!/usr/bin/env python3
"""Let the ONE shared controller also take explicit per-joint gains (the task's controller-config format), so the
evaluator-facing API and the project's own runner use the identical class. Idempotent."""
import sys
p = sys.argv[1]
t = open(p).read()
old = '''        wn = np.broadcast_to(np.asarray(c['natural_frequency'], dtype=float), (n,)).copy()
        zeta = np.broadcast_to(np.asarray(c['damping_ratio'], dtype=float), (n,)).copy()
        self.adapter = adapter
        self.n = n
        self.control_period = float(c['control_period'])
        self.Kp = wn**2
        self.Kd = 2.0 * zeta * wn
        self.Ki = float(c.get('integral_factor', 0.0)) * wn**3
        self.z_limit = float(c.get('integral_limit', np.inf))'''
new = '''        self.adapter = adapter
        self.n = n
        self.control_period = float(c['control_period'])
        if 'kp' in c:       # explicit per-joint gains (task format: config/<id>.controller.json, unseen models)
            vec = lambda k, d=0.0: np.broadcast_to(np.asarray(c.get(k, d), dtype=float), (n,)).copy()
            self.Kp, self.Kd, self.Ki = vec('kp'), vec('kd'), vec('ki')
            self.z_limit = vec('integral_limit', np.inf)
        else:               # natural frequency / damping ratio form (config/<id>.yaml)
            wn = np.broadcast_to(np.asarray(c['natural_frequency'], dtype=float), (n,)).copy()
            zeta = np.broadcast_to(np.asarray(c['damping_ratio'], dtype=float), (n,)).copy()
            self.Kp = wn**2
            self.Kd = 2.0 * zeta * wn
            self.Ki = float(c.get('integral_factor', 0.0)) * wn**3
            self.z_limit = float(c.get('integral_limit', np.inf))'''
if new not in t:
    assert old in t, 'controller.py changed'
    t = t.replace(old, new)
    open(p, 'w').write(t)
print('controller.py: explicit-gain constructor available')
