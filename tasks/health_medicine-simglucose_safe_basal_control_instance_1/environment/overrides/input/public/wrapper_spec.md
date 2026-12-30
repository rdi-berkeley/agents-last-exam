# Public Wrapper Specification

The benchmark runtime does not hand the native SimGlucose `info` dict to the controller.

Instead, the controller sees only this stable public contract:

## Observation fields

- `cgm_mgdl: float`
- `minutes_since_midnight: int`
- `sample_time_minutes: int`
- `action_min_u_per_min: float`
- `action_max_u_per_min: float`

## Action field

The controller returns a single scalar basal command in **U/min**.

## Runtime guarantees

- a fresh simulator instance is built for every episode
- the controller runs in a separate process, a new one for every episode; it receives only the
  observation fields and returns only the action
- control happens every **3 minutes**
- a full episode lasts **24 hours** and contains **480 control decisions**; see
  `metric_definitions.md` for early stops and continued sampling after a low BG event
- no meal announcement is exposed
- no patient identity is exposed
- no raw BG is exposed to the controller
