import concurrent.futures
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

from simulation_inputs import instrument_testbench, validate_suite
from tool_evidence import candidate_failure, read_json_object, require_files

from checks import (
    PERFORMANCE_CASE, matching_cases,
    SOURCE_SUFFIXES, criterion_evidence, delivery_problems, elaborated_rules, energy_metric, inspect_sources,
    netlist_result, parse_settings, physical_result, port_rules, read_cell_names, rewards, suite_passed, timing_metrics,
    validate_physical_reports,
)


HERE = Path(__file__).resolve().parent
JOBS = 8
STEP_TIMEOUT = 400000000
VERIFIER_TIMEOUT = 28800  # task.toml
REPORT_RESERVE = 60  # grading details, verification and Orbit wrapper
FLOW_REPORT_POLICY = """
export SKIP_REPORT_METRICS = 1
ifeq ($(filter do-6_report,$(MAKECMDGOALS)),do-6_report)
export SKIP_REPORT_METRICS = 0
endif
"""


def load_module(path, name):
    specification = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(module)
    return module


def command(arguments, cwd, log, seconds, candidate_stage=None):
    started = time.monotonic()
    with log.open("w") as handle:
        try:
            process = subprocess.Popen(
                arguments, cwd=cwd, stdout=handle, stderr=subprocess.STDOUT,
                start_new_session=True,
                env={**os.environ, "OMP_WAIT_POLICY": "PASSIVE", "GOMP_SPINCOUNT": "0"},
            )
        except OSError as error:
            raise RuntimeError(f"Cannot launch verification tool {arguments[0]}: {error}; see {log}") from error
        try:
            status = process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise RuntimeError(f"Verification command exceeded {seconds}s; see {log}")
    if status < 0 or status in (137, 139):
        raise RuntimeError(f"Verification process terminated unexpectedly ({status}); see {log}")
    if status != 0 and re.search(r"^make(?:\[\d+\])?: \*\*\* .* Error (?:13[79]|24[789]|25[0-5])\s*$", tail(log, 16000), re.M):
        raise RuntimeError(f"Verification child process terminated unexpectedly; see {log}")
    if status != 0:
        candidate_failure(log, cwd, candidate_stage)
    return status, round(time.monotonic() - started, 3)


def tail(path, size=3000):
    with path.open("rb") as handle:
        handle.seek(0, 2)
        handle.seek(max(0, handle.tell() - size))
        return handle.read().decode(errors="replace")


def compile_sim(work, sources, label, randomized=False, jobs=JOBS):
    model_dir = work / "build" / f"obj_{label}"
    model_dir.mkdir()
    testbench = work / "tb/tb_main.cpp"
    if randomized:
        text = testbench.read_text()
        marker = "Verilated::commandArgs(argc, argv);"
        if text.count(marker) != 1:
            raise RuntimeError("Unexpected supplied testbench initialization")
        text = text.replace(marker, marker + "\n    Verilated::randSeed(142857);\n    Verilated::randReset(2);")
        testbench = work / "tb/tb_randomized.cpp"
        testbench.write_text(text)
    flags = [
        "--cc", "--exe", "-O3", "--threads", "1", "--x-assign", "unique" if randomized else "fast",
        "--x-initial", "unique" if randomized else "fast", "-Wno-fatal", "-Wno-WIDTH",
        "-Wno-UNUSED", "-Wno-BLKSEQ", "-Wno-CASEINCOMPLETE", "-Wno-TIMESCALEMOD",
        "--top-module", "qwendec_top", "-LDFLAGS", "-lcrypto",
        "--Mdir", str(model_dir), "-o", "sim", "-I" + str(work / "rtl"),
    ]
    generation_log = work / "build" / f"generate_{label}.log"
    status, generation_seconds = command(
        ["verilator", *flags, *map(str, sources), str(work / "tb/fakeram45_models.v"), str(testbench)],
        work, generation_log, 1800, candidate_stage=None if randomized else "rtl",
    )
    if status != 0:
        return model_dir / "sim", {"pass": False, "seconds": generation_seconds,
                                   "log_tail": tail(generation_log)}
    log = work / "build" / f"compile_{label}.log"
    remaining = 1800 - generation_seconds
    if remaining <= 0:
        raise RuntimeError(f"Simulation generation exhausted the existing build deadline: {generation_log}")
    status, build_seconds = command(
        ["make", "-C", str(model_dir), "-f", "Vqwendec_top.mk", "-j", str(jobs),
         "OPT_FAST=-O2", "OPT_SLOW=-O0", "OPT_GLOBAL=-O2"],
        work, log, remaining,
    )
    require_files([model_dir / "sim"], "Simulator compilation")
    return model_dir / "sim", {"pass": True,
                               "seconds": round(generation_seconds + build_seconds, 3),
                               "generation_seconds": generation_seconds, "build_seconds": build_seconds,
                               "log_tail": tail(log)}


