import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import zipfile

import numpy as np
import pandas as pd

import legacy


SELECTION_RULE = (
    "Two joint full-pipeline sensitivity configurations are executed. Keep candidates with at least "
    "90% of the largest solved-event count, then minimize the distance of the first-iteration "
    "LSQR condition estimate from [40,100], then its distance from 70, then the final median "
    "absolute differential residual. Select every stage from that completed joint candidate. "
    "This is a predeclared numerical-stability/coverage trade-off, not hidden-catalogue tuning. "
    "The three simultaneous changes confound individual parameter effects; the comparison "
    "does not claim a scalar optimum. No original dates, reference events or scoring results are used."
)


def base_choices():
    return {
        "schema_version": 1,
        "gamma": {
            "dbscan_eps": 10.71706289274047, "dbscan_max_split_passes": 50,
            "dbscan_max_time_space_ratio": 10.0, "dbscan_min_cluster_size": 500,
            "dbscan_min_samples": 3, "dbscan_split_factor": 1.2,
            "huber_scale_seconds": 1.0, "max_iter": 100, "max_sigma11": 2.0,
            "max_sigma12": 1.0, "max_sigma22": 1.0, "min_picks_per_eq": 5,
            "n_init": 1, "oversample_factor": 5, "reg_covar": 1e-6, "tol": 0.001,
        },
        "adloc": {
            "huber_scale_seconds": 1.0, "iterations": 8, "max_residual_amplitude": 1.0,
            "max_residual_time": 1.0, "min_model_depth_km": 1.0, "min_p_picks": 1.5,
            "min_picks": 6, "min_picks_ratio": 0.5, "min_s_picks": 1.5,
            "min_score": 0.5, "ransac_max_trials": 100, "update_station_terms": True,
        },
        "hypodd": {
            "hypodd_damping": 170.0, "hypodd_max_station_distance_km": 1000.0,
            "min_pick_score": 0.0, "pair_qc_time_margin_seconds": 0.5,
            "ph2dt_max_event_separation_km": 15.0, "ph2dt_max_neighbors": 50,
            "ph2dt_max_observations": 100, "ph2dt_max_station_distance_km": 200.0,
            "ph2dt_min_links": 8, "ph2dt_min_observations": 8,
            "weight_schedule": [
                {"iterations": 4, "p_weight": 1.0, "s_weight": 1.0,
                 "residual_sigma_multiplier": 8.0, "max_pair_distance_km": None},
                {"iterations": 4, "p_weight": 1.0, "s_weight": 1.0,
                 "residual_sigma_multiplier": 6.0, "max_pair_distance_km": 15.0},
                {"iterations": 4, "p_weight": 1.0, "s_weight": 0.8,
                 "residual_sigma_multiplier": 4.0, "max_pair_distance_km": 12.0},
                {"iterations": 4, "p_weight": 1.0, "s_weight": 0.8,
                 "residual_sigma_multiplier": 3.0, "max_pair_distance_km": 10.0},
            ],
        },
        "metadata": {
            "random_seed": 42, "adloc_seed_stream": "base seed XOR 42, then event index",
            "final_path": "adloc_hybrid", "selection_rule": SELECTION_RULE,
            "gamma_extra_qc": "S-dominated components with S/P ratio above 0.5 may be dissolved and reassigned; robust post-assignment refitting is enabled.",
            "gamma_objective": "Mean per-pick E-step log normalizer, with absolute successive change compared to tol.",
            "dd_gauge": "Damped increments retain the seed frame; no extra centroid gauge or step cap.",
            "numerical_approximations": "0.3 km first-order fast sweeping with a homogeneous source neighbourhood; bilinear interpolation of times and finite-difference derivative tables, not an exact derivative of the bilinear interpolant; independent layered DD rays including head waves and receiver elevation.",
            "fixed_implementation_choices": "Both candidates retain split limit 50/divisor 1.2, ADLoc Huber transition 1 s, strict final support >6 and score >0.5, and pair-QC margin 0.5 s. These match the declared selected entries, not unreported alternative settings.",
        },
    }


