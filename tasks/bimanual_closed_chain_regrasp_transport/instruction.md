# Bimanual closed-chain regrasp transport

Implement a task-and-motion planner and a joint-torque controller for two Franka Panda arms that cooperatively transport and regrasp a rigid beam using physical friction grasps.

The task root is `/home/user/bimanual`. Read `/home/user/bimanual/input/TASK.md` and `/home/user/bimanual/input/evaluation_contract.yaml` first. They define the mission, physical limits, interfaces, plan schema, hidden-layout families, and acceptance conditions. The beam starts on the source support. Establish two grasps, carry it as a closed chain to a staging support, release it completely, regrasp with at least one hand shifted by at least 0.10 m along the beam, then deliver it to the goal support. Finish with both hands released and withdrawn, meeting the supplied pose, stability, clearance, and dwell conditions.

Submit `/home/user/bimanual/output/submission/participant.py` defining `plan(scene, initial_observation, seed, budget_s)` and `Controller` with `initialize(scene, plan, initial_observation)` and `act(observation)`, as specified in the public API. Include all supporting code and data it needs inside that submission directory. No report or claimed success flag substitutes for executable code and successful physical rollouts. Use only regular files and directories in output; the supplied submission and output size limits apply.

Work offline on Ubuntu 22.04 with 8 vCPUs, 30720 MiB RAM, and no GPU. Use `/home/user/bimanual/software/python`, which provides Python 3.10, MuJoCo 3.15.0, NumPy 2.2.6, SciPy 1.15.3, PyYAML 6.0.3, and PDDLStream commit 2c7d6f5 with built Fast Downward. The same stack executes your submission during evaluation. Public scenes, grasp libraries, simulator interfaces, starter code, and a local runner are under `input/`. You may choose any planning/control algorithm supported by this environment.

Your working-time limit is a hard 30 minutes, enforced by the environment. The 180 CPU-second planning budget per layout and all other per-run limits in §7.3 remain unchanged. Each plan is checked independently and four physical rollouts run per layout; all required layouts and rollouts must pass for certification.

In the supplied documentation, `<software>` means `/home/user/bimanual/software`, `<output>` means `/home/user/bimanual/output`, and paths such as `scenes/` and `starter/` are relative to `/home/user/bimanual/input`. Do not modify the supplied inputs or installed stack. Make a writable development directory outside output for local runner logs and temporary work; only the output directory is submitted.

For example, from `/home/user/bimanual/input`, run a short development rollout with:

```bash
/home/user/bimanual/software/python starter/run_submission.py \
  --submission /home/user/bimanual/output/submission \
  --scene scenes/smoke_nominal \
  --work /home/user/bimanual/work/smoke --episode-limit 5 --rollouts nominal
```
