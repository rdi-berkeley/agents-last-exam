import math
import re
from pathlib import PurePosixPath


FLOW_VARIABLES = {
    "CORE_UTILIZATION", "CORE_ASPECT_RATIO", "PLACE_DENSITY",
    "PLACE_DENSITY_LB_ADDON", "TNS_END_PERCENT", "SETUP_SLACK_MARGIN",
    "HOLD_SLACK_MARGIN", "ABC_AREA", "SYNTH_HIERARCHICAL",
    "GPL_TIMING_DRIVEN", "GPL_ROUTABILITY_DRIVEN", "CTS_CLUSTER_SIZE",
    "CTS_CLUSTER_DIAMETER", "ROUTING_LAYER_ADJUSTMENT", "CAP_MARGIN",
    "SLEW_MARGIN", "MACRO_HALO", "ROW_MIN_WIDTH",
}
SOURCE_SUFFIXES = {".v", ".sv", ".vh", ".svh", ".hex", ".mem"}
SYSTEM_FUNCTIONS = {"$signed", "$unsigned", "$clog2", "$bits", "$readmemh", "$readmemb"}
PHYSICAL_FIELDS = {
    "setup_ws_ns": "finish__timing__setup__ws",
    "hold_ws_ns": "finish__timing__hold__ws",
    "setup_violations": "finish__timing__drv__setup_violation_count",
    "hold_violations": "finish__timing__drv__hold_violation_count",
    "max_slew_violations": "finish__timing__drv__max_slew",
    "max_cap_violations": "finish__timing__drv__max_cap",
    "max_fanout_violations": "finish__timing__drv__max_fanout",
    "die_area_um2": "finish__design__die__area",
    "power_w": "finish__power__total",
}
ZERO_FIELDS = (
    "setup_violations", "hold_violations", "max_slew_violations",
    "max_cap_violations", "max_fanout_violations", "route_drc_errors",
    "antenna_violating_nets", "unrouted_nets",
)


def finite_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def without_comments(text):
    return re.sub(
        r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/',
        lambda match: match.group(0) if match.group(0).startswith('"') else " ",
        text, flags=re.S,
    )


def read_cell_names(cell_models):
    return frozenset(re.findall(r"\bmodule\s+([A-Za-z_][A-Za-z0-9_$]*)", cell_models.read_text()))


def inspect_sources(rtl, platform, cell_models, cell_names=None):
    problems, macros = [], set()
    if not any(path.is_file() and path.suffix in (".v", ".sv") for path in rtl.iterdir()):
        problems.append("rtl/ must contain Verilog or SystemVerilog sources")
    if cell_names is None:
        cell_names = read_cell_names(cell_models)
    for path in sorted(rtl.iterdir()):
        if not path.is_file() or path.suffix not in (".v", ".sv", ".vh", ".svh"):
            continue
        text = without_comments(path.read_text(errors="replace"))
        without_strings = re.sub(r'"(?:\\.|[^"\\])*"', '""', text)
        system_text = re.sub(r"\\\S+", " ", without_strings)
        for name in sorted(set(re.findall(r"(?<![A-Za-z0-9_$])\$[A-Za-z_][A-Za-z0-9_$]*", system_text)) - SYSTEM_FUNCTIONS):
            problems.append(f"{path.name}: system task/function {name} is not permitted")
        for include in re.findall(r'`include\s+"([^"\n]*)"', text):
            resolved = [(base / include).resolve() for base in (rtl, rtl.parent)]
            if not any(path.parent == rtl.resolve() for path in resolved):
                problems.append(f"{path.name}: include paths must stay directly in rtl/")
        for filename in re.findall(r'\$readmem[hb]\s*\(\s*"([^"\n]*)"', text):
            parts = PurePosixPath(filename).parts
            if len(parts) != 2 or parts[0] not in ("lut", "rtl") or parts[1] in (".", ".."):
                problems.append(f"{path.name}: initialization data path is outside lut/ or rtl/")
        macros.update(re.findall(r"\b(fakeram45_\d+x\d+)\b", without_strings))
        instantiated = set(re.findall(r"\b([A-Za-z_][A-Za-z0-9_$]*)\s+(?:#\s*\(|[A-Za-z_\\][A-Za-z0-9_$]*\s*\()", without_strings))
        for name in sorted(instantiated & cell_names):
            problems.append(f"{path.name}: standard cell {name} is instantiated by hand")
    return problems, macros


def elaborated_rules(netlist, platform, cell_models, cell_names=None):
    if cell_names is None:
        cell_names = read_cell_names(cell_models)
    types = {
        cell["type"].lstrip("\\")
        for module in netlist["modules"].values()
        for cell in module.get("cells", {}).values()
    }
    macros = {name for name in types if re.fullmatch(r"fakeram45_\d+x\d+", name)}
    problems = [f"Standard cell {name} is instantiated by hand" for name in sorted(types & cell_names)]
    for macro in sorted(macros):
        if not all((platform / folder / (macro + suffix)).is_file()
                   for folder, suffix in (("lef", ".lef"), ("lib", ".lib"))):
            problems.append(f"SRAM macro {macro} is not in the supplied Nangate45 platform")
    return problems, macros


