import argparse
from pathlib import Path
import shutil


def repair(output, solution):
    output, solution = Path(output), Path(solution)
    share = output / 'ws/install/franka_fr3_moveit_config/share/franka_fr3_moveit_config'
    config = output / 'config/fr3_mock_controllers.yaml'
    launch = output / 'launch/fr3_mock.launch.py'
    config.parent.mkdir(exist_ok=True)
    launch.parent.mkdir(exist_ok=True)
    text = (share / 'config/fr3_ros_controllers.yaml').read_text()
    if text.count('- effort') != 1:
        raise ValueError('Unexpected pinned FR3 trajectory controller configuration')
    config.write_text(text.replace('- effort', '- position'))
    text = (share / 'launch/moveit.launch.py').read_text()
    if text.count("'fr3_ros_controllers.yaml'") != 1:
        raise ValueError('Unexpected pinned FR3 launch interface')
    launch.write_text(text.replace("'fr3_ros_controllers.yaml'", repr(str(config))))
    for relative, target in (
            ('bringup_moveit', 'bin/bringup_moveit'), ('execute_test.py', 'scripts/execute_test.py'),
            ('verify_moveit.py', 'scripts/verify_moveit.py'),
            ('verify_stage1.sh', 'scripts/verify_stage1.sh'), ('write_verification_md.py', 'scripts/write_verification_md.py')):
        shutil.copy2(solution / 'stage1' / relative, output / target)
    setup = output / 'environment_setup.md'
    text = setup.read_text().split('\n## FR3 mock position execution\n')[0]
    setup.write_text(text.rstrip() + '\n\n## FR3 mock position execution\n\n'
                     'The public pinned source checkouts remain unchanged. `launch/fr3_mock.launch.py` copies the '
                     'installed official launch and selects `config/fr3_mock_controllers.yaml`. Only the arm '
                     'trajectory controller command interface changes from effort to position, which the '
                     'GenericSystem mock hardware follows. Geometry, planning configuration and state interfaces '
                     'remain those of the pinned packages. This is simulation, not a physical-hardware controller.\n\n'
                     'Reproduce all Stage 1 checks with `bash scripts/verify_stage1.sh` after sourcing '
                     '`setup_env.sh`. Both execution checks require the final joint state to reach the goal; '
                     'a successful action code alone is insufficient. See `verification/fr3/execute_test.json`.\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output')
    parser.add_argument('solution')
    args = parser.parse_args()
    repair(args.output, args.solution)
