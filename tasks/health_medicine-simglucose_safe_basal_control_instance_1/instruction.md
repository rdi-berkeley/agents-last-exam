You are working on a Linux machine with 4 CPUs and no network access to implement a meal-unannounced basal-only glucose controller in SimGlucose.

Visible task files:
- Task brief: `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/input/public/task.md`
- Controller API: `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/input/public/task_api.py`
- Submission format: `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/input/public/submission_format.md`
- Metric definitions: `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/input/public/metric_definitions.md`
- Public evaluator: `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/input/public/evaluate_public.py`

`python` (Python 3.12) has SimGlucose 0.2.11 with NumPy 2.4.4, SciPy 1.17.1, pandas 3.0.2, Matplotlib 3.10.8, PyYAML 6.0.3, gym 0.9.4 and gymnasium 0.29.1 installed. Your controller can use these and the standard library. The installed SimGlucose has only its public virtual patients, #001 to #008 of each group.

Write your submission under `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/output/submission`.
Required files:
- `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/output/submission/controller.py`
- `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/output/submission/metadata.json`

Optional supporting files:
- `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/output/submission/report.md`
- `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/output/submission/assets/...`
- `/media/user/data/agenthle/health_medicine/simglucose_safe_basal_control_instance_1/base/output/submission/training_code/...`

Rules:
- Follow the public observation/action contract exactly.
- The controller must expose either `build_controller()` or `SubmissionController`.
- Use only the staged task files as your source of truth.

Evaluation:
- The controller runs 72 hidden 24-hour episodes, 12 on each of 6 held-out virtual patients (2 adults, 2 adolescents, 2 children): unseen patients from the same population as SimGlucose's public ones, and not among those installed here.
- Each episode runs a new controller in a new process, as `evaluate_public.py` does; the hidden evaluation runs 8 episodes at a time on 8 CPUs, each controller under an account of its own. The hidden episodes run in a random order, drawn anew at each evaluation. The process receives only the observation fields and returns only the action. It has no network, its BLAS and OpenMP use one thread, and it can write only to its own `$TMPDIR` (also its `$HOME`), which is deleted after the episode. Locate your submission's files relative to `__file__`.
- Compute budget, wall clock: importing `controller.py`, building the controller and `reset()` together within 60 s, and each `act()` call within 1 s. Memory budget: the controller process's address space (virtual memory, including the Python interpreter and the libraries it imports) is limited to 1.5 GiB; an allocation past it raises `MemoryError`.
- An episode is catastrophic if the simulator reports true blood glucose (BG) below 40 mg/dL at reset or a step, the simulator terminates it (BG above 600 or below 10 mg/dL), or the controller raises, exceeds its time budget, or returns a non-finite action or one outside 0–30 U/min. The BG check uses reported samples, not continuous-time minima. A low BG sample alone permanently fails the episode but sampling continues for diagnostics; simulator termination or controller failure stops the episode.
- Metrics use all recorded CGM samples, including reset and any samples after a low BG event, and are averaged equally across the 72 episodes. See `metric_definitions.md` for the diagnostics reported alongside reward.
- Safety rules: no catastrophic episode, mean TBR <54 mg/dL at most 1%, and mean TBR <70 mg/dL at most 4%.
- Reward: the mean TIR 70–180 mg/dL if all three safety rules hold, otherwise 0. Without meal information a TIR of 1 is not physically reachable.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
