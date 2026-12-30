import json
import os
from pathlib import Path
import sys

import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import CameraInfo
from nav_msgs.msg import Odometry


class Monitor(Node):
    def __init__(self, destination):
        super().__init__('survey_episode_clock')
        self.destination = destination
        self.state = {'time_ns': 0, 'camera_messages': 0, 'odom_messages': 0}
        self.create_subscription(Clock, '/clock', self.clock, qos_profile_sensor_data)
        self.create_subscription(CameraInfo, '/camera/camera_info', self.camera, qos_profile_sensor_data)
        self.create_subscription(Odometry, '/odom', self.odometry, qos_profile_sensor_data)
        self.create_timer(0.25, self.flush)

    def clock(self, message):
        self.state['time_ns'] = message.clock.sec * 1_000_000_000 + message.clock.nanosec

    def camera(self, message):
        self.state['camera_messages'] += 1

    def odometry(self, message):
        self.state['odom_messages'] += 1

    def flush(self):
        temporary = self.destination.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.state))
        os.replace(temporary, self.destination)


def main():
    destination = Path(sys.argv[1])
    rclpy.init(args=[])
    monitor = Monitor(destination)
    try:
        rclpy.spin(monitor)
    except KeyboardInterrupt:
        pass
    finally:
        monitor.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