def simulate_case(work, simulator, case, label, seconds, cycle_trace=False, step_timeout=STEP_TIMEOUT):
    log = work / "build" / f"{label}_{case.name}.log"
    status, elapsed = command(
        [str(simulator), f"+case={case}", "+wm=wm/wm.bin", f"+step_timeout={step_timeout}",
         *(["+cycle_trace=1"] if cycle_trace else [])],
        work, log, seconds,
    )
    outcome = {"case": case.name, "pass": False, "seconds": elapsed, "exit": status}
    result_count = 0
    with log.open(errors="replace") as handle:
        for line in handle:
            trace = re.fullmatch(r"CYCLE_TRACE version=1 cycles=(\d+) sha256=([0-9a-f]{64})", line.strip())
            if trace:
                outcome["trace_cycles"] = int(trace.group(1))
                outcome["trace_sha256"] = trace.group(2)
            if line.startswith("MISMATCH"):
                outcome["detail"] = line.strip()[:2000]
            match = re.fullmatch(r"RESULT (PASS|FAIL)(.*)", line.strip())
            if match:
                result_count += 1
                fields = dict(field.split("=", 1) for field in match.group(2).split() if "=" in field)
                outcome["pass"] = status == 0 and match.group(1) == "PASS"
                outcome["kind"] = fields.get("kind", match.group(1))
                for name in ("checked_steps", "max_cycles", "sum_cycles", "span_cycles"):
                    value = fields.get(name, "" if outcome["pass"] else "0")
                    if not re.fullmatch(r"\d+", value):
                        raise RuntimeError(f"Malformed trusted simulation result field {name}; see {log}")
                    outcome[name] = int(value)
    if result_count != 1:
        raise RuntimeError(f"Trusted simulation produced {result_count} RESULT records; see {log}")
    if not outcome["pass"]:
        outcome["log_tail"] = tail(log)
    failure_kind = outcome.get("kind", "")
    if failure_kind in ("NO_CASE", "BAD_WEIGHT_IMAGE", "NO_SCRIPT", "EXPECTED_RECORD_MISSING", "TRACE_DIGEST_ERROR") or failure_kind.startswith(("MISSING_FILE_", "BAD_COMMAND_")):
        raise RuntimeError(f"Trusted simulation input failed: {failure_kind}; see {log}")
    candidate_kinds = {
        "LOGIT", "LAST_FLAG", "TOKEN", "POS", "POS_NOT_STABLE", "STATE", "STATE_HASH",
        "TIMEOUT_TOKEN_NOT_ACCEPTED", "TIMEOUT_STEP_NOT_FINISHED",
        "PROTOCOL_WM_REQ_NOT_HELD", "PROTOCOL_SM_REQ_NOT_HELD", "PROTOCOL_TOO_MANY_OUTSTANDING_READS",
        "PROTOCOL_ADDRESS_OUT_OF_RANGE", "PROTOCOL_WRITE_TO_WEIGHT_MEMORY", "PROTOCOL_STATE_WRITE_OUTSIDE_STEP",
        "PROTOCOL_OUTPUT_NOT_HELD", "PROTOCOL_TOKEN_ACCEPTED_DURING_STEP",
        "PROTOCOL_IN_READY_DURING_STEP", "PROTOCOL_OUTPUT_OUTSIDE_STEP",
    }
    if not outcome["pass"] and failure_kind not in candidate_kinds:
        raise RuntimeError(f"Unknown trusted simulation failure {failure_kind!r}; see {log}")
    if cycle_trace and outcome["pass"] and outcome.get("trace_cycles", 0) <= 0:
        raise RuntimeError(f"Trusted simulation did not produce its cycle trace: {log}")
    return outcome