def port_rules(netlist, public_stub):
    declarations = re.findall(
        r"\b(input|output)\s+wire\s*(?:\[\s*(\d+)\s*:\s*(\d+)\s*\])?\s*([A-Za-z_][A-Za-z0-9_]*)",
        without_comments(public_stub.read_text()),
    )
    if len(declarations) != 27:
        raise RuntimeError("Unexpected trusted qwendec_top port declaration")
    expected = {}
    for direction, left, right, name in declarations:
        left, right = (int(left), int(right)) if left else (0, 0)
        expected[name] = (direction, abs(left - right) + 1, min(left, right), int(left < right))
    ports = netlist.get("modules", {}).get("qwendec_top", {}).get("ports", {})
    problems = []
    if set(ports) != set(expected):
        problems.append("Top-level port names must exactly match the supplied interface")
    for name in sorted(set(ports) & set(expected)):
        port = ports[name]
        actual = (port["direction"], len(port["bits"]), port.get("offset", 0), port.get("upto", 0))
        if actual != expected[name]:
            problems.append(f"Port {name} must retain its supplied direction, width and bit indices")
    return problems


def parse_settings(submission):
    problems, settings = [], {}
    period = None
    sdc = submission / "flow/constraint.sdc"
    config = submission / "flow/config.mk"
    if not sdc.is_file() or not config.is_file():
        return None, {}, ["flow/config.mk and flow/constraint.sdc are required"]
    for line in sdc.read_text(errors="replace").splitlines():
        match = re.fullmatch(r'\s*set\s+clk_period\s+(.+?)\s*;?\s*', line.split("#", 1)[0])
        if match:
            period = finite_number(match.group(1).strip().rstrip(";").strip().strip('{}"'))
    if period is None or period <= 0:
        problems.append("clk_period must be a finite positive number in ns")
    for line in config.read_text(errors="replace").splitlines():
        match = re.fullmatch(
            r"\s*(?:override\s+)?(?:export\s+)?([A-Z0-9_]+)\s*([?:]?=)\s*(.*?)\s*",
            line.split("#", 1)[0],
        )
        if not match or match.group(1) not in FLOW_VARIABLES:
            continue
        name, operator, literal = match.groups()
        if operator == "?=" and name in settings:
            continue
        value = finite_number(literal)
        if value is None:
            problems.append(f"{name} must have a finite numeric value")
        else:
            settings[name] = format(value, ".17g")
    return period, settings, problems


def delivery_problems(submission):
    if not submission.is_dir():
        return ["The output directory is absent"]
    problems = []
    for path in submission.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            problems.append(f"Output must contain only regular files and directories: {path.relative_to(submission)}")
            break
    if not (submission / "rtl").is_dir():
        problems.append("output/rtl is absent")
    return problems


def suite_passed(results, expected_count):
    return len(results) == expected_count and all(result.get("pass") is True for result in results)


def validate_physical_reports(final, route):
    if not isinstance(final, dict) or not isinstance(route, dict):
        raise RuntimeError("Trusted physical reports must be JSON objects")
    missing = set(PHYSICAL_FIELDS.values()) - final.keys()
    missing.update({"detailedroute__route__drc_errors", "detailedroute__antenna__violating__nets"} - route.keys())
    if missing:
        raise RuntimeError(f"Trusted physical reports omit required evidence: {sorted(missing)}")
    for report, names in ((final, PHYSICAL_FIELDS.values()),
                          (route, ("detailedroute__route__drc_errors", "detailedroute__antenna__violating__nets"))):
        for name in names:
            value = report[name]
            if type(value) not in (int, float) or finite_number(value) is None:
                raise RuntimeError(f"Trusted physical measurement {name} is not a finite JSON number: {value!r}")
    counts = [final[name] for name in PHYSICAL_FIELDS.values() if name.endswith("_violation_count")]
    counts.extend(route[name] for name in ("detailedroute__route__drc_errors", "detailedroute__antenna__violating__nets"))
    if any(value < 0 or value != int(value) for value in counts):
        raise RuntimeError("Trusted physical violation counts must be nonnegative integers")


