from pathlib import Path
import shutil
import sys


def replace_once(text, original, replacement):
    if text.count(original) != 1:
        raise ValueError('Candidate source does not have the expected unique integration point.')
    return text.replace(original, replacement, 1)


def prepare(workspace, helper):
    package = Path(workspace) / 'src/ale_reference'
    mapping_path = package / 'ale_reference/mapping.py'
    config_path = package / 'config/mission.yaml'
    mission_path = package / 'ale_reference/mission.py'
    navigation_path = package / 'config/nav2.yaml'
    graph_config_path = package / 'config/rtabmap.yaml'
    docking_path = package / 'ale_reference/docking.py'
    radio_path = package / 'ale_reference/radio_survey.py'
    mapping = replace_once(
        mapping_path.read_text(), 'import numpy as np\n',
        'import numpy as np\nfrom .observed_occupancy import observed_occupancy\n'
        'from .radio_regression import fit_radio_ensemble, predict_radio_ensemble\n')
    mapping = replace_once(
        mapping, '    write_occupancy(output_dir, occupancy)\n',
        '    export_occupancy = observed_occupancy(occupancy, cloud_xyzrgb(cloud), initial.z)\n'
        '    write_occupancy(output_dir, export_occupancy)\n')
    config = replace_once(
        config_path.read_text(), '    observation_turn_speed_rad_s: 0.45\n',
        '    observation_turn_speed_rad_s: 1.10\n')
    config = replace_once(
        config, '    radio_sampling_s: 1.0\n',
        '    radio_sampling_s: 2.0\n')
    config = replace_once(
        config, '    completion_observation_turns: 2\n',
        '    completion_observation_turns: 1\n')
    config = replace_once(
        config, '    footprint_clearance_m: 0.25\n',
        '    footprint_clearance_m: 0.30\n')
    config = replace_once(
        config, '    nav2_inscribed_radius_m: 0.206\n',
        '    nav2_inscribed_radius_m: 0.324\n')
    mapping = replace_once(
        mapping,
        '        weights = _kriging_weights(bins, means - p0 - n * _log_distance(bins, source)[0], counts,\n'
        '                                   _dwell_noise_variance(xy, rssi, detected))\n',
        '        weights, correlation_lengths = fit_radio_ensemble(\n'
        '            bins, means - p0 - n * _log_distance(bins, source)[0], counts,\n'
        '            _dwell_noise_variance(xy, rssi, detected), SIGNAL_SCALES_DB)\n')
    mapping = replace_once(
        mapping, '_correlation(distance) @ weights',
        'predict_radio_ensemble(distance, weights, correlation_lengths)')
    mission = replace_once(
        mission_path.read_text(), 'import math\n',
        'import math\nfrom .survey_motion import commanded_turn_speed\n')
    mission = replace_once(
        mission,
        "self.turn_direction*min(self.settings['observation_turn_speed_rad_s'],\n"
        '                                                      max(0.12,0.8*remaining))',
        "self.turn_direction*commanded_turn_speed(remaining, self.settings['observation_turn_speed_rad_s'])")
    mission = replace_once(
        mission, '                                 keepout=keepout_mask(grid,keepouts)),estimates\n',
        '                                 keepout=keepout_mask(grid,keepouts),return_pose=self._staging()),estimates\n')
    mission = replace_once(
        mission, '        self.radio=RadioSurvey(RadioSurveyConfig(\n',
        '        self.radio=RadioSurvey(RadioSurveyConfig(\n'
        '            goal_clearance_m=0.70,\n'
        '            footprint_clearance_m=0.30,\n'
        '            coverage_radius_m=0.90,\n'
        '            minimum_gap_area_m2=0.10,\n'
        '            failed_goal_cooldown_s=20.0,\n')
    mission = replace_once(
        mission, '        self.explorer = FrontierExplorer(ExplorationConfig(\n',
        '        self.explorer = FrontierExplorer(ExplorationConfig(\n'
        '            failed_goal_cooldown_s=60.0,\n')
    navigation = replace_once(
        navigation_path.read_text(), '      desired_linear_vel: 0.28\n',
        '      desired_linear_vel: 0.35\n')
    navigation = replace_once(
        navigation, '      cost_scaling_dist: 1.0\n',
        '      cost_scaling_dist: 0.90\n')
    navigation = replace_once(
        navigation, '      rotate_to_heading_angular_vel: 0.65\n',
        '      rotate_to_heading_angular_vel: 1.10\n')
    navigation = replace_once(
        navigation, '      rotate_to_heading_min_angle: 0.60\n',
        '      rotate_to_heading_min_angle: 0.30\n')
    navigation = replace_once(
        navigation, '      min_lookahead_dist: 0.40\n',
        '      min_lookahead_dist: 0.30\n')
    navigation = replace_once(
        navigation, '      max_lookahead_dist: 1.20\n',
        '      max_lookahead_dist: 0.60\n')
    navigation = replace_once(
        navigation, '      lookahead_time: 1.5\n',
        '      lookahead_time: 1.0\n')
    navigation = replace_once(
        navigation, '      regulated_linear_scaling_min_radius: 0.60\n',
        '      regulated_linear_scaling_min_radius: 0.40\n')
    if navigation.count('      robot_radius: 0.18\n') != 2:
        raise ValueError('Candidate costmaps must declare both expected planning radii.')
    navigation = navigation.replace('      robot_radius: 0.18\n', '      robot_radius: 0.30\n')
    graph_config = graph_config_path.read_text()
    if graph_config.count("    Optimizer/Robust: 'true'\n") != 1:
        raise ValueError('Candidate graph optimization must retain its robust optimizer.')
    graph_config = replace_once(
        graph_config, "    RGBD/OptimizeMaxError: '3.0'\n",
        "    RGBD/OptimizeMaxError: '0.0'\n")
    docking = replace_once(docking_path.read_text(), 'import math\n',
                           'import math\nfrom .survey_motion import DockProgress\n')
    docking = replace_once(
        docking, '        self.config = config or DockingConfig()\n        self.contact_standoff_m',
        '        self.config = config or DockingConfig()\n        self._progress = DockProgress()\n'
        '        self.contact_standoff_m')
    docking = replace_once(
        docking, '    def _transition(self, state, now):\n        self._state=state;self._entered=now\n',
        '    def _transition(self, state, now):\n        self._progress.reset()\n'
        '        self._state=state;self._entered=now\n')
    docking = replace_once(
        docking, '            dx,dy,heading=self._relative(robot_pose)\n',
        '            if self._state==_State.APPROACH and self._progress.stalled(\n'
        '                    now, robot_pose.x, robot_pose.y, robot_pose.yaw):\n'
        "                return self._retry(now,'visual_approach_no_progress')\n"
        '            dx,dy,heading=self._relative(robot_pose)\n')
    radio = replace_once(radio_path.read_text(), 'import numpy as np\n',
                         'import numpy as np\nfrom .radio_route import select_cover_goal\n')
    radio = replace_once(
        radio, 'observed_antenna_xy, hazards=(), now=0.0, overhangs=None, keepout=None):\n',
        'observed_antenna_xy, hazards=(), now=0.0, overhangs=None, keepout=None, return_pose=None):\n')
    radio = replace_once(
        radio, '            selected = min((goals[index] for index in needed), key=lambda goal: goal.travel_m)\n',
        '            selected = select_cover_goal(goals, needed, grid, safe, distances, return_pose)\n')
    shutil.copyfile(helper, package / 'ale_reference/observed_occupancy.py')
    shutil.copyfile(Path(helper).with_name('survey_motion.py'), package / 'ale_reference/survey_motion.py')
    shutil.copyfile(Path(helper).with_name('radio_regression.py'), package / 'ale_reference/radio_regression.py')
    shutil.copyfile(Path(helper).with_name('radio_route.py'), package / 'ale_reference/radio_route.py')
    mapping_path.write_text(mapping)
    config_path.write_text(config)
    mission_path.write_text(mission)
    navigation_path.write_text(navigation)
    graph_config_path.write_text(graph_config)
    docking_path.write_text(docking)
    radio_path.write_text(radio)


if __name__ == '__main__':
    prepare(Path(sys.argv[1]), Path(__file__).with_name('observed_occupancy.py'))
