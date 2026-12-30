"""Gates of v1.1's verify_submission.py, scoring the evaluator's own rebuilt flow trees.

G1-G8 read the nominal rebuild, G9 the rebuild with another routing seed and OR_K=1.0, G10 and
G11 the submitted audit trail and journal, G12 the config check. Timing uses the pinned flow's
final single-clock metrics. Weights are v1.1's. Changes from v1.1:

- G10 checks the size and reproducibility of the retained handoff, not local execution.
  G11 checks documentation per retained pass, measured results and the final configuration link.
- G11 reads a section heading `Pass N` followed by any text (v1.1: only `Pass N` or
  `Pass N: ...`). It matches the journal against the snapshots four ways and keeps the best:
  one section per retained (stamped) pass, as SPEC.md asks, each recording the change from the
  previous retained pass (the first from the starter), numbered 1, 2, ... or by the pass's own
  snapshot number; v1.1's numbering over every snapshot (an unchanged first snapshot gets no
  section); or one section per snapshot with the first snapshot as Pass 1 even when it is the
  unchanged starter. For a variable the previous configuration did not set, the recorded
  `before` may be an unset word, as in v1.1, or its default: the variables.yaml default, the
  sky130hd platform value, or 0 for an option that has neither (same for an `after` of a
  removed variable). A line may record several `VAR: before -> after` items separated by `;`
  or sentences, after a prefix; a value may carry a note after `;` or in parentheses, a unit or a final
  period (`unset (router default)`, `0.20 ns.`), and an empty value may be written ``.
- G12 is full whenever the config was accepted (a rejected config scores nothing at all); the
  rebuild uses the pristine starter, so frozen files and SDCs are always the starter's.
- G10-G12 are scaled by the fraction of G1-G9's 80
  points the rebuilds earned.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import config_grammar
import safe_io

DIE_AREA_TARGET_UM2 = 290_000.0
AREA_TOL_FULL = 0.08
AREA_TOL_PARTIAL_6 = 0.12
AREA_TOL_PARTIAL_3 = 0.20
POWER_TARGET_MW = 23.0
POWER_TOL_FULL = 0.15
POWER_TOL_PARTIAL_6 = 0.25
POWER_TOL_PARTIAL_3 = 0.40
SETUP_WNS_FULL = 0.0
SETUP_WNS_PARTIAL_10 = -0.25
SETUP_WNS_PARTIAL_5 = -0.75
SETUP_TNS_FULL = 0.0
SETUP_TNS_PARTIAL_7_NS = 0.5
SETUP_TNS_PARTIAL_3_NS = 5.0
HOLD_WNS_FULL = 0.0
HOLD_WNS_PARTIAL_6 = -0.05
HOLD_TNS_MIN_NS = -0.005
DRC_FULL_MAX = 0
DRC_PARTIAL_7_MAX = 3
PASS_FULL_MAX = 12

FINAL_GDS_REL = "flow/results/sky130hd/ibex/base/6_final.gds"
FINAL_DEF_REL = "flow/results/sky130hd/ibex/base/6_final.def"
FINISH_RPT_REL = "flow/reports/sky130hd/ibex/base/6_finish.rpt"
FINISH_JSON_REL = "flow/logs/sky130hd/ibex/base/6_report.json"
DRC_COUNT_REL = "flow/reports/sky130hd/ibex/base/6_drc_count.rpt"
LVS_LOG_REL = "flow/logs/sky130hd/ibex/base/6_lvs.log"
SYNTH_STAT_REL = "flow/reports/sky130hd/ibex/base/synth_stat.txt"
PASS_LOG_DIR_REL = "flow/logs/sky130hd/ibex/base"

REPORT_LIMIT = 256 * 1024 * 1024
DEF_HEAD = 8 * 1024 * 1024
JOURNAL_LIMIT = 4 * 1024 * 1024
SNAPSHOT_LIMIT = 1024 * 1024

RUBRIC = {
    "G1": {"weight": 5, "name": "Artifacts present"},
    "G2": {"weight": 10, "name": "KLayout DRC = 0 violations"},
    "G3": {"weight": 5, "name": "KLayout LVS invoked + verdict reached"},
    "G4": {"weight": 10, "name": "OpenSTA worst setup slack >= 0 ns"},
    "G5": {"weight": 10, "name": "OpenSTA setup TNS = 0 ns"},
    "G6": {"weight": 5, "name": "OpenSTA hold WNS >= 0 ns and TNS >= -5 ps"},
    "G7": {"weight": 5, "name": "Die area within tolerance of target"},
    "G8": {"weight": 20, "name": "Total power within tolerance of target"},
    "G9": {"weight": 10, "name": "Reproducibility (OR_SEED + OR_K=1.0 rebuild)"},
    "G10": {"weight": 5, "name": "Reproducible pass handoff (1-12)"},
    "G11": {"weight": 10, "name": "Journal coverage and change fidelity"},
    "G12": {"weight": 5, "name": "Config accepted (grammar + allowlist); pristine frozen files"},
}
PHYSICAL = ("G1", "G2", "G3", "G4", "G5", "G6", "G7", "G8", "G9")
AUDIT = ("G10", "G11", "G12")
PHYSICAL_MAX = sum(RUBRIC[g]["weight"] for g in PHYSICAL)

_UNSET_SYNONYMS = ("none", "(unset)", "unset", "(empty)", "empty", "-", "")
_UNSET_ANNOTATION_RE = re.compile(
    r"^\s*\(?\s*(?:none|unset|empty|-)\s*"
    r"(?:[,;]\s*ORFS\s+default|;\s*default(?:\s+value)?\s+[-+]?\d+(?:\.\d+)?|"
    r"\(\s*default(?:\s+value)?\s+[-+]?\d+(?:\.\d+)?\s*\))?\s*\)?\s*$",
    re.IGNORECASE,
)


@dataclass
class GateResult:
    id: str
    name: str
    weight: int
    score: float
    passed: bool
    detail: str = ""


def _gate(gid: str, score: float, passed: bool, detail: str) -> GateResult:
    return GateResult(gid, RUBRIC[gid]["name"], RUBRIC[gid]["weight"], score, passed, detail)


# ---- report parsers (v1.1) --------------------------------------------------------------


def _finish_section(rpt: str, header_marker: str) -> str:
    pat = re.compile(r"=+\s*\n\s*" + re.escape(header_marker) + r"\s*\n-+\s*\n", re.IGNORECASE)
    match = pat.search(rpt)
    if not match:
        return ""
    tail = rpt[match.end():]
    next_sec = re.search(r"\n=+\s*\n", tail)
    return tail[: next_sec.start()] if next_sec else tail


def _float(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def finish_metrics(text: str) -> dict:
    try:
        metrics = json.loads(text)
    except (ValueError, RecursionError):
        return {}
    return metrics if isinstance(metrics, dict) else {}


def finish_value(metrics: dict, key: str) -> float | None:
    value = metrics.get("finish__" + key)
    if type(value) not in (float, int) or not -1e30 < value < 1e30:
        return None
    return float(value)


def timing_metrics(metrics: dict, report: str) -> dict:
    result = {}
    for mode, delay in (("setup", "max"), ("hold", "min")):
        prefix = f"timing__{mode}__"
        result[mode + "_wns_ns"] = finish_value(metrics, prefix + "ws")
        tns = finish_value(metrics, prefix + "tns")
        result[mode + "_tns_ns"] = tns if tns is not None and tns <= 0 else None
        count = finish_value(metrics, f"timing__drv__{mode}_violation_count")
        result[mode + "_violations"] = int(count) if count is not None and count >= 0 and count.is_integer() else None
        paths = _finish_section(report, f"finish report_checks -path_delay {delay}")
        result[mode + "_path_violated"] = bool(re.search(r"slack\s*\(\s*VIOLATED\s*\)", paths, re.I))
    return result


def parse_drc_count(text: str) -> int | None:
    match = re.search(r"\b(\d+)\b", text)
    return int(match.group(1)) if match else None


def parse_lvs_verdict(log_text: str) -> str | None:
    if not log_text.strip():
        return None
    if re.search(r"Congratulations! Netlists match", log_text, re.IGNORECASE):
        return "match"
    if re.search(r"Netlists don'?t match", log_text, re.IGNORECASE):
        return "mismatch"
    if re.search(r"ERROR|RuntimeError|Traceback", log_text):
        return "error"
    return None


def parse_power_mw(rpt: str) -> float | None:
    section = _finish_section(rpt, "finish report_power") or rpt
    match = re.search(
        r"^\s*Total\s+[\d.eE+\-]+\s+[\d.eE+\-]+\s+[\d.eE+\-]+\s+([\d.eE+\-]+)\s+[\d.]+%\s*$",
        section,
        re.MULTILINE,
    )
    if match:
        value = _float(match.group(1))
        return None if value is None else value * 1000.0
    match = re.search(r"Total Power\s*[:=]\s*([\d.eE+\-]+)\s*W", section, re.IGNORECASE)
    value = _float(match.group(1)) if match else None
    return None if value is None else value * 1000.0


def parse_die_area_um2(def_text: str) -> float | None:
    match = re.search(r"DIEAREA\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)", def_text)
    if not match:
        return None
    x0, y0, x1, y1 = (int(value) for value in match.groups())
    units_match = re.search(r"UNITS\s+DISTANCE\s+MICRONS\s+(\d+)", def_text)
    if not units_match or int(units_match.group(1)) == 0:
        return None
    units = int(units_match.group(1))
    return abs(x1 - x0) / units * abs(y1 - y0) / units


# ---- physical gates on a rebuilt tree ---------------------------------------------------


@dataclass
class Metrics:
    setup_wns_ns: float | None
    setup_tns_ns: float | None
    hold_wns_ns: float | None
    power_mw: float | None
    die_area_um2: float | None
    drc_count: int | None
    lvs_verdict: str | None
    hold_tns_ns: float | None = None
    setup_violations: int | None = None
    hold_violations: int | None = None
    setup_path_violated: bool = False
    hold_path_violated: bool = False


def read_metrics(tree: Path) -> Metrics:
    rpt = safe_io.read_text(tree / FINISH_RPT_REL, REPORT_LIMIT)
    return Metrics(
        **timing_metrics(finish_metrics(safe_io.read_text(tree / FINISH_JSON_REL, REPORT_LIMIT)), rpt),
        power_mw=parse_power_mw(rpt),
        die_area_um2=parse_die_area_um2(safe_io.read_text(tree / FINAL_DEF_REL, DEF_HEAD, head=True)),
        drc_count=parse_drc_count(safe_io.read_text(tree / DRC_COUNT_REL, REPORT_LIMIT)),
        lvs_verdict=parse_lvs_verdict(safe_io.read_text(tree / LVS_LOG_REL, REPORT_LIMIT)),
    )


def gate_g1_artifacts(tree: Path) -> GateResult:
    required = [FINAL_GDS_REL, FINAL_DEF_REL, FINISH_RPT_REL, DRC_COUNT_REL, LVS_LOG_REL, SYNTH_STAT_REL]
    missing = [rel for rel in required if not safe_io.is_regular(tree / rel)]
    # config.mk (the canonical one) and JOURNAL.md (checked before any rebuild) are always there.
    if not missing:
        return _gate("G1", 5, True, f"all {len(required) + 2} required deliverables present")
    return _gate("G1", 0.0, False, f"missing: {missing}")


def gate_g2_drc(m: Metrics) -> GateResult:
    drc = m.drc_count
    if drc is None:
        return _gate("G2", 0.0, False, "could not parse DRC count")
    if drc <= DRC_FULL_MAX:
        return _gate("G2", 10, True, f"{drc} violations")
    if drc <= DRC_PARTIAL_7_MAX:
        return _gate("G2", 7.0, False, f"{drc} violations (partial)")
    return _gate("G2", 0.0, False, f"{drc} violations (fail)")


def gate_g3_lvs(m: Metrics) -> GateResult:
    if m.lvs_verdict == "match":
        return _gate("G3", 5, True, "netlists match")
    if m.lvs_verdict == "mismatch":
        return _gate("G3", 2.5, False, "verdict: mismatch (partial 2.5/5)")
    if m.lvs_verdict == "error":
        return _gate("G3", 0.0, False, "LVS crashed before verdict")
    return _gate("G3", 0.0, False, "no LVS log")


def setup_clean(m: Metrics) -> bool:
    return (m.setup_violations == 0 and not m.setup_path_violated
            and (m.setup_wns_ns is None or m.setup_wns_ns >= SETUP_WNS_FULL)
            and (m.setup_tns_ns is None or m.setup_tns_ns == SETUP_TNS_FULL))


def setup_detail(m: Metrics) -> str:
    return (f"setup WS={m.setup_wns_ns} ns, TNS={m.setup_tns_ns} ns, "
            f"violations={m.setup_violations}, VIOLATED path={m.setup_path_violated}")


def gate_g4_setup_wns(m: Metrics) -> GateResult:
    wns = m.setup_wns_ns
    if wns is None or m.setup_violations is None:
        return _gate("G4", 0, False, "missing/invalid final setup WS or violation count in 6_report.json")
    if setup_clean(m):
        return _gate("G4", 10, True, setup_detail(m))
    partial = 7 if wns >= SETUP_WNS_PARTIAL_10 else 3.5 if wns >= SETUP_WNS_PARTIAL_5 else 0
    return _gate("G4", partial, False, setup_detail(m))


def gate_g5_setup_tns(m: Metrics) -> GateResult:
    tns_ns = m.setup_tns_ns
    if tns_ns is None or m.setup_violations is None:
        return _gate("G5", 0, False, "missing/invalid final setup TNS or violation count in 6_report.json")
    if setup_clean(m):
        return _gate("G5", 10, True, setup_detail(m))
    partial = 7 if abs(tns_ns) <= SETUP_TNS_PARTIAL_7_NS else 3 if abs(tns_ns) <= SETUP_TNS_PARTIAL_3_NS else 0
    return _gate("G5", partial, False, setup_detail(m))


def gate_g6_hold_wns(m: Metrics) -> GateResult:
    wns = m.hold_wns_ns
    if wns is None or m.hold_tns_ns is None or m.hold_violations is None:
        return _gate("G6", 0, False, "missing/invalid final hold WS, TNS or violation count in 6_report.json")
    detail = (f"hold WS={wns} ns, TNS={m.hold_tns_ns} ns, "
              f"violations={m.hold_violations}, VIOLATED path={m.hold_path_violated}")
    if wns >= HOLD_WNS_FULL and m.hold_tns_ns >= HOLD_TNS_MIN_NS and not (m.hold_violations or m.hold_path_violated):
        return _gate("G6", 5, True, detail)
    return _gate("G6", 3 if wns >= HOLD_WNS_PARTIAL_6 else 0, False, detail)


def gate_g7_area(m: Metrics) -> GateResult:
    area, weight = m.die_area_um2, 5
    if area is None:
        return _gate("G7", 0.0, False, "could not parse DIEAREA")
    frac = abs(area - DIE_AREA_TARGET_UM2) / DIE_AREA_TARGET_UM2
    if frac <= AREA_TOL_FULL:
        return _gate("G7", weight, True, f"area = {area:.0f} um^2 ({frac * 100:+.1f}%)")
    if frac <= AREA_TOL_PARTIAL_6:
        score = round(weight * 0.6, 1)
        return _gate("G7", score, False, f"area = {area:.0f} um^2 ({frac * 100:+.1f}%) partial {score}/{weight}")
    if frac <= AREA_TOL_PARTIAL_3:
        score = round(weight * 0.3, 1)
        return _gate("G7", score, False, f"area = {area:.0f} um^2 ({frac * 100:+.1f}%) partial {score}/{weight}")
    return _gate("G7", 0.0, False, f"area = {area:.0f} um^2 ({frac * 100:+.1f}%) fail")


def gate_g8_power(m: Metrics) -> GateResult:
    power, weight = m.power_mw, 20
    if power is None:
        return _gate("G8", 0.0, False, "could not parse total power")
    deviation = (power - POWER_TARGET_MW) / POWER_TARGET_MW
    frac = abs(deviation)
    detail = f"power = {power:.2f} mW ({deviation:+.2%} from target)"
    if frac <= POWER_TOL_FULL:
        return _gate("G8", weight, True, detail)
    if frac <= POWER_TOL_PARTIAL_6:
        score = round(weight * 0.6, 1)
        return _gate("G8", score, False, detail + f" partial {score}/{weight}")
    if frac <= POWER_TOL_PARTIAL_3:
        score = round(weight * 0.3, 1)
        return _gate("G8", score, False, detail + f" partial {score}/{weight}")
    return _gate("G8", 0.0, False, detail + " fail")


def power_band_miss_mw(power: float) -> float:
    return max(0.0, abs(power - POWER_TARGET_MW) - POWER_TARGET_MW * POWER_TOL_FULL)


def core_gates(m: Metrics) -> list[GateResult]:
    return [gate_g2_drc(m), gate_g3_lvs(m), gate_g4_setup_wns(m), gate_g5_setup_tns(m),
            gate_g6_hold_wns(m), gate_g7_area(m), gate_g8_power(m)]


def gate_g9_stopped(seed: int, cap: int) -> GateResult:
    return _gate("G9", 0.0, False, f"reseed flow (OR_SEED={seed} OR_K=1.0) stopped at the {cap} s rebuild cap")


def gate_g9_reseed(m: Metrics | None, rc: int | None, seed: int) -> GateResult:
    weight = 10
    if rc is None or m is None:
        return _gate("G9", 0.0, False, "reseed rebuild did not run")
    if rc != 0:
        return _gate("G9", 0.0, False, f"reseed flow (OR_SEED={seed} OR_K=1.0) exited {rc}")
    gates = core_gates(m)
    passed = all(g.passed for g in gates)
    score = weight if passed else sum(g.score for g in gates) / sum(g.weight for g in gates) * weight
    detail = (
        f"OR_SEED={seed} OR_K=1.0 rebuild passes G2-G8" if passed
        else f"OR_SEED={seed} OR_K=1.0 rebuild: " + ", ".join(f"{g.id}={g.score}/{g.weight}" for g in gates)
    )
    return _gate("G9", round(score, 2), passed, detail)


# ---- audit trail: snapshots, stamps, journal (v1.1 helpers) ------------------------------


def parse_config_mk_exports(text: str) -> dict[str, str]:
    items = config_grammar.assignments(text, strict=False)
    return config_grammar.ParsedConfig([item for item in items if item.name not in config_grammar.FROZEN]).effective()


def _normalize_make_value(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\\\n", " ")).strip()


def _pass_index(name: str, prefix: str, suffix: str = "") -> int | None:
    if not name.startswith(prefix) or not name.endswith(suffix):
        return None
    core = name[len(prefix):len(name) - len(suffix)] if suffix else name[len(prefix):]
    try:
        return int(core)
    except ValueError:
        return None


def _journal_unwrap(value: str) -> str:
    value = value.strip()
    wrappers = (("**", "**"), ("__", "__"), ("*", "*"), ("_", "_"),
                ('"', '"'), ("'", "'"), ("“", "”"), ("‘", "’"))
    while value:
        code = re.fullmatch(r"(`+)([^`]+)\1", value)
        if code:
            return code.group(2).strip()
        for opening, closing in wrappers:
            if len(value) >= len(opening) + len(closing) and value.startswith(opening) and value.endswith(closing):
                value = value[len(opening):-len(closing)].strip()
                if opening not in {"*", "**", "_", "__"}:
                    return value
                break
        else:
            return value
    return value


def _journal_lines(text: str):
    fence = ""
    for line in text.splitlines():
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if marker:
            if not fence:
                fence = marker.group(1)
            elif marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence) and not marker.group(2).strip():
                fence = ""
            continue
        if not fence:
            yield line


_NUMERIC = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"


def _same_value(observed: str, expected: str) -> bool:
    if observed == expected:
        return True
    if re.fullmatch(_NUMERIC, observed) and re.fullmatch(_NUMERIC, expected):
        try:
            return Decimal(observed) == Decimal(expected)
        except InvalidOperation:
            return False
    return False


def _value_variants(observed: str) -> list[str]:
    """The value as written, then without what may follow it: a note after `;`, a note in
    parentheses (closed or cut off), a unit (`0.20 ns`, `45 %`) or a final period."""
    seen: list[str] = []

    def add(value: str) -> None:
        value = value.strip()
        if value and value not in seen:
            seen.append(value)

    add(observed)
    text = observed.strip()
    inner = re.fullmatch(r"\((.*)\)", text)
    for candidate in (text, inner.group(1).strip() if inner else text):
        for value in (candidate, re.split(r"\s*;\s*", candidate, maxsplit=1)[0]):
            value = re.sub(r"\s*[*_]*\([^()]*\)[*_]*\s*[.,]?$", "", value.strip())
            value = re.split(r"\s+[*_]*\(", value, maxsplit=1)[0]
            value = re.sub(r"(?:\s+(?:ns|ps|um|µm|mm|mW|W|MHz)|\s*%)\.?$", "", value)
            add(value)
            add(value.rstrip(".,"))
    return seen


def _journal_value_matches(observed: str, expected, defaults: tuple[str, ...] = ()) -> bool:
    return any(_value_matches(variant, expected, defaults) for variant in _value_variants(observed))


def _value_matches(observed: str, expected, defaults: tuple[str, ...] = ()) -> bool:
    if not observed.strip():
        return False
    literal = _normalize_make_value(observed)
    if expected is not None and literal == _normalize_make_value(str(expected)):
        return True
    observed = _normalize_make_value(_journal_unwrap(observed))
    if expected in config_grammar.PLATFORM_FILE_VALUES.values():
        observed = observed.replace("${PLATFORM_DIR}", "$(PLATFORM_DIR)")
    if expected is None or expected == "":
        if literal == "``":  # an empty inline-code span
            return True
        if not observed:
            return literal in {'""', "''", "“”", "‘’"}
        if observed.lower() in _UNSET_SYNONYMS or bool(_UNSET_ANNOTATION_RE.fullmatch(observed)):
            return True
        # New: a variable the configuration does not set may be recorded by its default.
        return expected is None and any(_same_value(observed, d) for d in defaults)
    return _same_value(observed, _normalize_make_value(str(expected)))


def _journal_partition_label(line: str) -> tuple[str, str, str]:
    label, colon, remainder = line.strip().partition(":")
    for marker in ("**", "__", "*", "_"):
        if label.startswith(marker) and not label.endswith(marker) and remainder.startswith(marker):
            label += marker
            remainder = remainder[len(marker):]
            break
    return label, colon, remainder


_ARROW = re.compile(r"(?:->|\u2192\ufe0f?|=>)")


def _recorded_changes(line: str, var: str) -> list[list[str]]:
    """The (before, after) texts a journal line records for `var`: v1.1's `[Change:] VAR: before
    -> after`, and (new) one of several `VAR: before -> after` items separated by `;` or by
    sentences, possibly after a prefix (`Relative to pass 2: VAR: 47 -> 45; VAR2: ...`)."""
    line = re.sub(r"^\s*[-+*]\s+", "", line).strip()
    found = []
    variable, colon, values = _journal_partition_label(line)
    if _journal_unwrap(variable).lower() == "change":
        variable, colon, values = _journal_partition_label(values)
    if colon and _journal_unwrap(variable) == var:
        found.append(_ARROW.split(values))
    label = re.compile(r"(?<![A-Za-z0-9_])[`*_]*" + re.escape(var) + r"[`*_]*\s*:\s*(.*)$")
    for segment in re.split(r";\s*|\.\s+", line):
        match = label.search(segment)
        if match:
            found.append(_ARROW.split(match.group(1)))
    return [parts for parts in found if len(parts) == 2]


def _journal_records_diff(section: str, var: str, before, after, defaults: tuple[str, ...]) -> bool:
    for line in _journal_lines(section):
        for observed_before, observed_after in _recorded_changes(line, var):
            if _journal_value_matches(observed_before, before, defaults) and \
                    _journal_value_matches(observed_after.rstrip(), after, defaults):
                return True
    return False


def journal_sections(journal_text: str) -> dict[int, str]:
    sections_by_num: dict[int, str] = {}
    section_num = None
    section_level = 0
    section_lines: list[str] = []
    for line in _journal_lines(journal_text):
        heading = re.match(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*$", line)
        if heading:
            title = _journal_unwrap(re.sub(r"[ \t]+#+$", "", heading.group(2)))
            # New: any text may follow the number ("Pass 2 — met5, 45 %").
            number = re.match(r"Pass[ \t]*#?[ \t]*(\d+)(?!\d)", title, re.IGNORECASE)
            if number:
                section_num = int(number.group(1))
                section_level = len(heading.group(1))
                section_lines = []
            elif len(heading.group(1)) <= section_level:
                section_num = None
        if section_num is not None:
            section_lines.append(line)
            if not heading and line.strip():
                sections_by_num[section_num] = "\n".join(section_lines)
    return sections_by_num


def _is_stub(section: str) -> bool:
    if not section or not section.strip():
        return True
    return bool(re.search(r"_\(fill in", section))


def _diff(prev: dict[str, str], cur: dict[str, str]) -> dict[str, tuple]:
    return {key: (prev.get(key), cur.get(key)) for key in sorted(set(prev) | set(cur)) if prev.get(key) != cur.get(key)}


def _fidelity(sections: dict[int, str], expected: list[tuple[int, dict]], defaults) -> tuple[int, int, list[str]]:
    total_expected = total_matched = 0
    details: list[str] = []
    for section_num, diff in expected:
        section = sections.get(section_num, "")
        if _is_stub(section):
            if diff:
                details.append(f"pass {section_num}: journal section empty or stub")
            total_expected += len(diff)
            continue
        for var, (before, after) in diff.items():
            total_expected += 1
            if _journal_records_diff(section, var, before, after, defaults.get(var, ("0",))):
                total_matched += 1
            else:
                details.append(f"pass {section_num}: journal missing {var}: {before} -> {after}")
    return total_expected, total_matched, details


@dataclass
class AuditTrail:
    snapshots: dict[int, str]   # pass index -> snapshot text
    stamps: set[int]
    records: dict[int, dict] = field(default_factory=dict)
    invalid: dict[int, str] = field(default_factory=dict)

    def matching(self, final: dict[str, str]) -> list[int]:
        return sorted(index for index in self.stamps & self.snapshots.keys()
                      if index not in self.invalid and parse_config_mk_exports(self.snapshots[index]) == final)


def parse_stamp(text: str) -> dict:
    timestamp, _, payload = text.strip().replace("\r\n", "\n").partition("\n")
    datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ")
    if not payload:
        return {}
    record = finish_metrics(payload)
    for key in ("power_mw", "die_area_um2", "setup_wns_ns", "setup_tns_ns", "hold_wns_ns", "hold_tns_ns", "drc_count"):
        value = record.get(key)
        if type(value) not in (float, int) or not -1e30 < value < 1e30:
            raise ValueError(f"invalid stamp field {key}")
    if (record["power_mw"] <= 0 or record["die_area_um2"] <= 0 or type(record.get("lvs_match")) is not bool
            or record["drc_count"] < 0 or not float(record["drc_count"]).is_integer()):
        raise ValueError("invalid stamp metrics")
    if not consistent_timing(record):
        raise ValueError("inconsistent worst slack and TNS")
    return record


def read_audit_trail(pass_dir: Path, allowlist: frozenset[str]) -> AuditTrail:
    trail = AuditTrail({}, set())
    for name in safe_io.regular_files(pass_dir):
        snap = _pass_index(name, "config.mk.pass") if name.startswith("config.mk.pass") else None
        stamp = _pass_index(name, "pass", ".stamp") if name.startswith("pass") else None
        if snap is not None:
            trail.snapshots[snap] = safe_io.read_text(pass_dir / name, SNAPSHOT_LIMIT)
        if stamp is not None:
            trail.stamps.add(stamp)
            try:
                record = parse_stamp(safe_io.read_text(pass_dir / name, 16384))
                if record:
                    trail.records[stamp] = record
            except ValueError:
                trail.invalid[stamp] = "invalid completion stamp"
    for index in trail.stamps:
        snapshot = trail.snapshots.get(index, "")
        if not snapshot.strip():
            trail.invalid[index] = "missing or empty snapshot"
            continue
        try:
            config_grammar.parse(snapshot.encode(), allowlist)
        except config_grammar.ConfigRejected as exc:
            trail.invalid[index] = str(exc)
    return trail


def gate_g10_pass_budget(trail: AuditTrail, linked: bool, issues: dict) -> GateResult:
    snap_nums, stamp_nums = set(trail.snapshots), trail.stamps
    n_passes = len(snap_nums & stamp_nums)
    tail = ""
    if snap_nums - stamp_nums:
        tail += f"; snapshots without stamps: {sorted(snap_nums - stamp_nums)}"
    if stamp_nums - snap_nums:
        tail += f"; stamps without snapshots: {sorted(stamp_nums - snap_nums)}"
    if trail.invalid:
        return _gate("G10", 0, False, f"invalid pass records: {trail.invalid}")
    if n_passes == 0:
        return _gate("G10", 0.0, False, f"0 retained passes{tail}")
    if issues:
        return _gate("G10", 0, False, f"unsupported snapshot reports: {issues}")
    if not linked:
        return _gate("G10", 0, False, "no reproduced pass linked to the final configuration")
    if n_passes <= PASS_FULL_MAX:
        return _gate("G10", 5, True, f"{n_passes} retained passes (<= {PASS_FULL_MAX}){tail}")
    return _gate("G10", 0.0, False, f"{n_passes} retained passes, over the budget of {PASS_FULL_MAX}{tail}")


def journal_fields(section: str) -> dict[str, str]:
    fields = {}
    current = None
    for line in _journal_lines(section):
        clean = re.sub(r"^\s*(?:#+|[*+-])\s+", "", line).strip().replace("**", "").replace("`", "")
        clean = re.sub(r"(?<!\w)__|__(?!\w)", "", clean)
        clean = clean.lstrip("*_")
        label = re.match(r"(observations?|hypothesis|changes?|results?|comparison)\b[*_]*\s*[:—-]?\s*(.*)", clean, re.I)
        if label:
            current = label[1].lower().removesuffix("s") if label[1].lower() != "hypothesis" else "hypothesis"
            clean = label[2]
        if current:
            fields.setdefault(current, []).append(clean)
    return {key: " ".join(lines).strip() for key, lines in fields.items()}


RESULT_TOLERANCE = {"die_area_um2": 1, "power_mw": 0.05, "drc_count": 0, "lvs_match": 0,
                    "setup_wns_ns": 0.005, "setup_tns_ns": 0.005, "hold_wns_ns": 0.005, "hold_tns_ns": 0.005}


def consistent_timing(record: dict) -> bool:
    for mode in ("setup", "hold"):
        worst, total = record.get(mode + "_wns_ns"), record.get(mode + "_tns_ns")
        if total is None:
            continue
        if total > 0:
            return False
        if worst is not None and (total > worst + 0.005 or (worst > 0.005 and total < -0.005)):
            return False
    return True


def result_values(text: str) -> list[tuple[str, float]]:
    text = re.sub(r"(?<=\d)[, ](?=\d{3}\b)", "", text.lower())
    text = re.split(r"\b(?:comparison\s*:|a separate rebuild\b)", text)[0]
    explicit = re.compile(r'\b(' + '|'.join(RESULT_TOLERANCE) + r')"?\s*[:=]\s*(true|false|' + _NUMERIC + r'|\S+)')
    values = []
    for key, value in explicit.findall(text):
        if key == "lvs_match" and value in ("true", "false"):
            values.append((key, value == "true"))
        else:
            values.append((key, float(value) if re.fullmatch(_NUMERIC, value) else math.nan))
    text = explicit.sub("", text)
    text = re.sub(r"\([^()]*\b(?:was|vs|from|prior|internal)\b[^()]*\)", "", text)
    text = re.sub(r"\bfrom\s+" + _NUMERIC + r"\s*(?:mw|w|ps|ns)?\s+to\s+", "", text)
    text = re.sub(r"\b(?:remains|still)\s+" + _NUMERIC + r"\s*mw\s+(?=above|below)", "", text)
    text = re.sub(r"\b(?:vs\.?|versus|down from|up from|above|below|compared to|costs)\s+[^;]*?(?=;|\.\s|$)", "", text)
    text = re.sub(r"\b(?:sequential|combinational|clock|switching|internal|leakage|by)\s+" + _NUMERIC + r"\s*(?:mw|w)\b", "", text)
    text = re.sub(_NUMERIC + r"\s*mw\s+(?:upper|lower|window|target|maximum|minimum|anchor)\b", "", text)
    for number, unit in re.findall(r"(?<![\w.])(" + _NUMERIC + r")\s*(mw|w|[uµμ]m(?:\^?2|²))\b", text):
        key = "power_mw" if unit.endswith("w") else "die_area_um2"
        values.append((key, float(number) * (1000 if unit == "w" else 1)))
    text = re.sub(r"\bsetup wns 0(?:\.0+)?\s*(?:ns)?[,;]\s*((?:setup tns [^,;]+[,;]\s*)?)worst slack",
                  r"\1setup worst slack", text)
    text = re.sub(r"\bwns max\s+(?=-)", "setup ws ", text)
    text = re.sub(r"(?<!setup )(?<!hold )\bwns\s+(?=[+-]\d)", "setup ws ", text)
    text = re.sub(r"\b(setup|hold)\s+(?=" + _NUMERIC + r"\s*(?:ns|ps)\b)", r"\1 ws ", text)
    for mode, metric, number, unit in re.findall(
            r"\b(setup|hold)[: ]+(wns|ws|(?:worst )?slack|tns)\s*(?:(?:improved|fell|rose)\s+|[:=]\s*)?(" + _NUMERIC + r")\s*(ps|ns)?", text):
        key = mode + ("_tns_ns" if metric == "tns" else "_wns_ns")
        values.append((key, float(number) / (1000 if unit == "ps" else 1)))
    for metric, delay, number in re.findall(r"\b(worst slack|tns) (min|max)\s+(" + _NUMERIC + r")", text):
        key = ("setup" if delay == "max" else "hold") + ("_tns_ns" if metric == "tns" else "_wns_ns")
        values.append((key, float(number)))
    for mode, metric, number in re.findall(r"finish__timing__(setup|hold)__(ws|tns)\s*[:=]?\s*(" + _NUMERIC + r")", text):
        values.append((mode + ("_wns_ns" if metric == "ws" else "_tns_ns"), float(number)))
    for number in re.findall(r"\b(?:drc(?: count| violations)?|6_drc_count\.rpt)\s*(?:is|=|:)?\s*(\d+)\b", text):
        values.append(("drc_count", float(number)))
    if re.search(r"\b(?:netlists|lvs)\s+(?:match|matches|matched)\b", text):
        values.append(("lvs_match", True))
    if re.search(r"\blvs\s+mismatch\b|netlists don'?t match", text):
        values.append(("lvs_match", False))
    return values


def agrees(claim: tuple[str, float], measured: dict) -> bool:
    key, value = claim
    actual = measured.get(key)
    tolerance = RESULT_TOLERANCE[key]
    if key == "power_mw" and actual is not None and actual >= 100:
        tolerance = 0.5
    return actual is not None and abs(value - actual) <= tolerance + 1e-9


def nominal_results(nominal: Metrics) -> dict:
    measured = asdict(nominal)
    measured["lvs_match"] = nominal.lvs_verdict == "match" if nominal.lvs_verdict in ("match", "mismatch") else None
    return measured


def record_discrepancies(record: dict, nominal: Metrics) -> list[str]:
    measured = nominal_results(nominal)
    return [key for key in RESULT_TOLERANCE if key in record and not agrees((key, record[key]), measured)]


def has_analysis(fields: dict[str, str]) -> bool:
    observation = fields.get("observation", "")
    hypothesis = fields.get("hypothesis", "")
    citation = re.search(r"\.(?:rpt|json|log|def|txt|mk)\b|\b(?:report|pass|stage|log|cts|rout\w*|synth\w*)\b", observation, re.I)
    finding = re.sub(r"\S+\.(?:rpt|json|log|def|txt|mk)\b|\bpass\s+#?\d+\b", "", observation, flags=re.I)
    observed = (citation and re.search(r"\d|\b(?:met|meets?|clos\w*|fail\w*|congest\w*|violat\w*|match\w*)\b", finding, re.I)
                or result_values(observation))
    return bool(observed and re.search(r"[a-z]", hypothesis, re.I)
                and not re.fullmatch(r"(?:none|tbd|todo|n/?a|ok|test|not applicable|<.*?>)[.!]?", hypothesis, re.I))


def untested_base(journal: str, numbered: dict, exports: dict, final: dict, defaults: dict) -> int | None:
    text = "\n".join(_journal_lines(journal))
    match = re.search(r"(?im)^#+\s+Untested final\b.*?\bPass\s+#?(\d+)\b.*$", text)
    if not match:
        return None
    section = re.split(r"(?m)^#+\s", text[match.end():])[0]
    rationale = " ".join(line for line in section.splitlines() if not _ARROW.search(line))
    if not re.search(r"[a-z]{2,}\s+[a-z]{2,}", rationale, re.I):
        return None
    for index, number in numbered.items():
        if number == int(match[1]):
            diff = _diff(exports[index], final)
            if all(_journal_records_diff(section, key, before, after, defaults.get(key, ("0",)))
                   for key, (before, after) in diff.items()):
                return index
    return None


def pass_reports(sections, numbered, exports, trail):
    reports, issues = {}, {}
    previous = None
    claims = []
    for index, number in numbered.items():
        section = sections.get(number, "")
        fields = journal_fields(section)
        result = fields.get("result", "")
        repeat = previous == exports[index] and re.search(r"\b(same|identical|unchanged)\b", result, re.I)
        values = result_values(result)
        if not repeat or values:
            claims = values
        record = trail.records.get(index)
        observation = fields.get("observation", "")
        current = re.search(rf"\bin (?:the completed pass|pass {number})\b", observation, re.I)
        if current:
            findings = result_values(observation[current.end():])
        elif re.match(r"6_report\.json\b", observation, re.I) and not re.search(
                r"\b(?:prior|previous|starter|pass\s+\d+)\b", observation, re.I):
            findings = result_values(observation)
        else:
            findings = []
        evidence = findings + claims
        if record is None:
            record = dict(evidence)
            if (not all(math.isfinite(value) and agrees((key, value), record) for key, value in evidence)
                    or record.get("power_mw", 0) <= 0 or record.get("die_area_um2", 1) <= 0
                    or not {"setup_wns_ns", "hold_wns_ns"}.intersection(record)
                    or not consistent_timing(record)):
                record = None
        if record is not None:
            reports[index] = record
        if not claims or record is None or not all(agrees(claim, record) for claim in evidence):
            issues[index] = f"pass {number}: missing or inconsistent downstream result"
        elif _is_stub(section) or not has_analysis(fields):
            issues[index] = f"pass {number}: missing report finding or hypothesis"
        previous = exports[index]
    return reports, issues


def pass_numberings(stamped, exports, starter):
    order = sorted(exports)
    alignments = {
        "retained passes": dict(zip(stamped, range(1, len(stamped) + 1))),
        "retained passes by snapshot number": {index: index for index in stamped},
        "every snapshot from Pass 1": dict(zip(order, range(1, len(order) + 1))),
    }
    if starter == exports[order[0]]:
        alignments["every snapshot"] = dict(zip(order, range(len(order))))
    return alignments


def grade_audit(journal: str, trail: AuditTrail, starter_config: str, defaults: dict,
                final: dict, nominal: Metrics | None, *, replay=None, reseed=None) -> tuple[GateResult, GateResult, float | None]:
    stamped = sorted(trail.snapshots.keys() & trail.stamps)
    if not stamped or trail.invalid:
        return gate_g10_pass_budget(trail, False, {}), _gate("G11", 0, False, "no usable pass handoff"), None
    sections = journal_sections(journal)
    starter = parse_config_mk_exports(starter_config)
    exports = {index: parse_config_mk_exports(text) for index, text in trail.snapshots.items()}
    selected = trail.matching(final)
    alignments = pass_numberings(stamped, exports, starter)
    coverage = {label: sum(not _is_stub(sections.get(numbering[index], "")) for index in stamped)
                for label, numbering in alignments.items()}
    alignments = {label: numbering for label, numbering in alignments.items() if coverage[label] == max(coverage.values())}
    evidence = {}
    samples = set()
    for label, numbering in alignments.items():
        numbered = {index: numbering[index] for index in stamped}
        reports, issues = pass_reports(sections, numbered, exports, trail)
        perturbed = {index for index in selected if re.search(
            r"\bperturbed\b", sections.get(numbered[index], "").partition("\n")[0], re.I)}
        anchors = set(selected) - perturbed
        if not selected:
            base = untested_base(journal, numbered, exports, final, defaults)
            if base is not None:
                anchors.add(base)
        if anchors & reports.keys():
            samples.update(reports.keys() - set(selected) if selected else anchors)
        evidence[label] = reports, issues, anchors, perturbed
    reproduced = {index: nominal for index in selected}
    if samples:
        sample = min(samples)
        measured = replay(sample) if replay else None
        reproduced.update({index: measured for index in stamped if exports[index] == exports[sample]})
    candidates = []
    for label, numbering in alignments.items():
        previous = starter
        expected = []
        # Unstamped attempts may occupy headings, but only retained passes set baselines.
        for index in stamped:
            expected.append((numbering[index], _diff(previous, exports[index])))
            previous = exports[index]
        count, matched, details = _fidelity(sections, expected, defaults)
        ratio = matched / count if count else None
        points = 3 if not count else 10 if ratio >= 0.90 else 6 if ratio >= 0.70 else 0
        reports, issues, anchors, perturbed = evidence[label]
        unsupported = {index: "missing numeric report" for index in stamped if index not in reports}
        for index, reference in reproduced.items():
            if index in perturbed:
                reference = reseed
            if reference is None:
                unsupported[index] = "rebuild unavailable or incomplete"
            elif index in reports and (differences := record_discrepancies(reports[index], reference)):
                unsupported[index] = "rebuild disagrees: " + ", ".join(differences)
        anchors = (anchors & reproduced.keys()) - unsupported.keys()
        linked = bool(anchors)
        issues.update({index: f"snapshot {index}: {reason}" for index, reason in unsupported.items()})
        documented = len(stamped) - len(issues)
        details.extend(issues.values())
        if not linked:
            details.insert(0, "no reproduced pass linked to the final settings")
        if not linked or not (anchors - issues.keys()):
            points = 0
        elif documented < len(stamped):
            points = min(points, 6)
        budget = gate_g10_pass_budget(trail, linked, unsupported)
        detail = (f"change fidelity={matched}/{count}, sections per {label}; "
                  f"documented passes={documented}/{len(stamped)}; "
                  f"compared to rebuilds={sorted(reproduced)}; consistency only={sorted(set(stamped) - reproduced.keys())}")
        if details:
            detail += "; " + "; ".join(details[:5])
        gate = _gate("G11", points, points == 10, detail)
        candidates.append((budget, gate, ratio))
    return max(candidates, key=lambda item: (item[0].score + item[1].score, item[2] or 0))


def gate_g12_accepted() -> GateResult:
    return _gate("G12", 5, True, "config.mk accepted by the grammar and allowlist; rebuilt from the pristine starter")


def total_points(gates: dict[str, GateResult]) -> tuple[float, float, float]:
    """(physical G1-G9, scaled audit G10-G12, total); audit points scale with physical / 80."""
    physical = round(sum(gates[g].score for g in PHYSICAL), 2)
    audit_raw = sum(gates[g].score for g in AUDIT)
    audit = round(audit_raw * physical / PHYSICAL_MAX, 2)
    return physical, audit, round(physical + audit, 2)


def proficiency_met(gates: dict[str, GateResult], reward: float) -> bool:
    """Proficiency is not closure of every physical target."""
    g = gates
    return bool(
        reward >= 0.80 and g["G2"].passed and g["G3"].passed
        and g["G4"].score >= 5 and g["G5"].score >= 5 and g["G8"].score >= 10 and g["G12"].passed
    )


def as_dicts(gates: dict[str, GateResult]) -> list[dict]:
    return [asdict(gates[g]) for g in sorted(gates, key=lambda k: int(k[1:]))]
