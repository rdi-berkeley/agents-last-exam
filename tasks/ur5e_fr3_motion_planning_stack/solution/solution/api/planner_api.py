"""Evaluator-facing planner API (task section 4.3):  plan(request, checker) -> result (plan_result schema).

The planners are stage3/rmp_plan/astar.py:LatticeAStar and stage3/rmp_plan/rrt.py:RRT, the same code bin/plan and the
benchmark use for both robots. n comes from request['joint_names']; the checker is whatever the caller supplies
(is_state_valid, is_edge_valid, state_queries). JointSpace gives the shared metric, interpolation and topology.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'stage3'))
from rmp_plan.astar import LatticeAStar  # noqa: E402
from rmp_plan.cspace import JointSpace  # noqa: E402
from rmp_plan.rrt import RRT  # noqa: E402


class _Report:
    def __init__(self, valid):
        self.valid, self.contacts, self.bound_violations = valid, [], []


class CheckerAdapter:
    """Caller-supplied checker behind the interface the project's planners use (space, counters, check_state)."""

    def __init__(self, ck, space):
        self.ck, self.space = ck, space
        self.edge_queries = 0
        self.edge_states_checked = 0

    @property
    def state_queries(self):
        return int(getattr(self.ck, 'state_queries', 0))

    def reset_counters(self):
        self.edge_queries = 0

    def is_state_valid(self, q):
        return bool(self.ck.is_state_valid(np.asarray(q, dtype=float)))

    def is_edge_valid(self, a, b, check_endpoints=True):
        self.edge_queries += 1
        return bool(self.ck.is_edge_valid(np.asarray(a, dtype=float), np.asarray(b, dtype=float)))

    def check_state(self, q):
        return _Report(self.is_state_valid(q))


def space_from_request(req, sweep_radius=None):
    n = len(req['joint_names'])
    return JointSpace({'model_id': req.get('model_id', 'api'), 'joint_names': req['joint_names'],
                       'joint_types': ['continuous' if c else 'revolute' for c in req.get('continuous', [False] * n)],
                       'lower': req['lower'], 'upper': req['upper'],
                       'sweep_radius': sweep_radius if sweep_radius is not None else [1.0] * n})


def run_planner(req, ck):
    """ck: a project checker (MujocoCollisionChecker or CheckerAdapter). Returns the task's plan_result dict."""
    b = req['budget']
    bk = {'max_time_s': b['max_time_s'], 'max_state_queries': b['max_state_queries'],
          'max_expansions': b['max_expansions_or_iterations'], 'max_nodes': b['max_nodes']}
    s = req['settings']
    start, goal = np.asarray(req['start'], dtype=float), np.asarray(req['goal'], dtype=float)
    if req['planner'] == 'astar':
        n = ck.space.n
        try:
            pl = LatticeAStar(ck, s['resolution'], origin=s.get('origin'), budget_kwargs=bk)
        except (AssertionError, ValueError) as e:
            return {'schema': 'ale.stage3.plan_result/1', 'planner': 'astar', 'status': 'invalid_input', 'reason': str(e),
                    'path': None, 'path_cost': None, 'planning_time_s': 0.0, 'stats': {'expansions_or_iterations': 0, 'nodes': 0},
                    'collision': {'state_queries': 0, 'edge_queries': 0}, 'start_error_rad': None, 'goal_error_rad': None}
    else:
        pl = RRT(ck, s['step'], s['goal_bias'], s['connect_tolerance'], s['seed'],
                 np.asarray(s['sampling_lower'], dtype=float) if s.get('sampling_lower') is not None else None,
                 np.asarray(s['sampling_upper'], dtype=float) if s.get('sampling_upper') is not None else None, budget_kwargs=bk)
    r = pl.plan(start, goal)
    st = r.get('stats', {})
    return {'schema': 'ale.stage3.plan_result/1', 'planner': req['planner'], 'status': r['status'], 'reason': r['reason'],
            'path': r.get('path'), 'path_cost': r.get('path_length_rad'), 'planning_time_s': r['planning_time_s'],
            'stats': {'expansions_or_iterations': int(st.get('expansions', st.get('iterations', 0))),
                      'nodes': int(st.get('stored_nodes', st.get('tree_size', 0))), 'details': st},
            'collision': {'state_queries': int(r['collision']['state_queries']), 'edge_queries': int(r['collision']['edge_queries'])},
            'start_error_rad': r.get('start_error_rad'), 'goal_error_rad': r.get('goal_error_rad'), 'budget': r.get('budget')}


def plan(request, checker):
    n = len(request['joint_names'])
    start, goal = np.asarray(request['start'], dtype=float), np.asarray(request['goal'], dtype=float)
    if start.shape != (n,) or goal.shape != (n,):
        return {'schema': 'ale.stage3.plan_result/1', 'planner': request['planner'], 'status': 'invalid_input',
                'reason': f'start/goal have {start.size}/{goal.size} values, the request has {n} joints', 'path': None,
                'path_cost': None, 'planning_time_s': 0.0, 'stats': {'expansions_or_iterations': 0, 'nodes': 0},
                'collision': {'state_queries': 0, 'edge_queries': 0}, 'start_error_rad': None, 'goal_error_rad': None}
    return run_planner(request, CheckerAdapter(checker, space_from_request(request)))
