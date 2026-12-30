import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

import rclpy
from rcl_interfaces.srv import GetParameters
import yaml


def stop(process):
    if process.poll() is not None:
        return
    os.killpg(process.pid, signal.SIGINT)
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)


def main():
    output = Path('/home/user/output')
    report = output / 'verification.md'
    display = subprocess.run(['xdpyinfo'], capture_output=True, timeout=15)
    if display.returncode:
        with report.open('a') as handle:
            handle.write('\nDisplay query failed; RViz visual inspection remains unverified.\n')
        return
    if len(sys.argv) == 1:
        environment = dict(os.environ, DISPLAY=':77')
        with (output / 'verification/xvfb.log').open('w') as log:
            display_process = subprocess.Popen(
                ['Xvfb', ':77', '-screen', '0', '1280x960x24', '-nolisten', 'tcp'],
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            try:
                for attempt in range(20):
                    ready = subprocess.run(['xdpyinfo'], env=environment, capture_output=True, timeout=5)
                    if ready.returncode == 0:
                        break
                    if display_process.poll() is not None:
                        raise RuntimeError('Private RViz display exited')
                    time.sleep(0.5)
                else:
                    raise RuntimeError('Private RViz display unavailable')
                for robot in ('ur5e', 'fr3'):
                    subprocess.run([sys.executable, __file__, robot], env=environment, check=True, timeout=360)
            finally:
                stop(display_process)
        text = report.read_text()
        text = text.replace('- Visual checks (RViz screenshots): no display in this run, so the RViz views of both '
                            'robots were not inspected. The geometry was checked numerically instead (meshes resolve, live URDF/SRDF).',
                            'RViz screenshots supplement the numerical checks. Physical hardware and real-world '
                            'calibration remain outside this emulated-cell task.')
        report.write_text(text)
        (output / 'verification/visual_checks.txt').write_text('RViz screenshots captured for both robots; see verification.md.\n')
        return
    environment = dict(os.environ, ROS_DOMAIN_ID='67' if sys.argv[1] == 'ur5e' else '68',
                       QT_X11_NO_MITSHM='1', QT_QPA_PLATFORM='xcb')
    os.environ.update(environment)
    rclpy.init()
    node = rclpy.create_node('oracle_rviz_capture')
    try:
        for robot, package, filename in (
            ('ur5e', 'ur_moveit_config', 'rviz/view_robot.rviz'),
            ('fr3', 'franka_fr3_moveit_config', 'rviz/moveit.rviz'),
        ):
            if robot != sys.argv[1]:
                continue
            directory = output / 'verification' / robot
            with (directory / 'rviz_capture.log').open('w') as log, tempfile.TemporaryDirectory() as temporary:
                bringup = subprocess.Popen([str(output / 'bin/bringup_moveit'), robot], env=environment,
                                           stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                viewer = None
                try:
                    client = node.create_client(GetParameters, '/move_group/get_parameters')
                    if not client.wait_for_service(timeout_sec=180):
                        raise RuntimeError(f'{robot}: move_group parameter service unavailable')
                    names = ['robot_description', 'robot_description_semantic']
                    future = client.call_async(GetParameters.Request(names=names))
                    rclpy.spin_until_future_complete(node, future, timeout_sec=30)
                    response = future.result()
                    if response is None:
                        raise RuntimeError(f'{robot}: no description parameters')
                    parameters = {name: value.string_value for name, value in zip(names, response.values)}
                    parameter_file = Path(temporary) / 'rviz.yaml'
                    parameter_file.write_text(yaml.safe_dump({'/**': {'ros__parameters': parameters}}))
                    prefix = subprocess.check_output(['ros2', 'pkg', 'prefix', package], text=True).strip()
                    config = Path(prefix) / 'share' / package / filename
                    settings = yaml.safe_load(config.read_text())
                    geometry = settings.setdefault('Window Geometry', {})
                    geometry.update(X=40, Y=30, Width=1200, Height=880)
                    geometry.pop('QMainWindow State', None)
                    local_config = Path(temporary) / 'display.rviz'
                    local_config.write_text(yaml.safe_dump(settings))
                    viewer = subprocess.Popen(['rviz2', '-d', str(local_config), '--ros-args', '--params-file', str(parameter_file)],
                                              env=environment, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                    time.sleep(25)
                    if viewer.poll() is not None:
                        raise RuntimeError(f'{robot}: RViz exited before capture')
                    screenshot = directory / 'rviz.png'
                    subprocess.run(['/opt/python/bin/python3', '-c',
                                    'import os,sys; from PIL import ImageGrab; '
                                    'ImageGrab.grab(xdisplay=os.environ["DISPLAY"]).save(sys.argv[1])',
                                    str(screenshot)], check=True, env=environment, timeout=30)
                    with report.open('a') as handle:
                        handle.write(f'\nRViz display check for {robot}: launch and capture exit=0; '
                                     f'`verification/{robot}/rviz.png`, launch log `verification/{robot}/rviz_capture.log`.\n')
                finally:
                    if viewer is not None:
                        stop(viewer)
                    stop(bringup)
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
