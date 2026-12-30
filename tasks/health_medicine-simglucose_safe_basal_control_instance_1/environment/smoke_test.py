"""Build-time check, run as the agent account: the runtime imports, the tables hold only the
public patients, and the public evaluator runs a controller through the isolated runner."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

base = Path(sys.argv[1])
sys.path.insert(0, str(base / "input"))
import benchmark_core as bc  # noqa: E402
import gym, gymnasium, matplotlib, numpy, pandas, scipy, simglucose  # noqa: E401,E402,F401
from simglucose.patient.t1dpatient import T1DPatient  # noqa: E402

print("numpy", numpy.__version__, "scipy", scipy.__version__, "pandas", pandas.__version__,
      "matplotlib", matplotlib.__version__, "gym", gym.__version__, "gymnasium", gymnasium.__version__)
params = Path(simglucose.__file__).parent / "params"
public = {f"{group}#{n:03d}" for group in ("adolescent", "adult", "child") for n in range(1, 9)}
for table in ("vpatient_params.csv", "Quest.csv"):
    names = list(pandas.read_csv(params / table)["Name"])
    assert sorted(names) == sorted(public), (table, names)
T1DPatient.withName("child#008")
cfg = yaml.safe_load((base / "input/scoring_config.yaml").read_text())
assert cfg["controller_startup_timeout_s"] == bc.CONTROLLER_STARTUP_TIMEOUT_S
assert cfg["controller_step_timeout_s"] == bc.CONTROLLER_STEP_TIMEOUT_S
assert cfg["controller_memory_limit_bytes"] == bc.CONTROLLER_MEMORY_LIMIT_BYTES

with tempfile.TemporaryDirectory() as work:
    work = Path(work)
    sub = work / "submission"
    sub.mkdir()
    (sub / "controller.py").write_text((base / "input/public/reference_controller.py").read_text())
    (sub / "metadata.json").write_text((base / "input/public/metadata_template.json").read_text())
    dev = json.loads((base / "input/public/dev_episode_specs.json").read_text())
    dev["episodes"] = dev["episodes"][:2]
    (work / "two.json").write_text(json.dumps(dev))
    subprocess.run([sys.executable, str(base / "input/public/evaluate_public.py"), "--submission-dir", sub.name,
                    "--episodes", str(work / "two.json"), "--output", str(work / "out.json"), "--jobs", "2"],
                   cwd=work, check=True)
    episodes = json.loads((work / "out.json").read_text())["episodes"]
    assert all(row["n_cgm_points"] > 1 and not str(row["failure_reason"]).startswith("controller")
               for row in episodes), episodes
    (sub / "controller.py").write_text("raise ImportError('smoke test')\n")
    broken = bc.run_episode(sub, bc.load_episode_specs(work / "two.json")[0])
    assert broken.catastrophic and broken.failure_reason == "controller_build_crash: ImportError: smoke test", broken
    assert bc.reward(bc.aggregate_results([broken]), cfg) == 0
print("smoke test passed")
