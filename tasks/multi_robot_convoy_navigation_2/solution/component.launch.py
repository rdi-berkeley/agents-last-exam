from pathlib import Path

import yaml
from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import ComposableNodeContainer, Node
from launch_ros.descriptions import ComposableNode

ROBOTS = ['tb3_0', 'tb3_1', 'tb3_2', 'tb3_3']


def setup(context):
    share = Path(get_package_share_directory('mbot'))
    use_sim_time = LaunchConfiguration('use_sim_time').perform(context).lower() in ('true', '1')
    map_yaml = LaunchConfiguration('map').perform(context)
    template = (share / 'param/amcl.yaml').read_text()
    components = []
    for robot in ROBOTS:
        parameters = yaml.safe_load(template.replace('ROBOT', robot))['amcl']['ros__parameters']
        parameters['use_sim_time'] = use_sim_time
        components.append(ComposableNode(package='nav2_amcl', plugin='nav2_amcl::AmclNode', name='amcl',
                                        namespace=robot, parameters=[parameters]))
    return [
        ComposableNodeContainer(package='rclcpp_components', executable='component_container',
                                name='fleet_localization', namespace='', output='screen',
                                composable_node_descriptions=components),
        Node(package='mbot', executable='fleet_mission.py', name='fleet_mission', output='screen',
             parameters=[{'robots': ROBOTS, 'use_sim_time': use_sim_time, 'map_yaml': map_yaml}]),
    ]


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('map', description='Full path to the site map yaml'),
        DeclareLaunchArgument('use_sim_time', default_value='true'),
        OpaqueFunction(function=setup),
    ])
