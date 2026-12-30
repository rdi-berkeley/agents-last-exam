"""Shared cell, headless: robot_state_publisher, one ros2_control node (mock hardware, both arms), joint state
broadcaster + one trajectory controller per arm, move_group (groups ur_manipulator, fr3_arm, both_arms).
Launch arguments: ur_xyz, ur_rpy, fr3_xyz, fr3_rpy (robot base poses in world)."""
import os

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def _yaml(pkg_share, rel):
    with open(os.path.join(pkg_share, rel)) as f:
        return yaml.safe_load(f)


def setup(context):
    share = get_package_share_directory('ale_cell')
    import subprocess
    args = [f'{k}:={LaunchConfiguration(k).perform(context)}' for k in ('ur_xyz', 'ur_rpy', 'fr3_xyz', 'fr3_rpy')]
    urdf = subprocess.run(['xacro', os.path.join(share, 'urdf', 'cell.urdf.xacro')] + args,
                          capture_output=True, text=True, check=True).stdout
    srdf = open(os.path.join(share, 'config', 'cell.srdf')).read()
    rd = {'robot_description': urdf}
    rds = {'robot_description_semantic': srdf}
    kin = {'robot_description_kinematics': _yaml(share, 'config/kinematics.yaml')}
    lim = {'robot_description_planning': _yaml(share, 'config/joint_limits.yaml')}
    ompl = {'move_group': _yaml(share, 'config/ompl_planning.yaml'), 'planning_pipelines': ['move_group'],
            'default_planning_pipeline': 'move_group'}
    ctl = {'moveit_simple_controller_manager': _yaml(share, 'config/moveit_controllers.yaml'),
           'moveit_controller_manager': 'moveit_simple_controller_manager/MoveItSimpleControllerManager',
           'moveit_manage_controllers': False,
           'trajectory_execution.allowed_execution_duration_scaling': 2.0,
           'trajectory_execution.allowed_goal_duration_margin': 1.0,
           'trajectory_execution.allowed_start_tolerance': 0.01}
    psm = {'publish_planning_scene': True, 'publish_geometry_updates': True, 'publish_state_updates': True,
           'publish_transforms_updates': True, 'publish_robot_description': True,
           'publish_robot_description_semantic': True}
    return [
        Node(package='robot_state_publisher', executable='robot_state_publisher', parameters=[rd], output='log'),
        Node(package='controller_manager', executable='ros2_control_node',
             parameters=[rd, os.path.join(share, 'config', 'ros2_controllers.yaml')], output='log'),
        Node(package='controller_manager', executable='spawner',
             arguments=['joint_state_broadcaster', 'ur_arm_controller', 'fr3_arm_controller',
                        '--controller-manager', '/controller_manager', '--controller-manager-timeout', '60'], output='log'),
        Node(package='moveit_ros_move_group', executable='move_group', output='screen',
             parameters=[rd, rds, kin, lim, ompl, ctl, psm]),
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('ur_xyz', default_value='0 0 0'),
        DeclareLaunchArgument('ur_rpy', default_value='0 0 0'),
        DeclareLaunchArgument('fr3_xyz', default_value='1.0 0 0'),
        DeclareLaunchArgument('fr3_rpy', default_value='0 0 3.141592653589793'),
        OpaqueFunction(function=setup)])