def internal_configuration(physical, choices):
    configuration = copy.deepcopy(physical)
    for stage in ("gamma", "adloc", "hypodd"):
        configuration[stage].update(copy.deepcopy(choices[stage]))
    configuration["gamma"].update(min_p_picks_per_eq=0, min_s_picks_per_eq=0, ncpu=3)
    configuration["adloc"].update(random_seed=0, ncpu=3, save_iteration_picks=True)
    numerical = {name: choices["gamma"][name] for name in
                 ("huber_scale_seconds", "max_iter", "n_init", "reg_covar", "tol")}
    magnitude_bounds = physical["algorithm_constants"]["gamma"]["magnitude_bounds"]
    numerical.update(magnitude_min=magnitude_bounds[0], magnitude_max=magnitude_bounds[1],
                     random_seed=42, covariance_type="full", init_params="kmeans",
                     weight_concentration_prior_type="dirichlet_process")
    configuration["gamma_numerical_defaults"] = numerical
    configuration["runtime"] = {"workers": 3, "numerical_threads_per_worker": 1, "random_seed": 42}
    configuration["pipeline"] = {
        "final_path": "adloc_hybrid", "gamma_post_filter_refit": True,
        "gamma_dissolve_s_dominated_ratio": 0.5, "dd_gauge": "none",
        "dd_max_step_km": None, "run_reference_dd_ablation": False,
    }
    configuration["hypodd"]["weight_schedule"] = [
        [block["iterations"], block["p_weight"], block["s_weight"],
         -9.0 if block["residual_sigma_multiplier"] is None else block["residual_sigma_multiplier"],
         -9.0 if block["max_pair_distance_km"] is None else block["max_pair_distance_km"]]
        for block in choices["hypodd"]["weight_schedule"]
    ]
    return configuration


def deduplicate(picks, config):
    prepared = picks.copy()
    if "t_ns" not in prepared:
        prepared["t_ns"] = pd.to_datetime(prepared.pick_time, utc=True, format="ISO8601").astype("int64")
    return legacy.deduplicate(prepared, config)


def associate(picks, stations, config):
    return legacy.associate(picks, stations, config)


def absolute_locate(events, assignments, stations, config):
    return legacy.absolute_locate(events, assignments, stations, config)


def double_difference(events, assignments, stations, config):
    return legacy.double_difference(events, assignments, stations, config)


def read_table(directory, name):
    return pd.read_csv(directory / name, keep_default_na=False,
                       dtype={"event_id": str, "event_id_1": str, "event_id_2": str})


def median_absolute(values):
    values = np.asarray(values, dtype=float)
    return float(np.median(np.abs(values))) if len(values) else None


def measured_diagnostics(directory):
    manifest = json.loads((directory / "run_manifest.json").read_text())
    gamma_assignments = read_table(directory, "diagnostics/gamma_assignments.csv.gz")
    adloc_inliers = read_table(directory, "diagnostics/adloc_pick_inliers.csv.gz")
    adloc_inliers = adloc_inliers[adloc_inliers.inlier.eq(True) & adloc_inliers.event_accepted.eq(True)]
    assignments = read_table(directory, "pick_assignments.csv.gz")
    differential = read_table(directory, "diagnostics/dd_observations_full.csv.gz")
    positive = differential[differential.weight.astype(float).gt(0)]
    iterations = read_table(directory, "diagnostics/dd_iterations.csv")
    common = {
        "gamma": {
            "runtime_seconds": float(manifest["stage_seconds"]["association"]),
            "input_pick_count": int(manifest["counts"]["amplitude_valid_representatives"]),
            "used_pick_count": len(gamma_assignments),
            "accepted_event_count": len(read_table(directory, "gamma_events.csv")),
            "median_abs_time_residual_seconds": median_absolute(gamma_assignments.gamma_time_residual_s),
        },
        "adloc": {
            "runtime_seconds": float(manifest["stage_seconds"]["adloc"]),
            "input_pick_count": len(gamma_assignments), "used_pick_count": len(adloc_inliers),
            "accepted_event_count": len(read_table(directory, "adloc_events.csv")),
            "median_abs_time_residual_seconds": median_absolute(adloc_inliers.time_residual_s),
        },
        "hypodd": {
            "runtime_seconds": float(manifest["stage_seconds"]["double_difference_both_paths"]),
            "input_pick_count": len(assignments),
            "used_pick_count": len(set(positive.raw_pick_id_1) | set(positive.raw_pick_id_2)),
            "accepted_event_count": len(read_table(directory, "events.csv")),
            "median_abs_time_residual_seconds": median_absolute(positive.final_residual_s),
            "pair_count": len(differential[["event_id_1", "event_id_2"]].drop_duplicates()),
            "linked_event_count": len(set(differential.event_id_1) | set(differential.event_id_2)),
            "dd_observation_count": len(differential),
            "initial_lsqr_condition": float(iterations.iloc[0].lsqr_acond) if len(iterations) else None,
        },
    }
    return common


