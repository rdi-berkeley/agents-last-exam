#!/usr/bin/env python3
"""Generate config/cell.srdf and config/joint_limits.yaml from the expanded cell URDF.
    gen_moveit_config.py <cell.urdf> <config_dir>
SRDF: groups ur_manipulator (ur_base_link -> ur_tool0), fr3_arm (fr3_link0 -> fr3_hand_tcp), fr3_hand, both_arms;
collision exemptions only for geometrically adjacent links of the same arm (parent/child after collapsing links without
collision geometry), so every UR-FR3 pair and every non-adjacent pair of one arm is checked.
joint_limits.yaml: URDF velocity limits, acceleration limits for time parameterization."""
import sys
import xml.etree.ElementTree as ET

urdf, cfg = sys.argv[1], sys.argv[2]
r = ET.parse(urdf).getroot()
hasgeom = {l.get('name'): bool(l.findall('collision')) for l in r.findall('link')}
parent = {j.find('child').get('link'): j.find('parent').get('link') for j in r.findall('joint')}


def geo_parent(l):
    p = parent.get(l)
    while p is not None and not hasgeom.get(p, False):
        p = parent.get(p)
    return p


pairs = set()
for l, g in hasgeom.items():
    if g:
        p = geo_parent(l)
        if p is not None and p != 'world':
            pairs.add(tuple(sorted((l, p))))
# the two fingers of the hand are always next to each other at 0.035 m opening
pairs.add(('fr3_leftfinger', 'fr3_rightfinger'))
UR = ['ur_shoulder_pan_joint', 'ur_shoulder_lift_joint', 'ur_elbow_joint', 'ur_wrist_1_joint', 'ur_wrist_2_joint', 'ur_wrist_3_joint']
FR = [f'fr3_joint{i}' for i in range(1, 8)]
s = ['<?xml version="1.0"?>', '<robot name="ale_cell">',
     '  <group name="ur_manipulator"><chain base_link="ur_base_link" tip_link="ur_tool0"/></group>',
     '  <group name="fr3_arm"><chain base_link="fr3_link0" tip_link="fr3_hand_tcp"/></group>',
     '  <group name="fr3_hand"><link name="fr3_hand"/><link name="fr3_leftfinger"/><link name="fr3_rightfinger"/>'
     '<joint name="fr3_finger_joint1"/><passive_joint name="fr3_finger_joint2"/></group>',
     '  <group name="both_arms"><group name="ur_manipulator"/><group name="fr3_arm"/></group>',
     '  <group_state name="home" group="both_arms">'
     + ''.join(f'<joint name="{j}" value="{v}"/>' for j, v in zip(UR + FR, [0, -1.5708, 1.5708, -1.5708, -1.5708, 0,
                                                                            0, -0.785, 0, -2.356, 0, 1.571, 0.785]))
     + '</group_state>',
     '  <end_effector name="fr3_hand_ee" parent_link="fr3_link8" group="fr3_hand" parent_group="fr3_arm"/>',
     '  <passive_joint name="fr3_finger_joint2"/>']
for a, b in sorted(pairs):
    s.append(f'  <disable_collisions link1="{a}" link2="{b}" reason="Adjacent"/>')
s.append('</robot>')
open(f'{cfg}/cell.srdf', 'w').write('\n'.join(s) + '\n')
lim = ['joint_limits:']
for j in r.findall('joint'):
    if j.get('type') in ('revolute', 'continuous', 'prismatic') and j.find('limit') is not None:
        v = float(j.find('limit').get('velocity'))
        lim += [f'  {j.get("name")}:', '    has_velocity_limits: true', f'    max_velocity: {v}',
                '    has_acceleration_limits: true', f'    max_acceleration: {5.0 if j.get("type") != "prismatic" else 1.0}']
open(f'{cfg}/joint_limits.yaml', 'w').write('\n'.join(lim) + '\n')
print(f'{len(pairs)} adjacent pairs disabled; srdf + joint_limits written')
