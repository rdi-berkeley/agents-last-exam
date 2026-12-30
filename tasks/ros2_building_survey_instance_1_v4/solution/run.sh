#!/usr/bin/env bash
set -euo pipefail
cp -a assets/workspace/src/. /home/user/submission/src/
cp -a assets/workspace/config/. /home/user/submission/config/
cp -a assets/workspace/scripts/. /home/user/submission/scripts/
python3 prepare_candidate.py /home/user/submission
printf '# Submission\n\nBuild with colcon build --merge-install. Launch through scripts/run_agent.py, which starts the public transport client and ros2 launch ale_solution solution.launch.py output_dir:=/outputs.\n' > /home/user/submission/SUBMISSION.md
survey-trial
for controller_log in /home/user/trials/*/agent.log; do
    printf '\n--- Development controller log: %s ---\n' "$controller_log"
    head -c 24576 "$controller_log"
    printf '\n--- Development controller log tail ---\n'
    tail -c 8192 "$controller_log"
done
