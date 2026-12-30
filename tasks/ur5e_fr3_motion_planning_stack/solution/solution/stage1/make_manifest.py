#!/usr/bin/env python3
"""Write OUT/environment_manifest.json (schema ale.stage1.environment_manifest/1) from live queries only: dpkg for apt
versions, `ros2 pkg prefix` (ament index) for package locations, package.xml for workspace versions, git for commits,
and the live move_group checks (verification/<robot>/moveit_check.json, written by scripts/verify_moveit.py).
Run with the system python3 after `source OUT/setup_env.sh`."""
import json
import os
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET

OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), '..'))
WS = os.path.join(OUT, 'ws')


def sh(cmd, cwd=None):
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, cwd=cwd)
    return r.stdout.strip() if r.returncode == 0 else None


def dpkg(names):
    out = {}
    for n in names:
        v = sh(f"dpkg-query -W -f='${{Status}}\\t${{Version}}' {n} 2>/dev/null")
        if v and v.startswith('install ok installed'):
            out[n] = v.split('\t')[1]
    return out


osr = dict(l.strip().split('=', 1) for l in open('/etc/os-release') if '=' in l)
osr = {k: v.strip('"') for k, v in osr.items()}
ROS = ['ros-humble-ros-base', 'ros-humble-rclcpp', 'ros-humble-rclpy', 'ros-humble-ros2cli', 'ros-humble-rviz2',
       'ros-humble-xacro', 'ros-humble-robot-state-publisher', 'ros-humble-joint-state-publisher',
       'ros-humble-rmw-fastrtps-cpp', 'ros-humble-ros2-control', 'ros-humble-controller-manager',
       'ros-humble-ros2-controllers', 'ros-humble-joint-trajectory-controller', 'ros-humble-joint-state-broadcaster',
       'python3-colcon-common-extensions', 'python3-colcon-core', 'python3-rosdep', 'python3-vcstool']
MOVEIT = ['ros-humble-moveit', 'ros-humble-moveit-core', 'ros-humble-moveit-ros-move-group',
          'ros-humble-moveit-planners-ompl', 'ros-humble-moveit-kinematics', 'ros-humble-moveit-ros-visualization',
          'ros-humble-moveit-simple-controller-manager', 'ros-humble-moveit-configs-utils', 'ros-humble-moveit-msgs']
PKGS = ['ur_description', 'ur_moveit_config', 'ur_robot_driver', 'ur_controllers', 'ur_client_library', 'ur_msgs',
        'ur_dashboard_msgs', 'franka_description', 'franka_fr3_moveit_config', 'franka_bringup', 'franka_hardware',
        'franka_msgs', 'franka_gripper', 'franka_robot_state_broadcaster', 'franka_semantic_components',
        'franka_example_controllers', 'libfranka']

repos = []
src = os.path.join(WS, 'src')
for d in sorted(os.listdir(src)):
    p = os.path.join(src, d)
    if os.path.isdir(os.path.join(p, '.git')) or os.path.isfile(os.path.join(p, '.git')):
        repos.append({'name': d, 'url': sh('git config --get remote.upstream.url', p) or sh('git config --get remote.origin.url', p),
                      'mirror': sh('git config --get remote.origin.url', p), 'commit': sh('git rev-parse HEAD', p),
                      'tag': sh('git describe --tags --exact-match', p), 'path': p,
                      'dirty': bool(sh('git status --porcelain --ignore-submodules=none', p))})
        sub = os.path.join(p, 'common')
        if os.path.exists(os.path.join(sub, '.git')):
            repos.append({'name': f'{d}/common', 'url': sh('git config --get remote.upstream.url', sub) or sh('git config --get remote.origin.url', sub),
                          'mirror': sh('git config --get remote.origin.url', sub), 'commit': sh('git rev-parse HEAD', sub),
                          'tag': None, 'path': sub, 'dirty': bool(sh('git status --porcelain', sub))})

