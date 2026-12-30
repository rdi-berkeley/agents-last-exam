"""Task scene file (schema ale.scene/1, JSON) -> the project's internal scene spec (ale_rmp.scene/1), adding the
per-robot allowed-collision configuration (config/acm.json), which is not part of the task scene format.

The internal loaders (rmp_plan.mujoco_scene, ros/moveit_backend.py) then build the MuJoCo and MoveIt scenes from it.
"""
import copy
import json
import os

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ACM = {
    'allowed_contact_pairs': [
        {'a': 'floor', 'b': 'base_link_inertia', 'robots': ['ur5e'],
         'reason': 'the UR5e base is mounted on the floor (both static; MuJoCo never collides static-static pairs)'},
        {'a': 'floor', 'b': 'fr3_link0', 'robots': ['fr3'],
         'reason': 'the FR3 base is mounted on the floor (both static; MuJoCo never collides static-static pairs)'}],
    'revoked_exemptions': [
        {'a': 'fr3_link2', 'b': 'fr3_link6', 'robots': ['fr3'],
         'reason': 'SRDF marks this pair "Never", but MoveIt (FCL, true meshes) finds contact in 18 of 20 sampled '
                   'configurations with the exemption disabled: a real self-collision (results/acm_review_fr3.json)'}],
}


def load_acm(path=None):
    p = path or os.path.join(HERE, '..', 'config', 'acm.json')
    return json.load(open(p)) if os.path.exists(p) else DEFAULT_ACM


def to_internal(scene, acm=None):
    acm = acm or DEFAULT_ACM
    if scene.get('schema') != 'ale.scene/1':
        raise ValueError(f"scene schema {scene.get('schema')!r}, expected 'ale.scene/1'")
    s = copy.deepcopy(scene)
    s['schema'] = 'ale_rmp.scene/1'
    s['conventions'] = dict(s['conventions'], note='converted from the task scene format (ale.scene/1)')
    for rid, r in s['robots'].items():
        r.setdefault('planning_frame', r['root_link'])
    t = s['tools']
    t['ur5e'].setdefault('gripper_links', [])
    t['fr3'].setdefault('gripper_links', list(t['fr3'].get('links', [])))
    s['collision'] = {
        'obstacle_margin': float(scene['collision']['obstacle_margin']), 'self_collision_margin': 0.0,
        'margin_semantics': 'every obstacle is inflated by obstacle_margin in both environments (box: +margin per half '
                            'extent; cylinder: radius + margin, half length + margin); the robot is not inflated',
        'allowed_contact_pairs': acm['allowed_contact_pairs'],
        'self_collision_exemptions': 'SRDF disable_collisions (MoveIt ACM) minus revoked_exemptions; the tool is '
                                     'exempt only against its touch_links',
        'revoked_exemptions': acm['revoked_exemptions']}
    return s


def convert_file(scene_json, out_yaml, acm=None):
    s = to_internal(json.load(open(scene_json)), acm)
    os.makedirs(os.path.dirname(os.path.abspath(out_yaml)), exist_ok=True)
    with open(out_yaml, 'w') as f:
        yaml.safe_dump(s, f, sort_keys=False)
    return out_yaml
