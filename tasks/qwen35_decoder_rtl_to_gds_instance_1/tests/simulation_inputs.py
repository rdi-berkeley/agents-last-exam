import re
import struct


ARGUMENTS = {"CFG": 2, "STALL": 5, "RESET": 1, "IDLE": 1, "POISON": 1,
             "LOADSM": 1, "SNAP": 1, "STEP": 4, "ABORT": 4, "END": 0}
STATE_WORDS = 6623232


def unsigned(text):
    if not re.fullmatch(r"(?:0[xX][0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)", text):
        raise ValueError(f"invalid unsigned integer {text!r}")
    base = 16 if text.lower().startswith("0x") else 8 if text.startswith("0") else 10
    value = int(text, base)
    if value > 0xffffffff:
        raise ValueError("integer exceeds uint32")
    return value


def validate_state(path):
    size = path.stat().st_size
    with path.open("rb") as stream:
        while stream.tell() < size:
            header = stream.read(8)
            if len(header) != 8:
                raise ValueError("truncated sparse-state header")
            address, count = struct.unpack("<II", header)
            if address + count > STATE_WORDS or count * 2 > size - stream.tell():
                raise ValueError("out-of-range or truncated sparse-state record")
            stream.seek(count * 2, 1)


def validate_case(case):
    try:
        commands = []
        for number, line in enumerate((case / "script.txt").read_text().splitlines(), 1):
            fields = line.split()
            if not fields or fields[0].startswith("#"):
                continue
            operation, arguments = fields[0], fields[1:]
            if operation not in ARGUMENTS or len(arguments) != ARGUMENTS[operation]:
                raise ValueError(f"invalid command/arity on line {number}")
            commands.append((operation, arguments))
        if not commands or commands[-1][0] != "END" or any(command[0] == "END" for command in commands[:-1]):
            raise ValueError("case must end with one END command")
        vocab = 248320
        expected_records = []
        for operation, arguments in commands:
            if operation in ("LOADSM", "SNAP"):
                state = case / arguments[0]
                if not state.resolve().is_relative_to(case.resolve()):
                    raise ValueError("sparse-state path leaves its case")
                validate_state(state)
                continue
            values = [unsigned(argument) for argument in arguments]
            if operation == "CFG":
                layers, vocab = values
                if not 1 <= layers <= 24 or not 1 <= vocab <= 248320:
                    raise ValueError("invalid model prefix")
            elif operation == "STALL" and any(value > 3 for value in values[:4]):
                raise ValueError("invalid stall level")
            elif operation in ("STEP", "ABORT"):
                if values[0] >= 248320 or values[1] > 1 or values[2] > 255:
                    raise ValueError("invalid token/sequence configuration")
                if operation == "STEP":
                    if values[3] > 1:
                        raise ValueError("invalid early-token flag")
                    expected_records.append(vocab)
        expected_size = sum(vocab * 2 + 12 for vocab in expected_records)
        expected = case / "exp.bin"
        if expected.stat().st_size != expected_size:
            raise ValueError(f"expected records need exactly {expected_size} bytes")
        with expected.open("rb") as stream:
            for vocab in expected_records:
                stream.seek(vocab * 2, 1)
                token = struct.unpack("<I", stream.read(4))[0]
                if token >= vocab:
                    raise ValueError("expected selected token is outside the output vocabulary")
                stream.seek(8, 1)
        return {"steps": len(expected_records), "expected_bytes": expected_size}
    except (OSError, UnicodeError, ValueError, struct.error) as error:
        raise RuntimeError(f"Trusted case is malformed: {case}: {error}") from error


def validate_suite(folder, expected_count):
    cases = sorted(path for path in folder.iterdir() if path.is_dir())
    if len(cases) != expected_count:
        raise RuntimeError(f"Trusted suite {folder} has unexpected case count {len(cases)}")
    for case in cases:
        validate_case(case)
    return cases


def instrument_testbench(source):
    replacements = {
        '#include "verilated.h"': '#include "verilated.h"\n#include "cycle_monitor.hpp"\nstatic CycleMonitor cycle_monitor;',
        '    bool idle_now = !in_flight;':
            '    bool idle_now = !in_flight;\n'
            '    if (const char* failure = CycleMonitor::violation(rst, in_flight, in_ready, ov)) finish_fail(failure);\n'
            '    if (const char* failure = cycle_monitor.position_violation(rst, in_valid && in_ready, top->pos)) finish_fail(failure);\n'
            '    cycle_monitor.sample(*top);',
        '    top->clk = 1; top->eval();':
            '    top->clk = 1; top->eval();\n'
            '    if (const char* failure = cycle_monitor.position_violation(rst, false, top->pos)) finish_fail(failure);',
        '            uint64_t eh; memcpy(&eh, &expv[exp_off + (size_t)cfg_vocab * 2 + 4], 8);':
            '            cycle_monitor.commit_position(cur_pos);\n'
            '            uint64_t eh; memcpy(&eh, &expv[exp_off + (size_t)cfg_vocab * 2 + 4], 8);',
        '        if (s.rfind("+case=", 0) == 0)':
            '        if (s == "+cycle_trace=1") cycle_monitor.enable();\n'
            '        if (s.rfind("+case=", 0) == 0)',
        '    printf("RESULT PASS checked_steps=':
            '    cycle_monitor.report();\n    printf("RESULT PASS checked_steps=',
        '    top = new Vqwendec_top;':
            '    Verilated::threadContextp()->threads(1);\n    top = new Vqwendec_top;',
    }
    for marker, replacement in replacements.items():
        if source.count(marker) != 1:
            raise RuntimeError(f"Unexpected trusted monitor source anchor: {marker}")
        source = source.replace(marker, replacement)
    return source
