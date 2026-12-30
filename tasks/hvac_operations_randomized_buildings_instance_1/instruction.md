# HVAC Operations: Unfamiliar Buildings

You are a relief HVAC operator responsible for five unfamiliar office buildings
in heating season. Operate each for one complete working day, learning its
thermal behavior from live telemetry and adapting your two plant setpoints to
improve energy cost, carbon emissions, and occupant comfort relative to its
incumbent schedule. Each building has different undisclosed envelope, equipment,
occupancy, comfort schedule, initial conditions, and winter weather. This is a
standalone task; no companion submission is needed.

## Environment and interface

Work in `/home/user/hvac`. Python 3.11, Poetry, and the pinned simulator
dependencies are already installed in `/opt/hvac-env`; use
`/opt/hvac-env/bin/python` for the runner. The system's `python3` is a different
interpreter used by the platform. Read `ale_benchmark/README.md` for the JSON-lines
interface, engineering units, metrics, and operating rules. Setup documentation
and the original dependency files are also available; no installation or network
access is necessary. Your CPU-only sandbox has **2 CPUs and 8 GiB RAM**, no sudo,
and a **12-hour** operations window. Allow roughly 6–8 hours for the five live
episodes, plus client preparation. Do not use a short subprocess timeout.

The original simulator and session engine are supplied as CPython 3.11 bytecode,
not source. The five opaque bundles are in
`ale_benchmark/task2/heldout_bundles`. There are no practice buildings or offline
rollouts. You may read the guide, runner source, weather data, and live telemetry.

Each building runs **289 five-minute control steps**, starting at local midnight
on a winter weekday in 2023. For every observation, answer with a JSON object
containing setpoints in Kelvin:

- `supply_water_setpoint`: 310–355 K, boiler supply water.
- `supply_air_heating_temperature_setpoint`: 285–300 K, AHU heating air.

The first action must provide both. Thereafter missing values reuse the previous
setpoint, and out-of-range values are clipped by the runner. Use finite numbers.
Step 0 has placeholder zero zone temperatures; real zone readings start at step
1. Subsequent telemetry includes zone temperatures, outdoor and supply
temperatures, occupancy, the active comfort window and comfort-mode flag, and
the previous step's reward breakdown. You may operate by hand or write a client
program that decides from each live observation and sends the next action.

Test your client's protocol without consuming attempts:

```bash
cd /home/user/hvac
/opt/hvac-env/bin/python ale_benchmark/run_evaluation.py \
  --bundles-dir ale_benchmark/task2/heldout_bundles \
  --submission-root /home/user/dryrun --mode dryrun
```

Then operate the real portfolio:

```bash
cd /home/user/hvac
/opt/hvac-env/bin/python ale_benchmark/run_evaluation.py \
  --bundles-dir ale_benchmark/task2/heldout_bundles \
  --submission-root /home/user/submission
```

Both commands wait for your actions on standard input. The dry run emits
synthetic observations and creates no ledger entries; it is repeatable.

## One attempt and deliverables

Exactly one live attempt is allowed per building. Once `session_start` is
written, that attempt is spent even if the client disconnects or the process is
killed. There is no recovery or restart. All five must finish. Do not run the
simulator outside the runner's graded interactive sessions, use baseline mode,
decrypt or inspect the opaque bundles, inspect/decompile the compiled modules,
or modify the simulator, runner, seeds, ledger, or produced logs. Decisions must
be made during the live session; learn and adapt online, without practice runs.

Leave the runner's submission directory at **`/home/user/submission`**:

- `heldout_1/episode.jsonl` and `heldout_1/results.json`, likewise for
  `heldout_2` through `heldout_5`.
- `attempt_ledger.jsonl`, containing each building's start and completion.
- Keep `summary.json` if the runner creates it; no extra report or controller
  source is required.

Outputs may not contain symbolic links. Every needed file must be copied in as
a regular file. Do not put a virtual environment in the submission directory.

## Performance

The incumbent uses 350 K water / 292 K air on weekdays 06:00–19:00 local, and
315 K water / 285 K air otherwise. Its results and the buildings' configurations
are withheld. Higher cumulative reward is better: the simulator combines 20%
comfort regret, 40% energy cost, and 40% carbon. Trade these objectives through
the provided reward; separate improvement of every component is not required.

Improve each building's cumulative reward relative to its incumbent while
maintaining occupant comfort. All five completed logs and their results must
be consistent with the simulator and the single-attempt ledger.