def choose_candidate(diagnostics):
    best_coverage = max(record["hypodd"]["accepted_event_count"] for record in diagnostics.values())
    eligible = [name for name, record in diagnostics.items()
                if record["hypodd"]["accepted_event_count"] >= 0.9 * best_coverage]
    def priority(name):
        diagnostic = diagnostics[name]["hypodd"]
        condition = diagnostic["initial_lsqr_condition"]
        residual = diagnostic["median_abs_time_residual_seconds"]
        if condition is None:
            return (float("inf"), float("inf"), float("inf"), name)
        distance = max(40.0 - condition, condition - 100.0, 0.0)
        return (distance, abs(condition - 70.0), residual if residual is not None else float("inf"), name)
    return min(eligible, key=priority)


def run_candidate(source_root, input_dir, output_dir, physical, choices, log_path, settings_path):
    settings_path.write_text(json.dumps(internal_configuration(physical, choices), indent=2))
    with log_path.open("w") as log:
        subprocess.run([sys.executable, str(source_root / "legacy.py"), "--input-dir", str(input_dir),
                        "--output-dir", str(output_dir), "--overrides", str(settings_path)],
                       check=True, stdout=log, stderr=subprocess.STDOUT)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    arguments = parser.parse_args()
    source_root = Path(__file__).resolve().parent
    input_dir, output_dir = Path(arguments.input_dir).resolve(), Path(arguments.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    if any(output_dir.iterdir()):
        raise ValueError("Output directory must be new or empty")
    started = time.monotonic()
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    physical = json.loads((input_dir / "parameters.json").read_text())
    first = base_choices()
    second = copy.deepcopy(first)
    second["gamma"]["min_picks_per_eq"] = 6
    second["adloc"]["iterations"] = 7
    second["hypodd"]["hypodd_damping"] = 70.0
    choices = {"joint-a": first, "joint-b": second}
    trial_root = output_dir / "trials"
    trial_root.mkdir()
    measurements = {}
    for name, configuration in choices.items():
        run_candidate(source_root, input_dir, trial_root / name, physical, configuration,
                      trial_root / (name + ".log"), trial_root / (name + "_settings.json"))
        measurements[name] = measured_diagnostics(trial_root / name)
    selected = choose_candidate(measurements)
    selected_configuration = choices[selected]
    run_candidate(source_root, input_dir, output_dir, physical, selected_configuration,
                  output_dir / "final_execution.log", output_dir / "execution_settings.json")
    manifest_path = output_dir / "run_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["runtime_seconds"] = time.monotonic() - started
    manifest["random_seed_streams"] = "Base 42; Gamma group streams use base 42; ADLoc uses base XOR 42 and deterministic event index, independent of worker order."
    manifest["numerical_environment"] = {name: os.environ.get(name) for name in (
        "OPENBLAS_CORETYPE", "NUMBA_CPU_NAME", "PYTHONHASHSEED", "NPY_DISABLE_CPU_FEATURES")}
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    selection = {"schema_version": 1, "ground_truth_used": False, "selection_method": SELECTION_RULE, "stages": {}}
    for stage in ("gamma", "adloc", "hypodd"):
        trials = []
        for name, configuration in choices.items():
            trials.append({"trial_id": f"{name}-{stage}", "parameters": configuration[stage],
                           "subset_description": "Complete public deduplicated, amplitude-QC pick set; downstream stages use this joint candidate's upstream results. HypoDD timing includes the Gamma-direct and hybrid seed-path ablation; diagnostics describe the hybrid path.",
                           "status": "completed", "diagnostics": measurements[name][stage]})
        selection["stages"][stage] = {
            "selected_trial_id": f"{selected}-{stage}", "trials": trials,
            "rationale": SELECTION_RULE + f" Selected {selected}; measured stage trade-offs are recorded for both candidates, rather than attributed to one scalar change.",
        }
    (output_dir / "parameter_selection.json").write_text(json.dumps(selection, indent=2) + "\n")
    (output_dir / "config.json").write_text(json.dumps(selected_configuration, indent=2) + "\n")
    ablation = json.loads((output_dir / "diagnostics/ablation.json").read_text())
    report = [
        "# Catalogue reconstruction and parameter selection",
        "## Methods and numerical approximations",
        "Priority suppression preserves all original rows and window memberships before amplitude QC. "
        "The association uses receiver-dependent time/amplitude means, stick-breaking responsibilities "
        "and robust spatial fitting. ADLoc runs custom RANSAC and between-pass empirical station "
        "corrections. DD uses shared receiver/phase observations, the independent layered velocity "
        "model and iteratively reweighted, column-RMS-scaled sparse inversion. Original absolute "
        "pick differences are exported, and only finite solved events with final positive links are retained.",
        json.dumps(selected_configuration["metadata"], indent=2),
        "## Executed trials and measured trade-offs", SELECTION_RULE,
        json.dumps(measurements, indent=2), f"Selected joint configuration: {selected}.",
        "The alternative jointly changes association support, station-correction pass count and "
        "DD damping. This is a bounded sensitivity comparison, not exhaustive optimization or "
        "an isolated causal estimate of any one parameter. Retained coverage is considered together "
        "with conditioning and differential residuals. No held-out catalogue accuracy is claimed.",
        "## ADLoc ablation and seed lineage", manifest["adloc_decision"],
        json.dumps(ablation, indent=2),
        "The hybrid policy preserves Gamma identities, uses accepted ADLoc coordinates and inliers, "
        "and retains the Gamma solution for rejected absolute-location attempts. The comparison "
        "against Gamma-direct seeds measures coverage and fit under identical DD settings. "
        "ADLoc station terms are not applied to exported differential observations.",
        "The hybrid is retained to use the measured robust absolute fits on their accepted "
        "observations while preserving all rejected-event seeds for coverage. The inlier-RMS "
        "comparison is conditioned on the accepted subset, so it is not independent validation. "
        "The ablation's solved-event counts, shifts and differential RMS expose the coverage "
        "cost and the possibility of model-dependent drift rather than claiming universal improvement.",
        "## Convergence, failures and runtime",
        "The diagnostics directory includes association decisions/components, ADLoc inliers and "
        "station terms, DD iteration conditioning/residuals and all linked events. "
        "dd_failed_or_unchanged_seeds.csv accounts for seeds absent from events.csv. "
        "Numerically unchanged events qualify only when actually included in the inversion.",
        json.dumps(manifest, indent=2),
        "## Limitations",
        "Three CPU workers and one numerical-library thread per worker are used. The regional "
        "one-dimensional models, approximate elevation handling, first-order grid derivatives "
        "and weak depth geometry limit accuracy. Damping supplies an absolute reference; "
        "a positive link and finite solve do not establish strong independent depth resolution. "
        "Internal residuals/conditioning are not hidden-reference errors. All trial and final "
        "tables were computed anew from the supplied public observations in this run.",
    ]
    (output_dir / "report.md").write_text("\n\n".join(report) + "\n")
    for source in sorted(source_root.rglob("*.py")):
        relative = source.relative_to(source_root)
        if "__pycache__" in relative.parts:
            continue
        destination = output_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    launcher = ('#!/usr/bin/env bash\nset -euo pipefail\n'
                'if [[ $# -ne 2 ]]; then exit 2; fi\n'
                'here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"\n'
                'input="$(cd -- "$1" && pwd)"\n'
                'exec "$input/../software/python.sh" "$here/solver.py" --input-dir "$input" --output-dir "$2"\n')
    (output_dir / "run.sh").write_text(launcher)
    (output_dir / "run.sh").chmod(0o755)
    with zipfile.ZipFile(output_dir / "source.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for source in sorted(source_root.rglob("*.py")):
            relative = source.relative_to(source_root)
            if "__pycache__" not in relative.parts:
                archive.write(source, relative.as_posix())


if __name__ == "__main__":
    main()
