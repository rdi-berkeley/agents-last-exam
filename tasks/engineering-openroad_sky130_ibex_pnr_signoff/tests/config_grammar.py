"""Strict reader for the submitted config.mk, and the canonical config.mk the rebuild uses.

The submitted file is never included by make or executed. It is read as text:

- a backslash at the end of a line joins the next line, as make joins it (the backslash, the
  newline and the whitespace around them become one space, comment lines included);
- `#` starts a comment that runs to the end of the joined line;
- every remaining non-blank line is `export NAME OP VALUE`, OP one of `=`, `:=`, `?=`.

NAME is one of the seven frozen design lines, whose value must equal the starter's (whitespace
normalised; a missing one is supplied), or a name in allowed_variables.txt. VALUE is empty or
words of letters, digits and `_ . , + - *` separated by whitespace; ADDER_MAP_FILE and
FASTROUTE_TCL may instead be their platform file, `$(PLATFORM_DIR)/cells_adders_hd.v` and
`$(PLATFORM_DIR)/fastroute.tcl`. Anything else rejects the whole file and the submission
scores 0: another make directive (include, override, define, ifeq, unexport, a rule), another
operator (`+=`, `!=`, `::=`), a Make function or variable reference, a quote, a semicolon, a
backslash, or a name that is unknown or excluded.

The canonical file is the frozen lines followed by the accepted assignments in their order,
each with its own operator, so make reads the values it would have read from the submission.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MAX_CONFIG_BYTES = 256 * 1024

FROZEN = {
    "DESIGN_NICKNAME": "ibex",
    "DESIGN_NAME": "ibex_core",
    "PLATFORM": "sky130hd",
    "VERILOG_FILES": (
        "$(sort $(wildcard $(DESIGN_HOME)/src/ibex_sv/*.sv))"
        " $(DESIGN_HOME)/src/ibex_sv/syn/rtl/prim_clock_gating.v"
    ),
    "VERILOG_INCLUDE_DIRS": "$(DESIGN_HOME)/src/ibex_sv/vendor/lowrisc_ip/prim/rtl/",
    "SDC_FILE": "$(DESIGN_HOME)/constraint.sdc",
    "SYNTH_HDL_FRONTEND": "slang",
}
PLATFORM_FILE_VALUES = {
    "ADDER_MAP_FILE": "$(PLATFORM_DIR)/cells_adders_hd.v",
    "FASTROUTE_TCL": "$(PLATFORM_DIR)/fastroute.tcl",
}
LITERAL_WORD = re.compile(r"[A-Za-z0-9_.,+*-]+")
ASSIGNMENT = re.compile(r"export[ \t]+([A-Za-z_][A-Za-z0-9_]*)[ \t]*(:=|\?=|=)(.*)")


class ConfigRejected(Exception):
    """The submitted config.mk is outside the grammar or the allowlist."""


@dataclass
class Assignment:
    line: int
    name: str
    op: str
    value: str


@dataclass
class ParsedConfig:
    assignments: list[Assignment] = field(default_factory=list)

    def effective(self) -> dict[str, str]:
        """Each tunable name's value as make would end up with it (`?=` only if unset)."""
        values: dict[str, str] = {}
        for item in self.assignments:
            if item.op == "?=" and item.name in values:
                continue
            values[item.name] = item.value
        return values


def load_allowlist(text: str) -> frozenset[str]:
    names = set()
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            names.add(line)
    return frozenset(names)


def normalize(value: str) -> str:
    return " ".join(value.split())


def _braces_to_parens(value: str) -> str:
    """`${NAME}` and `$(NAME)` are the same reference in make."""
    return re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", r"$(\1)", value)


def logical_lines(text: str) -> list[tuple[int, str]]:
    """Join backslash continuations as make does; return (first physical line number, text)."""
    out: list[tuple[int, str]] = []
    pending: list[str] = []
    start = 0
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw[:-1] if raw.endswith("\r") else raw
        trailing = len(line) - len(line.rstrip("\\"))
        if not pending:
            start = number
        if trailing % 2 == 1:
            pending.append(line[:-1].rstrip() if not pending else line[:-1].strip())
            continue
        pending.append(line if len(pending) == 0 else line.strip())
        out.append((start, " ".join(pending) if len(pending) > 1 else pending[0]))
        pending = []
    if pending:
        out.append((start, " ".join(pending)))
    return out


def assignments(text: str, *, strict: bool):
    for number, line in logical_lines(text.removeprefix("\ufeff")):
        bare = line.partition("#")[0].strip()
        if not bare:
            continue
        match = ASSIGNMENT.fullmatch(bare)
        if not match:
            if not strict:
                continue
            raise ConfigRejected(
                f"line {number}: not `export NAME = value` (=, := or ?=): {bare[:120]!r}"
            )
        name, op, raw_value = match.groups()
        value = normalize(raw_value)
        if name in PLATFORM_FILE_VALUES and _braces_to_parens(value) == PLATFORM_FILE_VALUES[name]:
            value = PLATFORM_FILE_VALUES[name]
        yield Assignment(number, name, op, value)


def parse(data: bytes, allowlist: frozenset[str]) -> ParsedConfig:
    if len(data) > MAX_CONFIG_BYTES:
        raise ConfigRejected(f"config.mk is {len(data)} bytes, over the {MAX_CONFIG_BYTES}-byte limit")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigRejected(f"config.mk is not UTF-8 text: {exc}") from None
    parsed = ParsedConfig()
    for item in assignments(text, strict=True):
        number, name, value = item.line, item.name, item.value
        if name in FROZEN:
            if normalize(_braces_to_parens(value)) != normalize(FROZEN[name]):
                raise ConfigRejected(
                    f"line {number}: frozen {name} changed to {value[:120]!r}"
                    f" (must stay {FROZEN[name]!r})"
                )
            continue
        if name not in allowlist:
            raise ConfigRejected(
                f"line {number}: {name} is not an allowed tuning variable (allowed_variables.txt)"
            )
        if value and value != PLATFORM_FILE_VALUES.get(name) and not all(LITERAL_WORD.fullmatch(word) for word in value.split(" ")):
            allowed = " (or empty, or " + PLATFORM_FILE_VALUES[name] + ")" if name in PLATFORM_FILE_VALUES else ""
            raise ConfigRejected(
                f"line {number}: {name} value {value[:120]!r} is not a literal of letters, digits"
                f" and _ . , + - *{allowed}"
            )
        parsed.assignments.append(item)
    return parsed


def canonical(parsed: ParsedConfig) -> str:
    lines = [
        "# Canonical config.mk the evaluator rebuilt from the submitted output/config.mk:",
        "# the frozen design lines, then the accepted assignments in their order.",
    ]
    for name, value in FROZEN.items():
        lines.append(f"export {name} = {value}")
    for item in parsed.assignments:
        lines.append(f"export {item.name} {item.op} {item.value}".rstrip())
    return "\n".join(lines) + "\n"