robot_packages = []
for name in PKGS:
    prefix = sh(f'ros2 pkg prefix {name}')
    if not prefix:
        continue
    if prefix == '/opt/ros/humble':
        deb = 'ros-humble-' + name.replace('_', '-')
        robot_packages.append({'name': name, 'version': dpkg([deb]).get(deb, '?'), 'source': 'apt', 'deb': deb,
                               'repository': None, 'prefix': prefix})
    else:
        px = os.path.join(prefix, 'share', name, 'package.xml')
        ver = ET.parse(px).getroot().findtext('version') if os.path.exists(px) else '?'
        repo = next((r['name'] for r in repos if os.path.exists(os.path.join(r['path'], 'package.xml')) and r['name'] == name), None)
        if repo is None:
            repo = next((r['name'] for r in repos if sh(f'git -C {r["path"]} ls-files --error-unmatch {name}/package.xml') is not None), None)
        robot_packages.append({'name': name, 'version': ver, 'source': 'workspace', 'deb': None, 'repository': repo,
                               'prefix': prefix})

robots = {}
for rid, dof in (('ur5e', 6), ('fr3', 7)):
    mc = json.load(open(os.path.join(OUT, 'verification', rid, 'moveit_check.json')))
    assert mc.get('all_pass'), f'{rid}: live MoveIt check did not pass'
    arm = mc['arm_joints']
    assert len(arm) == dof
    lim = {}
    for j in arm:
        L = mc['joint_limits'][j]
        lo, hi = L['moveit_position_bounds']
        lim[j] = {'lower': lo, 'upper': hi, 'velocity': L['urdf']['velocity'], 'effort': L['urdf']['effort'],
                  'urdf_lower': L['urdf'].get('lower'), 'urdf_upper': L['urdf'].get('upper')}
    urdf = ET.parse(os.path.join(OUT, 'verification', rid, 'live_robot_description.urdf')).getroot()
    grip = [j.get('name') for j in urdf.findall('joint') if 'finger' in j.get('name') and j.get('type') != 'fixed']
    srdf = ET.parse(os.path.join(OUT, 'verification', rid, 'live_robot_description_semantic.srdf')).getroot()
    chain = next((c for g in srdf.findall('group') if g.get('name') == mc['group'] for c in g.findall('chain')), None)
    robots[rid] = {
        'planning_group': mc['group'], 'base_frame': chain.get('base_link') if chain is not None else None,
        'ee_frame': mc['ee_frame'], 'arm_joints': arm, 'gripper_joints': grip, 'joint_limits': lim,
        'description_source': {'ur5e': 'ur_description urdf/ur.urdf.xacro ur_type:=ur5e (args of ur_moveit_config '
                                        'ur_moveit.launch.py) + ur_moveit_config srdf/ur.srdf.xacro',
                               'fr3': 'franka_bringup urdf/franka_arm.urdf.xacro robot_type:=fr3 hand:=true '
                                      'use_fake_hardware:=true (franka_fr3_moveit_config moveit.launch.py) + '
                                      'franka_description robots/fr3/fr3.srdf.xacro'}[rid],
        'launch_command': f'{OUT}/bin/bringup_moveit {rid}',
        'kinematics_solver': mc.get('kinematics_solver'),
    }

built = sorted(d for d in os.listdir(os.path.join(WS, 'install')) if os.path.isdir(os.path.join(WS, 'install', d)))
man = {
    'schema': 'ale.stage1.environment_manifest/1',
    'os': {'pretty_name': osr.get('PRETTY_NAME'), 'version_id': osr.get('VERSION_ID'), 'codename': osr.get('VERSION_CODENAME'),
           'arch': platform.machine(), 'kernel': platform.release()},
    'ros': {'distro': os.environ.get('ROS_DISTRO'), 'apt_versions': dpkg(ROS),
            'rmw_implementation': os.environ.get('RMW_IMPLEMENTATION', 'rmw_fastrtps_cpp (default)')},
    'moveit': {'apt_versions': dpkg(MOVEIT)},
    'robot_packages': robot_packages,
    'source_repositories': repos,
    'workspace': {'path': WS, 'packages_built': built, 'underlay': '/opt/ros/humble'},
    'robots': robots,
    'offline_apt_source': sh('cat /etc/apt/sources.list.d/ale-offline.list'),
}
json.dump(man, open(os.path.join(OUT, 'environment_manifest.json'), 'w'), indent=1)
print(f"manifest: {len(robot_packages)} robot packages, {len(repos)} repositories -> {OUT}/environment_manifest.json")
