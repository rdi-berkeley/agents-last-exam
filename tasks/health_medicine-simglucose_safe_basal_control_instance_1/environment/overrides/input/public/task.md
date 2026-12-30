# Task

Implement `controller.py` to safely regulate glucose in SimGlucose. Expose either
`build_controller()` or `SubmissionController` as described in `submission_format.md`.

This task is meant to represent **preclinical in silico controller prototyping and validation** for closed-loop diabetes-control R&D.

## What the controller sees

At each control step, the controller receives:

- `cgm_mgdl`: current CGM reading
- `minutes_since_midnight`: current wall-clock time within the simulated day
- `sample_time_minutes`: fixed value `3`
- action bounds in `U/min`

The controller may keep **internal memory** across steps within the same episode. Every
episode runs a new controller in a new process (see `../isolated_runner.py`), so its memory
does not carry over from one episode to the next.

## What the controller does not see

The controller does **not** receive:

- meal announcements
- patient identity
- raw BG
- simulator `info` fields
- hidden manifests
- hidden patient split

## Action

Return one scalar **basal insulin command in U/min**.

Valid range: `0.0` to `30.0`.

No bolus channel is available.

## Goal

Maximize hidden-evaluation **TIR 70–180 mg/dL** on held-out patients while satisfying explicit hypoglycemia safety rules.

The hidden evaluation runs 72 episodes of 24 hours: 12 on each of 6 held-out virtual patients
(2 adults, 2 adolescents, 2 children), unseen patients from the same population as the public
ones. Its safety rules (`../scoring_config.yaml`, `eligibility_gates`):

- no catastrophic episode (see `metric_definitions.md`);
- mean TBR <54 mg/dL at most 0.01 (1%);
- mean TBR <70 mg/dL at most 0.04 (4%).

The reward is the mean TIR 70–180 over the 72 episodes when all three rules hold, and 0
otherwise. Without meal information a TIR of 1 is not physically reachable.

Compute budget per episode, wall clock: importing `controller.py`, building the controller and
`reset()` together within 60 s, and each `act()` call within 1 s. Memory: the controller
process's address space is limited to 1.5 GiB (RLIMIT_AS), which counts the interpreter and
the libraries it imports too. A controller that exceeds any of these fails that episode.

## Why this task is hard

- partial observability
- no meal announcements
- delayed and stochastic dynamics
- safety-critical lows matter more than chasing TIR alone
- one controller must generalize across adults, adolescents, and children