def simulate_suite(work, simulator, folder, label, expected_count, seconds=1800, cycle_trace=False):
    cases = sorted(path for path in folder.iterdir() if (path / "script.txt").is_file())
    if len(cases) != expected_count:
        raise RuntimeError(f"Protected suite {label} has unexpected case count {len(cases)}")
    return simulate_groups(work, simulator, [(label, cases, seconds, cycle_trace)])[label]


def simulate_groups(work, simulator, groups):
    if len({label for label, *_ in groups}) != len(groups):
        raise RuntimeError("Duplicate trusted simulation group")
    results = {label: [None] * len(cases) for label, cases, _, _ in groups}
    tasks = [(label, index, case, seconds, trace or (label == "public" and case.name == PERFORMANCE_CASE))
             for label, cases, seconds, trace in groups for index, case in enumerate(cases)]
    tasks.sort(key=lambda task: -(task[2] / "exp.bin").stat().st_size)
    with concurrent.futures.ThreadPoolExecutor(max_workers=JOBS) as executor:
        futures = {executor.submit(simulate_case, work, simulator, case, label, seconds, trace): (label, index)
                   for label, index, case, seconds, trace in tasks}
        for future in concurrent.futures.as_completed(futures):
            label, index = futures[future]
            results[label][index] = future.result()
    return {label: {"pass": suite_passed(cases, len(cases)), "cases": cases}
            for label, cases in results.items()}


def routed_performance(work, simulator, case, rtl, gate_cases, started):
    # Measure the routed simulator on the protected pair before committing to
    # the full sequence. Rates vary with activity, so never grade on an estimate.
    remaining = int(VERIFIER_TIMEOUT - REPORT_RESERVE - (time.monotonic() - started))
    if remaining <= 0:
        raise RuntimeError("Verifier deadline exhausted before routed performance simulation")
    estimate = rtl["trace_cycles"] * sum(c["seconds"] for c in gate_cases) / sum(
        c["trace_cycles"] for c in gate_cases
    )
    print(f"Routed {case.name} ({rtl['trace_cycles']} RTL cycles) estimated {estimate:.1f}s, "
          f"{remaining}s available", flush=True)
    # Each wait for input acceptance is bounded by all non-step ticks
    # together. Each step itself must be no longer than the RTL maximum.
    limit = max(rtl["max_cycles"], rtl["trace_cycles"] - rtl["sum_cycles"])
    outcome = simulate_case(work, simulator, case, "gate", remaining, cycle_trace=True,
                            step_timeout=min(STEP_TIMEOUT, limit))
    outcome.update(estimated_seconds=round(estimate, 3), available_seconds=remaining)
    return outcome