def physical_result(final, route, unrouted):
    validate_physical_reports(final, route)
    if type(unrouted) not in (int, float) or finite_number(unrouted) is None or unrouted < 0 or unrouted != int(unrouted):
        raise RuntimeError("Trusted unrouted-net count must be a nonnegative integer")
    values = {name: finite_number(final.get(key)) for name, key in PHYSICAL_FIELDS.items()}
    values.update({
        "route_drc_errors": finite_number(route.get("detailedroute__route__drc_errors")),
        "antenna_violating_nets": finite_number(route.get("detailedroute__antenna__violating__nets")),
        "unrouted_nets": finite_number(unrouted),
    })
    problems = []
    for name in ("setup_ws_ns", "hold_ws_ns"):
        if values[name] is None or values[name] < 0:
            problems.append(f"{name} must be present, finite and nonnegative")
    for name in ZERO_FIELDS:
        if values[name] != 0:
            problems.append(f"{name} must be zero")
    for name in ("die_area_um2", "power_w"):
        if values[name] is None or values[name] <= 0:
            problems.append(f"{name} must be finite and positive")
    return {"pass": not problems, "checks": values, "problems": problems}


PERFORMANCE_CASE = "perf_00"
PERFORMANCE_STEPS = 4


def matching_cases(rtl_results, gate_results, count):
    rtl_by_name = {result["case"]: result for result in rtl_results}
    same = (suite_passed(rtl_results, count) and suite_passed(gate_results, count)
            and len(rtl_by_name) == count
            and {result["case"] for result in gate_results} == rtl_by_name.keys())
    for result in [*rtl_results, *gate_results]:
        if result.get("pass") and (result.get("trace_cycles", 0) <= 0 or
                                  not re.fullmatch(r"[0-9a-f]{64}", result.get("trace_sha256", ""))):
            raise RuntimeError("Trusted passing simulation lacks a complete per-cycle trace")
    for result in gate_results:
        counterpart = rtl_by_name.get(result["case"], {})
        same = same and result.get("span_cycles", 0) > 0 and all(
            result.get(key) == counterpart.get(key)
            for key in ("span_cycles", "sum_cycles", "max_cycles", "checked_steps", "trace_cycles", "trace_sha256")
        )
    return bool(same)


def netlist_result(rtl_results, gate_results):
    same = matching_cases(rtl_results, gate_results, 3)
    complete = any(case["case"] == PERFORMANCE_CASE and case.get("checked_steps") == PERFORMANCE_STEPS
                   for case in gate_results)
    return {"pass": same and complete, "rtl": rtl_results, "gate": gate_results}


def timing_metrics(period, span_cycles):
    cycles = span_cycles / PERFORMANCE_STEPS
    if cycles <= 0:
        raise RuntimeError("Public performance case returned a nonpositive span")
    throughput = finite_number(round(1e9 / (period * cycles), 3))
    return {"cycles_per_step": cycles, "clk_period_ns": period, "tokens_per_s": throughput}


def energy_metric(power, throughput):
    power = finite_number(power)
    throughput = finite_number(throughput)
    if power is None or throughput is None or power <= 0 or throughput <= 0:
        return None
    return finite_number(power / throughput)


def rewards(gates, metrics):
    functional = float(all(gates.get(name, {}).get("pass") is True for name in ("integrity", "public", "heldout")))
    result = {
        "functional": functional,
        "physical": float(gates.get("physical", {}).get("pass") is True),
        "netlist": float(gates.get("netlist", {}).get("pass") is True),
        "throughput": 0.0,
        "area": 0.0,
        "energy": 0.0,
    }
    throughput = finite_number(metrics.get("tokens_per_s")) if result["netlist"] else None
    area = finite_number(metrics.get("die_area_um2"))
    power = finite_number(metrics.get("power_w"))
    clamp = lambda value: round(min(1.0, max(0.0, value)), 4)
    if throughput is not None and throughput > 0:
        result["throughput"] = clamp((throughput / 51.29 - 0.8) / 0.2)
    if area is not None and area > 0:
        result["area"] = clamp((1.25 - area / 388447.0) / 0.25)
    energy = energy_metric(power, throughput)
    if energy is not None:
        result["energy"] = clamp((1.25 - energy / 0.00414) / 0.25)
    result["product"] = round(math.prod(result.values()), 4)
    return result


def criterion_evidence(name, result):
    gates = result["gates"]
    if name == "functional":
        evidence = {}
        if "rtl_build" in result:
            build = result["rtl_build"]
            evidence["compilation"] = {key: value for key, value in build.items() if key != "log_tail" or not build["pass"]}
        for gate_name in ("integrity", "public", "heldout"):
            gate = gates.get(gate_name, {})
            evidence[gate_name] = {key: value for key, value in gate.items() if key != "cases"}
            if isinstance(gate.get("cases"), list):
                evidence[gate_name]["cases"] = [
                    {key: value for key, value in case.items() if key not in ("log_tail", "detail")}
                    for case in gate["cases"]
                ]
            elif "cases" in gate:
                evidence[gate_name]["case_count"] = gate["cases"]
        return evidence
    if name in ("physical", "netlist"):
        return gates.get(name, {"pass": False, "reason": "Prerequisite gate failed"})
    return result["metrics"]
