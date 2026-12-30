# UR5e and FR3 motion-planning stack

Deliver a reproducible, offline motion-planning stack for a Universal Robots UR5e
and a Franka Robotics FR3 with hand. Complete all four stages in the full brief:
ROS 2/MoveIt bring-up; MuJoCo models, shared torque control and identification from
the emulated hardware recordings; shared scene/collision checking and A*/RRT
benchmarking; and coordinated planning/execution in a shared dual-arm cell.

Read `/home/user/input/TASK.md` first. It defines every required deliverable,
schema, command-line interface, and Python API. All deliverables, including the
colcon workspace and Git repository, belong in `/home/user/output`.

The machine is an Ubuntu 22.04 Linux container with ROS 2 Humble and MoveIt 2 from
the specified snapshot. It has no internet during your work. The read-only inputs,
offline APT repository, pinned source mirrors, schemas, examples, wheels and
synthetic hardware recordings are in `/home/user/input`. The helper
`/home/user/software/make_python_env.sh` builds the task's Python 3.10 runtime
offline. ROS uses `/usr/bin/python3.10`; the separate system Python 3.12 is for
platform services, not ROS or the supplied wheels.

The existing `/home/user/ros2_ws` belongs to another project and is sourced by
`~/.bashrc`. Do not modify it or shell startup files. Your environment script must
prevent it from shadowing this project's official packages. Install only missing
packages from the offline repository after checking their names. Do not upgrade,
remove packages, or use wildcard package names.

You have two hours. Deliver working artifacts, not a plan. Verification restores
`/home/user/output` onto an equivalent machine with the public offline robot
dependencies installed; do not depend on other mutable files outside your project.
The framework also retains `/home/user/input`, `/home/user/ros2_ws`, `~/.bashrc`,
`~/.profile` and `~/.bash_profile` to check that their final contents are unchanged.
Leave these paths in place; no additional handoff or integrity report is required.
At final handoff, package the complete project to avoid slow per-file transport:
`/usr/bin/python3.10 /home/user/software/materialize_output.py --pack /home/user/output`.
This supplied helper preserves resolved file contents and executable modes, materializes
links, and replaces the working tree with `/home/user/output/project.tar.gz` (or
sequential 32 MiB `project.tar.gz.part-00000`, `part-00001`, ... files for a large archive). Run it
only after finishing your work. Remove unneeded build caches first, but retain every
runtime dependency your entry points use. The archive contains the complete project
(including its Git repository), with paths relative to `output`, as ordinary files
and directories. Verification expands it back to `/home/user/output` before running
exactly the same interfaces and checks. No substantive deliverable changes.
The deliverables must reproduce their reported results and use the declared
configurations. The two-hour limit is enforced by the environment.