def evaluate(submission, public, work):
    started = time.monotonic()
    suites = {label: validate_suite(folder, count) for label, folder, count in (
        ("public", public / "public", 7), ("heldout", HERE / "assets/heldout", 52),
        ("rtl_gate", HERE / "assets/heldout_gate", 2),
    )}
    gates, metrics = {}, {}
    result = {"gates": gates, "metrics": metrics}

    def finish():
        result["seconds"] = round(time.monotonic() - started, 3)
        result["rewards"] = rewards(gates, metrics)
        return result

    problems = delivery_problems(submission)
    if problems:
        gates["integrity"] = {"pass": False, "problems": problems}
        return finish()
    expert = load_module(HERE / "assets/expert_grade.py", "expert_grade")
    period, settings, problems = parse_settings(submission)
    cell_names = read_cell_names(public / "flow/nangate45_cells.v")
    source_problems, macros = inspect_sources(
        submission / "rtl", expert.PLATFORM, public / "flow/nangate45_cells.v", cell_names,
    )
    problems.extend(source_problems)
    gates["integrity"] = {"pass": not problems, "problems": problems, "period_ns": period,
                          "settings": settings, "macros": sorted(macros)}
    if problems:
        return finish()
    work.mkdir()
    for directory in ("tb", "lut"):
        shutil.copytree(public / directory, work / directory)
    testbench = work / "tb/tb_main.cpp"
    testbench.write_text(instrument_testbench(testbench.read_text()))
    shutil.copy2(HERE / "cycle_monitor.hpp", work / "tb/cycle_monitor.hpp")
    (work / "wm").symlink_to(public / "wm", target_is_directory=True)
    for directory in ("rtl", "flow", "build"):
        (work / directory).mkdir()
    for path in sorted((submission / "rtl").iterdir()):
        if path.is_file() and path.suffix in SOURCE_SUFFIXES:
            shutil.copy2(path, work / "rtl" / path.name)
    for name in ("run_flow.sh", "tapcell.tcl", "nangate45_cells.v"):
        shutil.copy2(public / "flow" / name, work / "flow" / name)
    settings = {"CORE_UTILIZATION": "35", "PLACE_DENSITY": "0.60", "MACRO_HALO": "10",
                "ROW_MIN_WIDTH": "0", **settings}
    (work / "flow/constraint.sdc").write_text(expert.SDC_TEMPLATE.format(period=period))
    sources = sorted((work / "rtl").glob("*.v")) + sorted((work / "rtl").glob("*.sv"))
    script = work / "build/elaborate.ys"
    script.write_text(
        "".join("read_liberty -lib " + json.dumps(str(library)) + "\n"
                for library in sorted((expert.PLATFORM / "lib").glob("fakeram45_*.lib")))
        + "read_verilog -sv -Irtl " + " ".join(json.dumps(str(source), ensure_ascii=False) for source in sources)
        + "\nhierarchy -top qwendec_top\nproc\nwrite_json build/elaborated.json\n"
    )
    synthesis_log = work / "build/elaborate.log"
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        rtl_build = executor.submit(compile_sim, work, sources, "rtl", jobs=JOBS - 1)
        elaboration = executor.submit(command, ["yosys", "-Q", "-T", "-s", str(script)], work, synthesis_log, 1800,
                                      candidate_stage="rtl")
        simulator, build = rtl_build.result()
        status, seconds = elaboration.result()
    result["rtl_build"] = build
    result["elaboration_seconds"] = seconds
    if not build["pass"]:
        return finish()
    if status != 0:
        gates["integrity"] = {"pass": False, "problems": ["The sources do not elaborate in Yosys"],
                              "log_tail": tail(synthesis_log), "seconds": seconds}
        return finish()
    elaborated = read_json_object(work / "build/elaborated.json")
    problems, macros = elaborated_rules(elaborated, expert.PLATFORM, public / "flow/nangate45_cells.v", cell_names)
    problems.extend(port_rules(elaborated, public / "rtl/qwendec_top.v"))
    gates["integrity"].update({"pass": not problems, "problems": problems, "macros": sorted(macros)})
    if problems:
        return finish()
    (work / "flow/config.mk").write_text(expert.CONFIG_TEMPLATE.format(
        lefs=" ".join(f"$(PLATFORM_DIR)/lef/{macro}.lef" for macro in sorted(macros)),
        libs=" ".join(f"$(PLATFORM_DIR)/lib/{macro}.lib" for macro in sorted(macros)),
    ) + "".join(f"export {name} = {value}\n" for name, value in sorted(settings.items())) + FLOW_REPORT_POLICY)
    print("RTL compilation passed; running exact public and protected cases", flush=True)
    rtl_cases = simulate_groups(work, simulator, [
        (label, cases, 1800, label == "rtl_gate") for label, cases in suites.items()
    ])
    gates["public"] = rtl_cases["public"]
    gates["heldout"] = rtl_cases["heldout"]
    if not gates["public"]["pass"] or not gates["heldout"]["pass"]:
        return finish()
    print("All RTL cases passed; rebuilding the physical design", flush=True)
    flow_log = work / "build/flow.log"
    status, seconds = command(["bash", "flow/run_flow.sh"], work, flow_log, 10800, candidate_stage="flow")
    result["flow_seconds"] = seconds
    results = work / expert.RES
    logs = work / expert.LOGS
    required = [results / name for name in ("6_final.gds", "6_final.v", "6_final.odb")]
    required.append(logs / "6_report.json")
    if status != 0:
        gates["physical"] = {"pass": False, "exit": status, "log_tail": tail(flow_log)}
        return finish()
    require_files(required, "Physical flow")
    final = read_json_object(logs / "6_report.json")
    route = {}
    for name in ("5_2_route.json", "5_3_fillcell.json"):
        if (logs / name).is_file():
            route.update(read_json_object(logs / name))
    validate_physical_reports(final, route)
    tcl = work / "build/unrouted.tcl"
    tcl.write_text(expert.UNROUTED_TCL.format(odb=results / "6_final.odb"))
    unrouted_log = work / "build/unrouted.log"
    status, _ = command(["openroad", "-no_init", "-exit", str(tcl)], work, unrouted_log, 300)
    match = re.search(r"UNROUTED_NETS (\d+)", unrouted_log.read_text(errors="replace"))
    if status != 0 or match is None:
        raise RuntimeError("Cannot inspect routed OpenDB: " + tail(unrouted_log))
    gates["physical"] = physical_result(final, route, int(match.group(1)))
    for name in ("die_area_um2", "power_w"):
        metrics[name] = gates["physical"]["checks"][name]
    print(f"Physical checks passed: {gates['physical']['pass']}; checking randomized routed netlist", flush=True)
    gate_simulator, gate_build = compile_sim(
        work, [results / "6_final.v", work / "flow/nangate45_cells.v"], "gate", randomized=True,
    )
    result["gate_build"] = gate_build
    if not gate_build["pass"]:
        gates["netlist"] = {"pass": False, "build": gate_build}
        return finish()
    gate_cases = simulate_groups(work, gate_simulator, [("gate", suites["rtl_gate"], 3600, True)])["gate"]
    rtl_pair = rtl_cases["rtl_gate"]["cases"]
    routed_pair = gate_cases["cases"]
    if not matching_cases(rtl_pair, routed_pair, 2):
        gates["netlist"] = {"pass": False, "rtl": rtl_pair, "gate": routed_pair}
        return finish()
    performance = next(case for case in gates["public"]["cases"] if case["case"] == PERFORMANCE_CASE)
    routed = routed_performance(work, gate_simulator, public / "public" / PERFORMANCE_CASE,
                                performance, routed_pair, started)
    gates["netlist"] = netlist_result([*rtl_pair, performance], [*routed_pair, routed])
    if gates["netlist"]["pass"]:
        metrics.update(timing_metrics(period, routed["span_cycles"]))
        metrics["energy_per_token_j"] = energy_metric(metrics["power_w"], metrics["tokens_per_s"])
    return finish()


def main():
    from ale_verify import CheckResult, Verification

    for executable in ("python3", "verilator", "yosys", "openroad", "make", "g++"):
        if shutil.which(executable) is None:
            raise RuntimeError(f"Required environment executable is missing: {executable}")
    public = Path("/opt/qwendec-input")
    if not (public / "wm/wm.bin").is_file():
        raise RuntimeError("The trusted input package is absent")
    work = HERE / ("work-" + str(time.time_ns()))
    result = evaluate(Path("/home/user/output"), public, work)
    (HERE / "grading-details.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    verification = Verification()
    for name, score in result["rewards"].items():
        verification.check(name, CheckResult(
            score, diagnostic=f"Independent rebuild result: {name}",
            raw_value=criterion_evidence(name, result),
        ))
    for name, value in result["metrics"].items():
        if value is not None:
            verification.stat(name, value)
    verification.stat("verify_seconds", result["seconds"])
    verification.aggregate("overall", inputs=["product"])
    verification.write()
    print(json.dumps({"rewards": result["rewards"], "seconds": result["seconds"]}), flush=True)


if __name__ == "__main__":
    main()
