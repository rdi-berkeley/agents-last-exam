# Operate the known office building

You are the HVAC operator of a documented 126-zone Bay Area office building.
Operate its heating plant for the complete winter working day, Wednesday
February 1, 2023 (US/Pacific), improving energy cost, carbon emissions, and
occupant comfort relative to the incumbent schedule. Optimize the simulator's
combined reward without materially worsening occupant comfort. This task is
standalone; no companion building is involved.

## Your workstation

The environment is ready: CPU-only Linux, **2 CPUs and 8 GiB RAM**, Python 3.11
at `/opt/hvac-venv/bin/python`, Poetry, and the supplied pinned simulator
dependencies. Network access is disabled. You have up to four hours; the
simulation may take roughly one to two hours of wall-clock time. It waits for
each action, so allow your controller process to continue until completion.

Work in `/home/user/hvac`. Read `OPERATING.md`,
`ale_benchmark/task1/BUILDING.md`, and
`ale_benchmark/task1/incumbent/results.json`. The weather input is
`smart_control/configs/resources/sb1/weather_data/2023.csv`.
The original compiled CPython 3.11 simulator and opaque building bundle run
behind a local service, not in your account. Installation is already complete;
do not try to reinstall, inspect, or modify the service.

## Operate one live session

Test your own controller as often as needed with the **simulator-free** dryrun:

```sh
cd /home/user/hvac
/opt/hvac-venv/bin/python ale_benchmark/run_evaluation.py --mode dryrun
```

When ready, launch the one live session:

```sh
cd /home/user/hvac
/opt/hvac-venv/bin/python ale_benchmark/run_evaluation.py
```

The runner writes JSON lines to stdout and reads one JSON action from stdin
for every observation. It performs **289 five-minute control steps (0–288)**
starting at local midnight. Set `supply_water_setpoint` (310–355 K) and
`supply_air_heating_temperature_setpoint` (285–300 K). Both are required on
step 0; subsequently a missing value retains its previous setting. Finite
out-of-range requests are clipped by the runner. See `OPERATING.md` for the
message schema and startup sensor caveat. You may operate by hand or write a
controller in any available language. Make your decisions during this live
session; you may calculate and reason between observations.

You have **exactly one live attempt**. The attempt is spent when the runner
writes `session_start` to its ledger. After that, disconnects, abandoned
clients, infrastructure kills, and failed episodes do not restore the attempt.
A second live start is refused. Dryruns never write this ledger. Do not run the
simulator outside the service, decrypt/inspect its bundle, inspect/decompile/
disassemble its compiled modules, modify the runner or seeds, or edit the
generated logs. These protections are enforced by service-account permissions.

## Deliverables and success

The runner automatically creates your submission in **`/home/hvac/submission`**:

- `task1_building/episode.jsonl`: the 289 ordered action records.
- `task1_building/results.json`: complete episode totals and action hash.
- `attempt_ledger.jsonl`: one hash-chained session start and completion.

Leave these files in place; no report, controller source, or additional
deliverable is required. The optional runner-generated `summary.json` is
informational. Outputs may not contain symbolic links; every needed file must be
copied in, not linked. The service writes ordinary files for you.

Complete all 289 steps and leave the runner's native output files and schema
unchanged.

The incumbent uses 350 K water / 292 K air on weekdays 06:00–19:00 and
315 K / 285 K otherwise. Its supplied totals are approximately −77.10 reward,
$721 electricity, $239 gas, 1,906 kg CO₂, and −$94,698 productivity regret.
Reward combines **20% comfort, 40% energy cost, and 40% carbon**. More negative
productivity regret is worse. Improve the combined reward while keeping
occupant comfort comparable to or better than the incumbent.
