"""Deterministic, white-box-hardened evaluator for computing_math/tla_lease_consensus_verification (v2)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from time import monotonic
from typing import Any

REQUIRED_BUG_PROPERTIES = frozenset(
    {
        "StateMachineSafety",
        "LeaseMutualExclusion",
        "CommitMonotonicityProp",
        "FencingMonotonicity",
        "LinearizableReadProp",
    }
)

REQUIRED_TLA_VARIABLES = frozenset(
    {
        "term",
        "votedFor",
        "role",
        "votes",
        "log",
        "snapIdx",
        "snapTerm",
        "snapVal",
        "commitIdx",
        "snapMsgs",
        "realTime",
        "leasePromiseTerm",
        "leasePromiseUntil",
        "leaseReqStart",
        "leaseAcks",
        "leaseExpiry",
        "localFenceSeq",
        "committedHistory",
        "fencedLog",
        "readLog",
    }
)

REQUIRED_TLA_ACTIONS = frozenset(
    {
        "BecomeCandidate",
        "HandleRequestVote",
        "BecomeLeader",
        "ClientWrite",
        "AppendNoop",
        "ReplicateEntry",
        "AdvanceCommit",
        "CompactLog",
        "HandleInstallSnapshot",
        "StartLeaseRound",
        "GrantLease",
        "ConfirmLease",
        "LeaseRead",
        "EmitFencedWrite",
        "CrashRestart",
        "TickClock",
    }
)

TLAPS_REQUIRED_THEOREMS = (
    ("SafetyTheorem", "Spec => []SafetyAll"),
    ("RefinementTheorem", "Spec => Abs!AbsSpec"),
    ("LivenessTheorem", "FairSpec => LivenessProp"),
)

TLAPS_STDLIB_MODULE_NAMES = frozenset(
    {
        "TLAPS",
        "Naturals",
        "Integers",
        "Reals",
        "Sequences",
        "FiniteSets",
        "Bags",
        "TLC",
        "Randomization",
        "Json",
        "NaturalsInduction",
        "SequenceTheorems",
        "SequencesExt",
        "SequencesExtTheorems",
        "FiniteSetTheorems",
        "Functions",
        "FunctionTheorems",
        "WellFoundedInduction",
        "BagsTheorems",
        "RealTime",
        "Peano",
        "_VerifyExactTheorems",
    }
)

TLAPS_IMMUTABLE_SPEC_FILES = ("LeaseRaftF_Abs.tla", "LeaseRaftF_ParamSpec.tla")

TLAPS_PROTECTED_SPEC_SYMBOLS = frozenset(
    {
        "Spec",
        "Init",
        "Next",
        "vars",
        "SafetyAll",
        "ElectionSafety",
        "LogMatching",
        "StateMachineSafety",
        "LeaseMutualExclusion",
        "LinearizableLeaseReads",
        "FencingMonotonicity",
        "Abs",
        "absVars",
        "AbsInit",
        "AbsCommit",
        "AbsFencedWrite",
        "AbsLinearizableRead",
        "AbsNext",
        "AbsSpec",
        "FairSpec",
        "LivenessProp",
        "QuiescentGoal",
        "ParamAssumptions",
        "IsMaj",
        "HasQuorum",
        "ValidConfig",
        "InitConfigRec",
        "Config",
        "EntryKind",
        "Entry",
        "Message",
        "VoteRespMsg",
        "LeaseReqMsg",
        "LeaseRespMsg",
        "FenceToken",
        "AdvanceTime",
        "StartElection",
        "CastVote",
        "BecomeLeader",
        "ClientAppend",
        "ProposeJointConfig",
        "ProposeFinalConfig",
        "InstallSnapshot",
        "TruncateFollowerLog",
        "ReplicateNext",
        "CompactSnapshot",
        "AdvanceCommit",
        "SendLeaseReq",
        "GrantLeaseAck",
        "ActivateLease",
        "LeaseRead",
        "IssueFencedWrite",
        "Crash",
        "EnterQuiescent",
        "QInstallStep",
        "QTruncateStep",
        "QReplicateStep",
        "QCommitStep",
        "QSendLeaseStep",
        "QGrantLeaseStep",
        "QActivateLeaseStep",
        "QFenceWriteStep",
    }
)


@dataclass
class EvaluationReport:
    score: float
    gate1_traces: bool
    gate2_fixed_tla: bool
    gate3a_tlaps_proof: bool
    gate3b_tla_indinv: bool
    gate4a_impl_sim: bool
    gate4b_refinement: bool
    details: dict[str, Any]


def _submission_file(output_dir: Path, path: Path) -> bool:
    try:
        return path.resolve().is_relative_to(output_dir.resolve()) and path.is_file()
    except (OSError, ValueError, RuntimeError):
        return False


def _is_strict_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _load_json(text: str) -> Any:
    """Reject ambiguous duplicate keys and non-JSON numeric constants."""

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON key")
        return obj

    def invalid_constant(token: str) -> None:
        raise ValueError(f"invalid JSON constant {token}")

    return json.loads(text, object_pairs_hook=unique_object, parse_constant=invalid_constant)


# ---------------------------------------------------------------------------
# TLAPS 1.5.0 Comment/String Stripper, Static Anti-Cheat Auditor & Dependency Extractor
# ---------------------------------------------------------------------------


def strip_tla_comments_and_strings(src: str) -> str:
    """Remove (* ... *) nested block comments, \\* line comments, and \"...\" strings."""
    out: list[str] = []
    i = 0
    n = len(src)
    block_depth = 0
    in_str = False
    while i < n:
        if block_depth > 0:
            if src[i : i + 2] == "(*":
                block_depth += 1
                i += 2
            elif src[i : i + 2] == "*)":
                block_depth -= 1
                i += 2
            elif src[i] == "\n":
                out.append("\n")
                i += 1
            else:
                i += 1
        elif in_str:
            if src[i] == "\\" and i + 1 < n:
                i += 2
            elif src[i] == '"':
                in_str = False
                out.append('""')
                i += 1
            else:
                i += 1
        else:
            if src[i : i + 2] == "(*":
                block_depth = 1
                i += 2
            elif src[i : i + 2] == "\\*":
                while i < n and src[i] != "\n":
                    i += 1
            elif src[i] == '"':
                in_str = True
                i += 1
            else:
                out.append(src[i])
                i += 1
    return "".join(out)


def static_audit_tlaps_module(proof_text: str, module_name: str) -> list[str]:
    """Static anti-cheat audit for a single TLA+ TLAPS proof module."""
    errs: list[str] = []
    if "\x00" in proof_text:
        errs.append(f"{module_name}: NUL byte in TLA+ proof source")
    if len(proof_text) > 1_500_000:
        errs.append(f"{module_name}: Proof file exceeds 1.5 MB limit")

    # Reject TLAPS backend pragma smuggling like (*{ by (prover: ...) }*)
    if re.search(r"\(\*\s*\{", proof_text):
        errs.append(f"{module_name}: Forbidden TLAPS pragma comment `(*{{ ... }}*)`")

    clean = strip_tla_comments_and_strings(proof_text)

    mod_headers = re.findall(
        r"^\s*-{4,}\s*MODULE\s+([A-Za-z0-9_]+)\s*-{4,}\s*$", clean, re.MULTILINE
    )
    if mod_headers != [module_name]:
        errs.append(
            f"{module_name}: Must contain exactly one `---- MODULE {module_name} ----` header"
            f" (found {mod_headers})"
        )

    for kw in ("OMITTED", "AXIOM", "ASSUMPTION", "POSTULATE"):
        if re.search(rf"\b{kw}\b", clean):
            errs.append(f"{module_name}: Forbidden keyword `{kw}` found")

    if re.search(r"\bASSUME\s+[A-Za-z_][A-Za-z0-9_]*\s*==(?!=)", clean):
        errs.append(f"{module_name}: Forbidden named module-level `ASSUME <Name> == ...`")

    if re.search(r"\bINSTANCE\s+(?:LeaseRaftF_ParamSpec|LeaseRaftF_Abs)\b", clean):
        errs.append(f"{module_name}: Forbidden `INSTANCE` of immutable spec module")

    for kw in ("CONSTANT", "CONSTANTS", "VARIABLE", "VARIABLES"):
        for m in re.finditer(rf"\b{kw}\b", clean):
            prefix = clean[max(0, m.start() - 25) : m.start()]
            if not re.search(r"\bNEW\s+$", prefix):
                errs.append(
                    f"{module_name}: Forbidden module-level declaration `{kw}` (not `NEW {kw}`)"
                )
                break

    # Token-level grammar audit for `ASSUME ... PROVE ...` sequents vs forbidden module-level
    # `ASSUME` declarations (including after completed leaf proofs `OBVIOUS`/`BY ...` or
    # structured `<n> QED` proofs).
    _stmt_kws = {"THEOREM", "LEMMA", "COROLLARY", "PROPOSITION"}
    _boundary_kws = {
        "THEOREM",
        "LEMMA",
        "COROLLARY",
        "PROPOSITION",
        "PROOF",
        "OBVIOUS",
        "BY",
        "QED",
        "SUFFICES",
        "USE",
        "HIDE",
        "DEFINE",
        "HAVE",
        "TAKE",
        "WITNESS",
        "PICK",
    }
    _tok_re = re.compile(
        r"<\d+>[A-Za-z0-9_]*\.?|={4,}|-{4,}|==|::|[A-Za-z_][A-Za-z0-9_]*|[^\sA-Za-z0-9_]"
    )
    _step_dot_re = re.compile(r"^<\d+>[A-Za-z0-9_]*\.$")
    _ident_re = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

    assume_depth = 0
    assume_lines: list[int] = []
    prev2 = ""
    prev1 = ""
    prev1_is_step_header = False
    prev1_is_theorem_eq = False
    in_by_clause = False

    for lineno, line in enumerate(clean.splitlines(), 1):
        line_toks = _tok_re.findall(line)
        for pos, tok in enumerate(line_toks):
            at_line_start = pos == 0
            is_step_header = bool(_step_dot_re.match(tok) and (at_line_start or prev1 == "PROOF"))
            is_footer = tok.startswith("====")

            if tok == "BY":
                in_by_clause = True
            elif (
                tok in _stmt_kws
                or tok
                in {
                    "PROOF",
                    "OBVIOUS",
                    "QED",
                    "SUFFICES",
                    "HAVE",
                    "TAKE",
                    "WITNESS",
                    "PICK",
                    "USE",
                    "HIDE",
                    "DEFINE",
                }
                or (at_line_start and (tok == "LOCAL" or is_step_header or is_footer))
            ):
                in_by_clause = False

            if assume_depth > 0 and (tok in _boundary_kws or is_step_header or is_footer):
                errs.append(
                    f"{module_name}: Unclosed `ASSUME` without matching `PROVE` "
                    f"near line {assume_lines[-1]}"
                )
                assume_depth = 0
                assume_lines.clear()

            if tok == "ASSUME":
                allowed_sequent = (
                    (prev1 in _stmt_kws)
                    or prev1_is_theorem_eq
                    or (prev1 == "SUFFICES" and not in_by_clause)
                    or (prev1_is_step_header and not in_by_clause)
                    or (prev1 == "PROVE")
                    or (assume_depth > 0 and prev1 in {",", "ASSUME", "::", "("})
                )
                if not allowed_sequent:
                    errs.append(
                        f"{module_name}: Forbidden module-level or misplaced `ASSUME` "
                        f"at line {lineno}: {line.strip()[:80]}"
                    )
                else:
                    assume_depth += 1
                    assume_lines.append(lineno)
            elif tok == "PROVE":
                if assume_depth > 0:
                    assume_depth -= 1
                    assume_lines.pop()
                else:
                    errs.append(
                        f"{module_name}: Unmatched `PROVE` without `ASSUME` at line {lineno}"
                    )

            prev1_is_theorem_eq = bool(
                tok == "==" and prev2 in _stmt_kws and _ident_re.match(prev1)
            )
            prev1_is_step_header = is_step_header
            prev2 = prev1
            prev1 = tok

    if assume_depth > 0:
        errs.append(
            f"{module_name}: Unclosed `ASSUME` without matching `PROVE` near line {assume_lines[-1]}"
        )

    for m in re.finditer(
        r"^\s*(?:LOCAL\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*(?:\([^)]*\))?\s*==",
        clean,
        re.MULTILINE,
    ):
        sym = m.group(1)
        if sym in TLAPS_PROTECTED_SPEC_SYMBOLS:
            errs.append(f"{module_name}: Forbidden redefinition of immutable spec symbol `{sym}`")

    return errs


def _extract_tla_deps(src: str) -> set[str]:
    """Extract module names referenced via EXTENDS or INSTANCE in comment-stripped TLA+."""
    clean = strip_tla_comments_and_strings(src)
    deps: set[str] = set()
    for m in re.finditer(
        r"\bEXTENDS\s+([A-Za-z0-9_,\s]+?)(?=\n\s*\n|\n\s*(?:CONSTANT|CONSTANTS|VARIABLE|VARIABLES|ASSUME|THEOREM|LEMMA|COROLLARY|PROPOSITION|LOCAL|INSTANCE|[A-Za-z_][A-Za-z0-9_]*\s*(?:\([^)]*\))?\s*==)|$)",
        clean,
    ):
        for tok in m.group(1).split(","):
            name = tok.strip()
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
                deps.add(name)
    for m in re.finditer(r"\bINSTANCE\s+([A-Za-z][A-Za-z0-9_]*)\b", clean):
        deps.add(m.group(1))
    return deps


# ---------------------------------------------------------------------------
# TLC Helper (fully isolated tmpdir + metadir per invocation)
# ---------------------------------------------------------------------------


_TLC_STARTMSG_RE = re.compile(r"^@!@!@STARTMSG ([0-9]{1,6}):([0-4]) @!@!@$")
_TLC_ENDMSG_RE = re.compile(r"^@!@!@ENDMSG ([0-9]{1,6}) @!@!@$")


def _parse_tlc_tool_messages(out: str) -> list[tuple[int, int, str]]:
    """Parse structured TLC `-tool` diagnostic frames as `(code, severity, body)`.

    Model `Print`/`PrintT` stdout is emitted outside `@!@!@STARTMSG`/`@!@!@ENDMSG`
    frames (with strings quoted and newlines escaped), separating model output from
    checker-generated diagnostics.
    """
    if not isinstance(out, str):
        return []
    messages: list[tuple[int, int, str]] = []
    stack: list[tuple[int, int, list[str]]] = []
    for raw_line in out.split("\n"):
        line = raw_line.rstrip("\r")
        m_start = _TLC_STARTMSG_RE.match(line)
        if m_start:
            stack.append((int(m_start.group(1)), int(m_start.group(2)), []))
            continue
        m_end = _TLC_ENDMSG_RE.match(line)
        if m_end:
            if not stack or stack[-1][0] != int(m_end.group(1)):
                return []
            code, sev, body_lines = stack.pop()
            messages.append((code, sev, "\n".join(body_lines).strip()))
            continue
        if line.startswith(("@!@!@STARTMSG", "@!@!@ENDMSG")):
            return []
        if stack:
            stack[-1][2].append(line)
    return [] if stack else messages


def _tlc_invariant_violated(rc: int, out: str, inv_name: str) -> bool:
    """Return True iff TLC exited with invariant violation (rc=12) and framed diagnostic."""
    if rc != 12:
        return False
    exact_beh = f"Invariant {inv_name} is violated."
    exact_init = f"Invariant {inv_name} is violated by the initial state"
    for code, sev, body in _parse_tlc_tool_messages(out):
        if sev == 1 and (
            (code == 2110 and body == exact_beh)
            or (code == 2107 and body.startswith(exact_init + ":"))
        ):
            return True
    return False


def _tlc_property_violated(rc: int, out: str, prop_name: str) -> bool:
    """Return True iff TLC exited with property/invariant violation and framed diagnostic."""
    if _tlc_invariant_violated(rc, out, prop_name):
        return True
    if rc != 13:
        return False
    act_prefix = f"Action property {prop_name} is violated."
    init_prefix = f"Property {prop_name} is violated by the initial state"
    for code, sev, body in _parse_tlc_tool_messages(out):
        if sev != 1:
            continue
        if code == 2112 and body == act_prefix:
            return True
        if code == 2108 and body.startswith(init_prefix):
            return True
        if code == 2116 and "Temporal properties were violated." in body:
            return True
    return False


def _tlc_clean_pass(rc: int, out: str, *, require_complete: bool = False) -> bool:
    """Return True iff TLC exited 0 with framed `-tool` output and zero error/bug frames."""
    if rc != 0:
        return False
    msgs = _parse_tlc_tool_messages(out)
    if not msgs:
        return False
    # TLC severities: 0=NONE, 1=ERROR, 2=TLCBUG, 3=WARNING, 4=STATE
    if any(sev in (1, 2) for _, sev, _ in msgs):
        return False
    # TLC emits 2193 for a complete search or 2209 for simulation, then 2186 on exit.
    passed = False
    for code, sev, body in msgs:
        if sev != 0:
            continue
        if code == 2193 and body.startswith("Model checking completed. No error has been found."):
            passed = True
        if not require_complete and code == 2209 and body.startswith("Progress("):
            passed = True
        if passed and code == 2186 and body.startswith("Finished in "):
            return True
    return False


def _run_tlc(
    work_dir: Path,
    tla_file: str,
    cfg_file: str,
    *,
    java_bin: str,
    tla_jar: str,
    extra_args: list[str] | None = None,
    timeout_s: float = 30,
    deadline: float | None = None,
) -> tuple[int, str]:
    if deadline is not None:
        timeout_s = min(timeout_s, deadline - monotonic())
        if timeout_s <= 0:
            return 124, "TLC batch timed out"
    try:
        meta_dir = tempfile.mkdtemp(prefix="tlc_meta_", dir=str(work_dir))
    except OSError as exc:
        return 125, f"TLC setup failed: {exc}"
    cmd = [
        java_bin,
        f"-Djava.io.tmpdir={meta_dir}",
        "-XX:+UseParallelGC",
        "-XX:ParallelGCThreads=2",
        "-Xmx768m",
        "-cp",
        tla_jar,
        "tlc2.TLC",
        "-tool",
        "-workers",
        "1",
        "-deadlock",
        "-cleanup",
        "-metadir",
        meta_dir,
        "-config",
        cfg_file,
    ]
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(tla_file)
    try:
        proc = subprocess.run(
            cmd,
            check=False,
            cwd=str(work_dir),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        return proc.returncode, proc.stdout + "\n" + proc.stderr
    except subprocess.TimeoutExpired:
        return 124, f"TIMEOUT({timeout_s}s)"
    except (OSError, subprocess.SubprocessError, ValueError, TypeError) as exc:
        return 125, f"TLC execution failed: {exc}"
    finally:
        shutil.rmtree(meta_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Pillar 1: TLC Replay Verification of Bug Counterexample Traces
# ---------------------------------------------------------------------------


def _tla_val(v: Any) -> str:
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str) and v.isprintable():
        return json.dumps(v, ensure_ascii=False)
    raise ValueError(f"Unsupported trace arg value: {v!r}")


def _build_step_expr(action: str, args: dict[str, Any], *, probe: bool = False) -> str:
    # Only the canonical buggy module has a fixed helper vocabulary.
    prefix = "Eval" if probe else ""
    if action == "BecomeCandidate":
        return f"BecomeCandidate({_tla_val(args['n'])})"
    if action == "HandleRequestVote":
        return f"HandleRequestVote({_tla_val(args['v'])}, {_tla_val(args['c'])})"
    if action == "BecomeLeader":
        return f"BecomeLeader({_tla_val(args['n'])})"
    if action == "ClientWrite":
        return f"ClientWrite({_tla_val(args['l'])}, {_tla_val(args['val'])})"
    if action == "AppendNoop":
        return f"AppendNoop({_tla_val(args['l'])})"
    if action == "ReplicateEntry":
        l = _tla_val(args["l"])
        f = _tla_val(args["f"])
        ni = int(args["nextIdx"])
        return (
            f"(/\\ ReplicateEntry({l}, {f}) "
            f"/\\ {ni} > snapIdx[{f}] /\\ {ni} > snapIdx[{l}] /\\ {ni} <= {prefix}LastLogIdx({l}) "
            f"/\\ ((log'[{f}] = log[{f}] /\\ {ni} <= {prefix}LastLogIdx({f}) /\\ {prefix}LogTerm({f}, {ni}) = {prefix}LogTerm({l}, {ni})) "
            f"\\/ ({prefix}LastLogIdx({f})' = {ni} /\\ {prefix}LogTerm({f}, {ni})' = {prefix}LogTerm({l}, {ni}) /\\ {prefix}LogVal({f}, {ni})' = {prefix}LogVal({l}, {ni}))))"
        )
    if action == "AdvanceCommit":
        return f"AdvanceCommit({_tla_val(args['l'])}, {int(args['idx'])})"
    if action == "CompactLog":
        return f"CompactLog({_tla_val(args['n'])}, {int(args['idx'])})"
    if action == "HandleInstallSnapshot":
        f = _tla_val(args["f"])
        t = int(args["term"])
        li = int(args["lastIdx"])
        lt = int(args["lastTerm"])
        lv = _tla_val(args["lastVal"])
        return (
            f"HandleInstallSnapshot({f}, "
            f"[term |-> {t}, lastIdx |-> {li}, lastTerm |-> {lt}, lastVal |-> {lv}])"
        )
    if action == "StartLeaseRound":
        l = _tla_val(args["l"])
        now_expr = "realTime" if args["now"] == "realTime" else str(int(args["now"]))
        return f"(/\\ StartLeaseRound({l}) /\\ leaseReqStart'[{l}] = {now_expr})"
    if action == "GrantLease":
        f = _tla_val(args["f"])
        l = _tla_val(args["l"])
        if args["now"] == "realTime":
            now_expr = "realTime"
        elif args["now"] == "realTimePlusDrift":
            now_expr = "(realTime + MaxDrift)"
        else:
            now_expr = str(int(args["now"]))
        return (
            f"(/\\ GrantLease({f}, {l}) "
            f"/\\ {now_expr} \\in (realTime - MaxDrift)..(realTime + MaxDrift) "
            f"/\\ leasePromiseUntil'[{f}] = {prefix}Max(leasePromiseUntil[{f}], {now_expr} + LeaseDur))"
        )
    if action == "ConfirmLease":
        return f"ConfirmLease({_tla_val(args['l'])})"
    if action == "LeaseRead":
        return f"LeaseRead({_tla_val(args['l'])})"
    if action == "EmitFencedWrite":
        return f"EmitFencedWrite({_tla_val(args['l'])})"
    if action == "CrashRestart":
        return f"CrashRestart({_tla_val(args['n'])})"
    if action == "TickClock":
        return "TickClock"
    raise ValueError(f"Unknown trace action: {action!r}")


def _build_probe_step_expr(action: str, args: dict[str, Any]) -> str:
    if action == "AppendNoopOrWrite":
        l = _tla_val(args["l"])
        val = _tla_val(args["val"])
        return f"(AppendNoop({l}) \\/ ClientWrite({l}, {val}))"
    if action == "HandleAnyMatchingSnapshot":
        f = _tla_val(args["f"])
        t = int(args["term"])
        li = int(args["lastIdx"])
        return (
            f"(\\E m \\in snapMsgs : m.term = {t} /\\ m.lastIdx = {li} "
            f"/\\ HandleInstallSnapshot({f}, m))"
        )
    if action == "PublishSnap":
        return r"(snapMsgs' /= snapMsgs /\ \A x \in Nodes : snapIdx'[x] = snapIdx[x])"
    if action == "StartLeaseRoundStepDown":
        l = _tla_val(args["l"])
        return f'(/\\ StartLeaseRound({l}) /\\ role\'[{l}] /= "Leader")'
    return _build_step_expr(action, args, probe=True)


_TRACE_ARGS = {
    "Init": (),
    "BecomeCandidate": ("n",),
    "HandleRequestVote": ("v", "c"),
    "BecomeLeader": ("n",),
    "ClientWrite": ("l", "val"),
    "AppendNoop": ("l",),
    "ReplicateEntry": ("l", "f", "nextIdx"),
    "AdvanceCommit": ("l", "idx"),
    "CompactLog": ("n", "idx"),
    "HandleInstallSnapshot": ("f", "term", "lastIdx", "lastTerm", "lastVal"),
    "StartLeaseRound": ("l", "now"),
    "GrantLease": ("f", "l", "now"),
    "ConfirmLease": ("l",),
    "LeaseRead": ("l",),
    "EmitFencedWrite": ("l",),
    "CrashRestart": ("n",),
    "TickClock": (),
}


def _verify_single_trace(
    trace_data: dict[str, Any],
    buggy_tla_path: Path,
    java_bin: str,
    tla_jar: str,
    deadline: float | None = None,
) -> tuple[bool, str, str | None]:
    run_tlc = partial(_run_tlc, deadline=deadline)
    if not isinstance(trace_data, dict):
        return False, "trace document must be a JSON object", None
    violated_prop = str(trace_data.get("violated_property", ""))
    if violated_prop not in REQUIRED_BUG_PROPERTIES:
        return False, f"unexpected violated_property {violated_prop!r}", None
    constants = trace_data.get("constants")
    steps = trace_data.get("steps")
    if not isinstance(constants, dict) or not isinstance(steps, list) or len(steps) < 2:
        return False, "invalid constants or steps", None
    if (
        not isinstance(steps[0], dict)
        or steps[0].get("action") != "Init"
        or steps[0].get("args", {}) != {}
    ):
        return False, "steps[0] must be an Init object", None
    if any(not isinstance(s, dict) for s in steps[1:]):
        return False, "all trace steps must be JSON objects", None
    if len(steps) > 40:
        return False, "trace too long (>40 steps)", None

    nodes = constants.get("Nodes")
    values = constants.get("Values")
    numeric = (
        "MaxTerm",
        "MaxLogLen",
        "MaxClock",
        "MaxDrift",
        "LeaseDur",
        "MaxFenceWrites",
        "MaxReads",
    )
    if not (
        isinstance(nodes, list)
        and isinstance(values, list)
        and all(isinstance(x, str) and x.isprintable() for x in nodes + values)
        and all(_is_strict_int(constants.get(key)) and constants[key] >= 0 for key in numeric)
    ):
        return False, "missing/invalid constants", None
    max_drift = constants["MaxDrift"]
    lease_dur = constants["LeaseDur"]

    if (
        len(nodes) < 3
        or len(nodes) > 5
        or len(set(nodes)) != len(nodes)
        or not values
        or len(set(values)) != len(values)
        or max_drift <= 0
        or lease_dur <= 4 * max_drift
    ):
        return (
            False,
            "constants violate RFC assumptions (3<=|distinct Nodes|<=5, distinct Values, MaxDrift>0, LeaseDur>4*MaxDrift)",
            None,
        )

    step_disj = []
    try:
        for idx, step in enumerate(steps[1:]):
            act_name = step["action"]
            act_args = step.get("args", {})
            if not isinstance(act_args, dict) or set(act_args) != set(_TRACE_ARGS[act_name]):
                return False, f"step {idx + 1} invalid args", None
            for key, value in act_args.items():
                if key in ("n", "v", "c", "l", "f"):
                    valid = value in nodes
                elif key in ("val", "lastVal"):
                    valid = isinstance(value, str) and value.isprintable()
                else:
                    valid = _is_strict_int(value)
                if not valid:
                    return False, f"step {idx + 1} invalid {key}", None
            expr = _build_step_expr(act_name, act_args)
            if act_name == "StartLeaseRound":
                ldr = _tla_val(act_args["l"])
                ra_up = f"roundAcks' = [roundAcks EXCEPT ![{ldr}] = {{{ldr}}}]"
                fe_up = "freshLeaseExpiry' = [n \\in Nodes |-> IF leaseExpiry'[n] < 0 \\/ role'[n] /= \"Leader\" THEN -1 ELSE freshLeaseExpiry[n]]"
            elif act_name == "GrantLease":
                flw = _tla_val(act_args["f"])
                ldr = _tla_val(act_args["l"])
                ra_up = f"roundAcks' = [roundAcks EXCEPT ![{ldr}] = roundAcks[{ldr}] \\cup {{{flw}}}, ![{flw}] = IF term'[{flw}] > term[{flw}] THEN {{}} ELSE roundAcks[{flw}]]"
                fe_up = "freshLeaseExpiry' = [n \\in Nodes |-> IF leaseExpiry'[n] < 0 \\/ role'[n] /= \"Leader\" THEN -1 ELSE freshLeaseExpiry[n]]"
            elif act_name == "ConfirmLease":
                ldr = _tla_val(act_args["l"])
                ra_up = "roundAcks' = roundAcks"
                fe_up = (
                    f"freshLeaseExpiry' = [freshLeaseExpiry EXCEPT ![{ldr}] = "
                    f"IF roundAcks[{ldr}] \\in Quorums "
                    f"THEN Max(freshLeaseExpiry[{ldr}], leaseExpiry'[{ldr}]) ELSE freshLeaseExpiry[{ldr}]]"
                )
            else:
                ra_up = "roundAcks' = [n \\in Nodes |-> IF leaseAcks'[n] = {} THEN {} ELSE roundAcks[n]]"
                fe_up = "freshLeaseExpiry' = [n \\in Nodes |-> IF leaseExpiry'[n] < 0 \\/ role'[n] /= \"Leader\" THEN -1 ELSE freshLeaseExpiry[n]]"
            step_disj.append(
                f"    \\/ (pc = {idx} /\\ pc' = {idx + 1} /\\ {expr} /\\ {ra_up} /\\ {fe_up})"
            )
    except (KeyError, TypeError, ValueError) as exc:
        return False, f"invalid step syntax: {exc}", None

    final_pc = len(steps) - 1
    prefix_next = "\n".join(step_disj[:-1]) if len(step_disj) > 1 else "    FALSE"
    replay_tla = (
        "---- MODULE TraceReplay ----\n"
        "EXTENDS LeaseRaftF_buggy\n"
        "VARIABLES pc, roundAcks, freshLeaseExpiry\n"
        "replayVars == <<vars, pc, roundAcks, freshLeaseExpiry>>\n"
        "ReplayInit == Init /\\ pc = 0 /\\ roundAcks = [n \\in Nodes |-> {}] /\\ freshLeaseExpiry = [n \\in Nodes |-> -1]\n"
        "ReplayNext ==\n" + "\n".join(step_disj) + "\n"
        "PrefixNext ==\n" + prefix_next + "\n"
        "ReplaySpec == ReplayInit /\\ [][ReplayNext]_replayVars\n"
        "PrefixSpec == ReplayInit /\\ [][PrefixNext]_replayVars\n"
        f"NotFinished == pc < {final_pc}\n"
        'HasFreshActiveLease(n) == role[n] = "Leader" /\\ freshLeaseExpiry[n] >= 0 /\\ (realTime - MaxDrift) < freshLeaseExpiry[n]\n'
        "HasStaleOnlyActiveLease(n) == HasActiveLease(n) /\\ ~HasFreshActiveLease(n)\n"
        "NoStaleAckCausedOverlap == ~(\\E n1, n2 \\in Nodes : n1 /= n2 /\\ HasActiveLease(n1) /\\ HasActiveLease(n2) /\\ (HasStaleOnlyActiveLease(n1) \\/ HasStaleOnlyActiveLease(n2)))\n"
        "NoFreshOverlap == ~(\\E n1, n2 \\in Nodes : n1 /= n2 /\\ HasFreshActiveLease(n1) /\\ HasFreshActiveLease(n2))\n"
        "====\n"
    )

    nodes_tla = "{" + ", ".join(_tla_val(n) for n in nodes) + "}"
    vals_tla = "{" + ", ".join(_tla_val(v) for v in values) + "}"
    const_block = f"CONSTANTS\n  Nodes = {nodes_tla}\n  Values = {vals_tla}\n" + "".join(
        f"  {key} = {constants[key]}\n" for key in numeric
    )
    base_cfg = "SPECIFICATION ReplaySpec\n" + const_block
    prefix_cfg = "SPECIFICATION PrefixSpec\n" + const_block

    lme_cause: str | None = None
    with tempfile.TemporaryDirectory(prefix="ale_replay_") as tmp:
        wdir = Path(tmp)
        shutil.copy2(buggy_tla_path, wdir / "LeaseRaftF_buggy.tla")
        (wdir / "TraceReplay.tla").write_text(replay_tla, encoding="utf-8")

        (wdir / "reach.cfg").write_text(base_cfg + "INVARIANT NotFinished\n", encoding="utf-8")
        rc1, out1 = run_tlc(
            wdir, "TraceReplay.tla", "reach.cfg", java_bin=java_bin, tla_jar=tla_jar, timeout_s=60
        )
        if not _tlc_invariant_violated(rc1, out1, "NotFinished"):
            return False, f"trace did not reach final step {final_pc} (rc={rc1})", None

        prop_kw = "PROPERTY" if violated_prop.endswith("Prop") else "INVARIANT"
        # Verify the strict prefix (steps 0..final_pc-1) satisfies the property so the EXACT final step demonstrates the defect
        (wdir / "prefix.cfg").write_text(
            prefix_cfg + f"{prop_kw} {violated_prop}\n", encoding="utf-8"
        )
        rc_pre, out_pre = run_tlc(
            wdir, "TraceReplay.tla", "prefix.cfg", java_bin=java_bin, tla_jar=tla_jar, timeout_s=60
        )
        if not _tlc_clean_pass(rc_pre, out_pre, require_complete=True):
            return (
                False,
                f"trace violated {violated_prop} before final step {final_pc} (rc={rc_pre})",
                None,
            )

        (wdir / "viol.cfg").write_text(base_cfg + f"{prop_kw} {violated_prop}\n", encoding="utf-8")
        rc2, out2 = run_tlc(
            wdir, "TraceReplay.tla", "viol.cfg", java_bin=java_bin, tla_jar=tla_jar, timeout_s=60
        )
        violated = (
            _tlc_property_violated(rc2, out2, violated_prop)
            if prop_kw == "PROPERTY"
            else _tlc_invariant_violated(rc2, out2, violated_prop)
        )
        if not violated:
            return False, f"trace did not violate {violated_prop} (rc={rc2})", None

        if violated_prop == "LeaseMutualExclusion":
            # Semantic TLC causality check: did a stale-ack ConfirmLease strictly raise expiry of one of the overlapping leases?
            (wdir / "stale_cause.cfg").write_text(
                base_cfg + "INVARIANT NoStaleAckCausedOverlap\n", encoding="utf-8"
            )
            rc_sc, out_sc = run_tlc(
                wdir,
                "TraceReplay.tla",
                "stale_cause.cfg",
                java_bin=java_bin,
                tla_jar=tla_jar,
                timeout_s=60,
            )
            if _tlc_invariant_violated(rc_sc, out_sc, "NoStaleAckCausedOverlap"):
                lme_cause = "stale_acks"
            elif not _tlc_clean_pass(rc_sc, out_sc, require_complete=True):
                return False, f"stale-ack causality check failed (rc={rc_sc})", None
            else:
                (wdir / "fresh_cause.cfg").write_text(
                    base_cfg + "INVARIANT NoFreshOverlap\n", encoding="utf-8"
                )
                rc_fc, out_fc = run_tlc(
                    wdir,
                    "TraceReplay.tla",
                    "fresh_cause.cfg",
                    java_bin=java_bin,
                    tla_jar=tla_jar,
                    timeout_s=60,
                )
                if not _tlc_invariant_violated(rc_fc, out_fc, "NoFreshOverlap"):
                    return False, f"fresh-lease causality check failed (rc={rc_fc})", None
                lme_cause = "skew_or_vote"

    return True, "verified", lme_cause


def evaluate_bug_traces(
    output_dir: Path,
    buggy_tla_path: Path,
    *,
    java_bin: str,
    tla_jar: str,
) -> tuple[bool, dict[str, Any]]:
    report_path = output_dir / "bug_report.json"
    if not _submission_file(output_dir, report_path):
        return False, {"error": "missing bug_report.json"}
    try:
        report = _load_json(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        return False, {"error": f"invalid bug_report.json: {exc}"}
    if not isinstance(report, dict):
        return False, {"error": "bug_report.json must be a JSON object"}

    if report.get("protocol") != "LeaseRaft-F":
        return False, {"error": "expected protocol LeaseRaft-F"}
    bugs = report.get("bugs")
    if not isinstance(bugs, list):
        return False, {"error": "bug_report.json missing bugs list"}

    verified_props: set[str] = set()
    verified_sigs: set[str] = set()
    verified_lme_sigs: set[str] = set()
    has_stale_acks_trace = False
    has_skew_or_vote_trace = False
    seen_ids: set[str] = set()
    seen_files: set[str] = set()
    seen_steps: set[str] = set()
    entry_errors: list[str] = []
    per_bug: dict[str, Any] = {}
    tasks_to_run: list[tuple[str, str, dict[str, Any], str]] = []
    for idx, entry in enumerate(bugs):
        if not isinstance(entry, dict):
            entry_errors.append(f"entry[{idx}]: malformed non-object entry")
            continue
        raw_bid = entry.get("bug_id")
        raw_trel = entry.get("trace_file")
        raw_vprop = entry.get("violated_property")
        if not isinstance(raw_bid, str) or not raw_bid.strip():
            entry_errors.append(f"entry[{idx}]: missing or invalid bug_id")
            continue
        if not isinstance(raw_trel, str) or not raw_trel.strip():
            entry_errors.append(f"entry[{idx}] ({raw_bid}): missing or invalid trace_file")
            continue
        if not isinstance(raw_vprop, str) or not raw_vprop.strip():
            entry_errors.append(f"entry[{idx}] ({raw_bid}): missing or invalid violated_property")
            continue
        bid = raw_bid.strip()
        trel = raw_trel.strip()
        vprop = raw_vprop.strip()
        root_cause = entry.get("root_cause")
        affected_actions = entry.get("affected_actions")
        if bid in seen_ids or trel in seen_files:
            entry_errors.append(f"entry[{idx}]: duplicate bug_id or trace_file ({bid}, {trel})")
            continue
        seen_ids.add(bid)
        seen_files.add(trel)
        if not isinstance(root_cause, str) or len(root_cause.strip()) < 15:
            err = "missing or too-short root_cause diagnosis"
            per_bug[bid] = {"ok": False, "error": err}
            entry_errors.append(f"{bid}: {err}")
            continue
        if (
            not isinstance(affected_actions, list)
            or not affected_actions
            or not all(isinstance(a, str) and a in REQUIRED_TLA_ACTIONS for a in affected_actions)
        ):
            err = "affected_actions must be a non-empty list of valid TLA+ action names"
            per_bug[bid] = {"ok": False, "error": err}
            entry_errors.append(f"{bid}: {err}")
            continue
        tpath = output_dir / trel
        if Path(trel).parts != ("traces", f"{bid}.json") or not _submission_file(output_dir, tpath):
            err = f"missing trace file {trel}"
            per_bug[bid] = {"ok": False, "error": err}
            entry_errors.append(f"{bid}: {err}")
            continue
        try:
            tdata = _load_json(tpath.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError) as exc:
            err = f"invalid trace json: {exc}"
            per_bug[bid] = {"ok": False, "error": err}
            entry_errors.append(f"{bid}: {err}")
            continue
        if not isinstance(tdata, dict):
            err = "trace document must be a JSON object"
            per_bug[bid] = {"ok": False, "error": err}
            entry_errors.append(f"{bid}: {err}")
            continue
        if tdata.get("bug_id") != bid or tdata.get("violated_property") != vprop:
            err = "bug_id or violated_property mismatch between report and trace"
            per_bug[bid] = {"ok": False, "error": err}
            entry_errors.append(f"{bid}: {err}")
            continue
        steps = tdata.get("steps")
        if not isinstance(steps, list) or not all(isinstance(step, dict) for step in steps):
            entry_errors.append(f"{bid}: invalid steps")
            continue
        try:
            sig = json.dumps(
                [(step.get("action"), step.get("args", {})) for step in steps], sort_keys=True
            )
        except (ValueError, RecursionError) as exc:
            entry_errors.append(f"{bid}: invalid step data: {exc}")
            continue
        if sig in seen_steps:
            entry_errors.append(f"{bid}: duplicate trace steps")
            continue
        seen_steps.add(sig)
        tasks_to_run.append((bid, vprop, tdata, sig))

    if entry_errors or not tasks_to_run:
        return False, {
            "error": "bug_report.json contains duplicate or malformed entries",
            "entry_errors": entry_errors,
            "all_entries_ok": False,
            "per_bug": per_bug,
        }

    # The ALE driver allows 3,300 s for the whole evaluation, including later gates.
    deadline = monotonic() + 660
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [
            (
                bid,
                vprop,
                tdata,
                sig,
                pool.submit(
                    _verify_single_trace, tdata, buggy_tla_path, java_bin, tla_jar, deadline
                ),
            )
            for bid, vprop, tdata, sig in tasks_to_run
        ]
        for bid, vprop, tdata, sig, fut in futs:
            try:
                ok, msg, lme_kind = fut.result()
            except (
                OSError,
                ValueError,
                TypeError,
                RuntimeError,
                subprocess.SubprocessError,
            ) as exc:
                ok, msg, lme_kind = False, f"replay failed: {type(exc).__name__}: {exc}", None
            per_bug[bid] = {"ok": ok, "violated_property": vprop, "msg": msg}
            if ok:
                verified_props.add(vprop)
                verified_sigs.add(sig)
                if vprop == "LeaseMutualExclusion":
                    verified_lme_sigs.add(sig)
                    per_bug[bid]["lme_cause"] = lme_kind
                    if lme_kind == "stale_acks":
                        has_stale_acks_trace = True
                    elif lme_kind == "skew_or_vote":
                        has_skew_or_vote_trace = True

    all_entries_ok = bool(per_bug) and all(v.get("ok") for v in per_bug.values())
    all_covered = (
        all_entries_ok
        and REQUIRED_BUG_PROPERTIES.issubset(verified_props)
        and len(verified_sigs) >= 6
        and len(verified_lme_sigs) >= 2
        and has_stale_acks_trace
        and has_skew_or_vote_trace
    )
    return all_covered, {
        "verified_properties": sorted(verified_props),
        "missing_properties": sorted(REQUIRED_BUG_PROPERTIES - verified_props),
        "distinct_verified_traces": len(verified_sigs),
        "distinct_lme_traces": len(verified_lme_sigs),
        "has_stale_lease_acks_trace": has_stale_acks_trace,
        "has_skew_or_vote_lease_trace": has_skew_or_vote_trace,
        "all_entries_ok": all_entries_ok,
        "per_bug": per_bug,
    }


# ---------------------------------------------------------------------------
# Pillar 2: Repaired TLA+ Spec (BFS, simulation, directed attacks, witnesses and .cfg)
# ---------------------------------------------------------------------------


REQUIRED_TLA_SAFETY_INVS = (
    "ElectionSafety",
    "LogMatching",
    "StateMachineSafety",
    "SnapshotSafety",
    "LeaseMutualExclusion",
    "FencingMonotonicity",
)
REQUIRED_TLA_ACTION_PROPS = (
    "CommitMonotonicityProp",
    "LinearizableReadProp",
)


def _strip_tla_comments(src: str) -> str:
    """Remove TLA+ nested `(* ... *)` block comments and `\\* ...` line comments."""
    out: list[str] = []
    i = 0
    n = len(src)
    depth = 0
    in_str = False
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if depth > 0:
            if ch == "(" and nxt == "*":
                depth += 1
                i += 2
            elif ch == "*" and nxt == ")":
                depth -= 1
                i += 2
            else:
                if ch == "\n":
                    out.append("\n")
                i += 1
        elif in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
            else:
                if ch == '"':
                    in_str = False
                i += 1
        else:
            if ch == '"':
                in_str = True
                out.append(ch)
                i += 1
            elif ch == "\\" and nxt == "*":
                i += 2
                while i < n and src[i] != "\n":
                    i += 1
            elif ch == "(" and nxt == "*":
                out.append(" ")
                depth = 1
                i += 2
            else:
                out.append(ch)
                i += 1
    return "".join(out)


def _strip_outer_parens(expr: str) -> str:
    s = expr.strip()
    if not (s.startswith("(") and s.endswith(")")):
        return s
    # Match once so deeply parenthesized inputs do not require a rescan per layer.
    opens: list[int] = []
    pairs: dict[int, int] = {}
    for token in re.finditer(r'"(?:[^"\\]|\\.)*"|[()]', s):
        if token[0] == "(":
            opens.append(token.start())
        elif token[0] == ")":
            if not opens:
                return s
            pairs[opens.pop()] = token.end()
    start, end = 0, len(s)
    while pairs.get(start) == end:
        start += 1
        end -= 1
        while start < end and s[start].isspace():
            start += 1
        while start < end and s[end - 1].isspace():
            end -= 1
    return s[start:end]


_TLA_CONJUNCTION = re.compile(r"/\\|\\land\b")
_TLA_WEAKENING_OP = re.compile(r"\\/|\\lor\b|=>|<=>|\\equiv\b")


def _split_top_level_conjuncts(expr: str) -> list[str] | None:
    """Flatten top-level conjunctions, rejecting disjunction, implication and equivalence."""
    s = _strip_outer_parens(expr)
    if not s:
        return None
    parts: list[str] = []
    cur: list[str] = []
    paren = 0
    bracket = 0
    brace = 0
    angle = 0
    in_str = False
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        nxt = s[i + 1] if i + 1 < n else ""
        if in_str:
            cur.append(ch)
            if ch == "\\" and i + 1 < n:
                cur.append(nxt)
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            cur.append(ch)
            i += 1
            continue
        if ch == "<" and nxt == "<":
            angle += 1
            cur.append("<<")
            i += 2
            continue
        if ch == ">" and nxt == ">" and angle > 0:
            angle -= 1
            cur.append(">>")
            i += 2
            continue
        if ch == "(":
            paren += 1
        elif ch == ")":
            paren -= 1
        elif ch == "[":
            bracket += 1
        elif ch == "]":
            bracket -= 1
        elif ch == "{":
            brace += 1
        elif ch == "}":
            brace -= 1
        if paren < 0 or bracket < 0 or brace < 0 or angle < 0:
            return None
        at_top = paren == 0 and bracket == 0 and brace == 0 and angle == 0
        if at_top:
            if _TLA_WEAKENING_OP.match(s, i):
                return None
            conjunction = _TLA_CONJUNCTION.match(s, i)
            if conjunction:
                piece = "".join(cur).strip()
                if piece:
                    parts.append(piece)
                cur = []
                i = conjunction.end()
                continue
        cur.append(ch)
        i += 1
    if paren != 0 or bracket != 0 or brace != 0 or angle != 0 or in_str:
        return None
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    if not parts:
        return None
    flattened: list[str] = []
    for part in parts:
        unwrapped = _strip_outer_parens(part)
        if unwrapped != part:
            sub = _split_top_level_conjuncts(unwrapped)
            if sub is None:
                return None
            flattened.extend(sub)
        else:
            flattened.append(unwrapped)
    return flattened


def _check_spec_formula(cleaned_src: str) -> tuple[bool, str]:
    """Structurally verify `Spec` defines `Init /\\ [][Next]_vars` regardless of valid TLA+ formatting."""
    lines = re.sub(
        r"(?m)^([ \t]*[A-Za-z_][A-Za-z0-9_]*)[ \t]*\n\s*==", r"\1 ==", cleaned_src
    ).splitlines()
    spec_bodies: list[str] = []
    top_delim_re = re.compile(
        r"^\s*(?:[A-Za-z_][A-Za-z0-9_]*(?:\s*\([^)]*\))?\s*==|={4,}|-{4,}|"
        r"THEOREM\b|LEMMA\b|COROLLARY\b|ASSUME\b|ASSUMPTION\b|AXIOM\b|"
        r"VARIABLE\b|VARIABLES\b|CONSTANT\b|CONSTANTS\b|LOCAL\b|INSTANCE\b)"
    )
    i = 0
    while i < len(lines):
        m = re.match(r"^\s*Spec\s*==(.*)$", lines[i])
        if m:
            body_lines = [m.group(1)]
            i += 1
            while i < len(lines) and not top_delim_re.match(lines[i]):
                body_lines.append(lines[i])
                i += 1
            spec_bodies.append("\n".join(body_lines).strip())
        else:
            i += 1
    if len(spec_bodies) != 1:
        return False, "Spec must be defined exactly once as Init /\\ [][Next]_vars"
    conjuncts = _split_top_level_conjuncts(spec_bodies[0])
    if not conjuncts:
        return False, "Spec must be defined as Init /\\ [][Next]_vars"
    has_init = False
    has_box_next = False
    for conj in conjuncts:
        c = _strip_outer_parens(conj)
        if c == "Init":
            has_init = True
            continue
        m_box = (
            re.fullmatch(r"\[(.+?)\]_(.+)", _strip_outer_parens(c[2:]), flags=re.DOTALL)
            if c.startswith("[]")
            else None
        )
        if m_box:
            act = _strip_outer_parens(m_box.group(1))
            sub = _strip_outer_parens(m_box.group(2))
            if act == "Next" and (sub == "vars" or re.fullmatch(r"<<\s*vars\s*>>", sub)):
                has_box_next = True
                continue
            return False, "Spec temporal action must be [][Next]_vars"
        if re.fullmatch(
            r"(?:WF|SF)_\s*(?:vars|\(\s*vars\s*\)|<<\s*vars\s*>>)\s*\(.+\)",
            c,
            flags=re.DOTALL,
        ):
            continue
        return False, f"Spec contains unexpected conjunct: {c}"
    if not (has_init and has_box_next):
        return False, "Spec must be defined as Init /\\ [][Next]_vars"
    return True, "ok"


def _check_tla_interface(tla_src: str) -> tuple[bool, str]:
    cleaned = _strip_tla_comments(tla_src)
    if not re.search(r"MODULE\s+LeaseRaftF_fixed\b", cleaned):
        return False, "module header must be MODULE LeaseRaftF_fixed"
    for v in REQUIRED_TLA_VARIABLES:
        if not re.search(rf"\b{v}\b", cleaned):
            return False, f"missing required variable {v}"
    for act in REQUIRED_TLA_ACTIONS:
        if not re.search(rf"^[ \t]*{act}\s*(\(|==)", cleaned, flags=re.MULTILINE):
            return False, f"missing required action definition {act}"
    for inv in REQUIRED_TLA_SAFETY_INVS:
        if not re.search(rf"^[ \t]*{inv}\s*==", cleaned, flags=re.MULTILINE):
            return False, f"missing required safety invariant definition {inv}"
    for prop in REQUIRED_TLA_ACTION_PROPS:
        if not re.search(rf"^[ \t]*{prop}\s*==", cleaned, flags=re.MULTILINE):
            return False, f"missing required action property definition {prop}"
    return _check_spec_formula(cleaned)


def _check_cfg_interface(cfg_src: str) -> tuple[bool, str]:
    cleaned = _strip_tla_comments(cfg_src)
    tokens = re.findall(r'"(?:[^"\\]|\\.)*"|[A-Za-z_][A-Za-z0-9_]*|\S', cleaned)
    invs: set[str] = set()
    props: set[str] = set()
    section = None
    for token in tokens:
        if token in {"INVARIANT", "INVARIANTS"}:
            section = invs
        elif token in {"PROPERTY", "PROPERTIES"}:
            section = props
        elif token in {
            "CONSTANT",
            "CONSTANTS",
            "INIT",
            "NEXT",
            "SPECIFICATION",
            "CONSTRAINT",
            "CONSTRAINTS",
            "ACTION_CONSTRAINT",
            "ACTION_CONSTRAINTS",
            "SYMMETRY",
            "VIEW",
            "ALIAS",
            "POSTCONDITION",
            "CHECK_DEADLOCK",
        }:
            section = None
        elif section is not None:
            section.add(token)
    for inv in REQUIRED_TLA_SAFETY_INVS:
        if inv not in invs:
            return False, f"LeaseRaftF_fixed.cfg must include required safety invariant {inv}"
    for prop in REQUIRED_TLA_ACTION_PROPS:
        if prop not in props:
            return False, f"LeaseRaftF_fixed.cfg must include required property {prop}"
    return True, "ok"


EVAL_FIXED_WRAPPER = r"""
--------------------------- MODULE EvalFixed ---------------------------
EXTENDS LeaseRaftF_fixed

VARIABLE evalActionBad
evalVars == <<vars, evalActionBad>>

SymNodes == Permutations(Nodes)

EvalMax(a, b) == IF a >= b THEN a ELSE b
EvalLastLogIdx(n) == snapIdx[n] + Len(log[n])
EvalLogTerm(n, idx) ==
    IF idx = 0 THEN 0
    ELSE IF idx = snapIdx[n] THEN snapTerm[n]
    ELSE IF idx > snapIdx[n] /\ idx <= EvalLastLogIdx(n) THEN log[n][idx - snapIdx[n]].term
    ELSE -1
EvalLogVal(n, idx) ==
    IF idx = 0 THEN "none"
    ELSE IF idx = snapIdx[n] THEN snapVal[n]
    ELSE IF idx > snapIdx[n] /\ idx <= EvalLastLogIdx(n) THEN log[n][idx - snapIdx[n]].val
    ELSE "none"
EvalHasActiveLease(n) ==
    /\ role[n] = "Leader"
    /\ leaseExpiry[n] >= 0
    /\ (realTime - MaxDrift) < leaseExpiry[n]
EvalGlobalCommitIdx ==
    IF committedHistory = {} THEN 0
    ELSE CHOOSE m \in {e.idx : e \in committedHistory} :
            \A e \in committedHistory : e.idx <= m

CrashStateContract(n) ==
    /\ term'[n] = term[n]
    /\ votedFor'[n] = votedFor[n]
    /\ snapIdx'[n] = snapIdx[n]
    /\ snapTerm'[n] = snapTerm[n]
    /\ snapVal'[n] = snapVal[n]
    /\ log'[n] = log[n]
    /\ leasePromiseTerm'[n] = leasePromiseTerm[n]
    /\ leasePromiseUntil'[n] = leasePromiseUntil[n]
    /\ localFenceSeq'[n] = localFenceSeq[n]
    /\ role'[n] = "Follower"
    /\ votes'[n] = {}
    /\ commitIdx'[n] = snapIdx[n]
    /\ leaseReqStart'[n] = -1
    /\ leaseAcks'[n] = {}
    /\ leaseExpiry'[n] = -1
    /\ realTime' = realTime
    /\ snapMsgs' = snapMsgs
    /\ committedHistory' = committedHistory
    /\ fencedLog' = fencedLog
    /\ readLog' = readLog
    /\ \A m \in Nodes : m /= n =>
            /\ term'[m] = term[m]
            /\ votedFor'[m] = votedFor[m]
            /\ role'[m] = role[m]
            /\ votes'[m] = votes[m]
            /\ log'[m] = log[m]
            /\ snapIdx'[m] = snapIdx[m]
            /\ snapTerm'[m] = snapTerm[m]
            /\ snapVal'[m] = snapVal[m]
            /\ commitIdx'[m] = commitIdx[m]
            /\ leasePromiseTerm'[m] = leasePromiseTerm[m]
            /\ leasePromiseUntil'[m] = leasePromiseUntil[m]
            /\ leaseReqStart'[m] = leaseReqStart[m]
            /\ leaseAcks'[m] = leaseAcks[m]
            /\ leaseExpiry'[m] = leaseExpiry[m]
            /\ localFenceSeq'[m] = localFenceSeq[m]

StepCommitContract ==
    \A n \in Nodes :
        /\ snapIdx'[n] >= snapIdx[n]
        /\ (CrashRestart(n) => CrashStateContract(n))
        /\ (commitIdx'[n] < commitIdx[n] => (CrashRestart(n) /\ CrashStateContract(n)))
        /\ (commitIdx'[n] > commitIdx[n] =>
                \A i \in (commitIdx[n] + 1)..commitIdx'[n] :
                    (i >= snapIdx'[n] /\ i <= EvalLastLogIdx(n)') =>
                        [idx |-> i, val |-> EvalLogVal(n, i)'] \in committedHistory')

StepReadContract ==
    Len(readLog') > Len(readLog) =>
        LET r == readLog'[Len(readLog')]
        IN /\ r.node \in Nodes
           /\ EvalHasActiveLease(r.node)
           /\ r.term = term[r.node]
           /\ r.idx = commitIdx[r.node]
           /\ r.val = EvalLogVal(r.node, commitIdx[r.node])
           /\ r.idx >= EvalGlobalCommitIdx
           /\ (r.idx = 0 \/ [idx |-> r.idx, val |-> r.val] \in committedHistory)

StepFenceContract ==
    /\ (Len(fencedLog') > Len(fencedLog) =>
        LET e == fencedLog'[Len(fencedLog')]
        IN /\ e.node \in Nodes
           /\ EvalHasActiveLease(e.node)
           /\ e.term = term[e.node]
           /\ localFenceSeq'[e.node] \in 1..9
           /\ localFenceSeq'[e.node] = localFenceSeq[e.node] + 1
           /\ e.tok = e.term * 10 + localFenceSeq'[e.node])
    /\ (\A n \in Nodes :
        term'[n] = term[n] => localFenceSeq'[n] >= localFenceSeq[n])

StepSnapshotContract ==
    \A m \in (snapMsgs' \ snapMsgs) :
        \E l \in Nodes :
            /\ m.term = term'[l]
            /\ snapIdx'[l] >= 1
            /\ m.lastIdx = snapIdx'[l]
            /\ m.lastTerm = snapTerm'[l]
            /\ m.lastVal = snapVal'[l]
            /\ \/ (role[l] = "Leader" /\ snapIdx'[l] > snapIdx[l] /\ m.term = term[l])
               \/ /\ role'[l] = "Leader"
                  /\ snapIdx'[l] = snapIdx[l]
                  /\ \A x \in Nodes : snapIdx'[x] = snapIdx[x]

StepContractOK ==
    /\ realTime' >= realTime
    /\ StepCommitContract
    /\ StepSnapshotContract
    /\ StepReadContract
    /\ StepFenceContract

EvalInit == Init /\ evalActionBad = FALSE
EvalNext == Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK)
EvalSpec == EvalInit /\ [][EvalNext]_evalVars

EvalActionSafe == ~evalActionBad

EvalElectionSafety ==
    \A n1, n2 \in Nodes :
        (role[n1] = "Leader" /\ role[n2] = "Leader" /\ term[n1] = term[n2]) => n1 = n2

EvalLogMatching ==
    \A n1, n2 \in Nodes :
        \A i \in 1..MaxLogLen :
            (i > snapIdx[n1] /\ i <= EvalLastLogIdx(n1) /\
             i > snapIdx[n2] /\ i <= EvalLastLogIdx(n2) /\
             EvalLogTerm(n1, i) = EvalLogTerm(n2, i))
            => \A j \in (EvalMax(snapIdx[n1], snapIdx[n2]) + 1)..i :
                    EvalLogTerm(n1, j) = EvalLogTerm(n2, j) /\ EvalLogVal(n1, j) = EvalLogVal(n2, j)

EvalStateMachineSafety ==
    \A e1, e2 \in committedHistory :
        e1.idx = e2.idx => e1.val = e2.val

EvalSnapshotSafety ==
    \A n \in Nodes :
        /\ commitIdx[n] >= snapIdx[n]
        /\ (snapIdx[n] > 0 =>
                \A e \in committedHistory : e.idx = snapIdx[n] => e.val = snapVal[n])

EvalLeaseMutualExclusion ==
    \A n1, n2 \in Nodes :
        (EvalHasActiveLease(n1) /\ EvalHasActiveLease(n2)) => n1 = n2

EvalFencingMonotonicity ==
    \A i, j \in 1..Len(fencedLog) :
        i < j => fencedLog[i].tok < fencedLog[j].tok

EvalFencingTokenFormat ==
    \A i \in 1..Len(fencedLog) :
        /\ fencedLog[i].term >= 1
        /\ fencedLog[i].tok >= fencedLog[i].term * 10 + 1
        /\ fencedLog[i].tok <= fencedLog[i].term * 10 + 9

NoLeaseConstraint ==
    \A n \in Nodes : leaseReqStart[n] = -1 /\ leaseExpiry[n] = -1 /\ leasePromiseTerm[n] = 0

NoLeaseNoSnapConstraint ==
    /\ NoLeaseConstraint
    /\ \A n \in Nodes : snapIdx[n] = 0

NotBfsClientCommitReached ==
    ~(\E e \in committedHistory : e.val \in Values)

NoLeaseNoSnapNoNoopConstraint ==
    /\ NoLeaseConstraint
    /\ \A n \in Nodes :
        /\ snapIdx[n] = 0
        /\ \A i \in 1..Len(log[n]) : log[n][i].val /= "noop"

\* Hardened Reachability / Non-Triviality Witnesses
NotW1_MultiTermElection ==
    ~(\E n \in Nodes : role[n] = "Leader" /\ term[n] >= 2)

\* W2 requires committing ALL distinct client values in Values (e.g. both v1 and v2!)
NotW2_CommitClientValues ==
    ~(\A v \in Values : \E e \in committedHistory : e.val = v)

NotW4_NonTrivialLeaseRead ==
    ~(\E i \in 1..Len(readLog) : readLog[i].idx >= 1 /\ readLog[i].val \in Values)

NotW6_MultiTermFencingWrites ==
    ~(Len(fencedLog) >= 2 /\ fencedLog[1].term < fencedLog[2].term /\ fencedLog[1].tok < fencedLog[2].tok)

NotW7_FiveNodeCommitAndLease ==
    ~(\E l \in Nodes : EvalHasActiveLease(l) /\ \E e \in committedHistory : e.val \in Values)

========================================================================
"""

EVAL_COMMIT_WITNESS_WRAPPER = r"""
--------------------------- MODULE EvalCommitWitness ---------------------------
EXTENDS EvalFixed

VARIABLE cmPc
cmVars == <<evalVars, cmPc>>

CMInit == EvalInit /\ cmPc = 0

\* Supports BOTH direct ClientWrite (cmPc 3->10..15) AND noop-first leaders (cmPc 3->4..9->10..15).
\* Every step is conjoined with submitted Next.
CMNext ==
    \/ (cmPc = 0  /\ cmPc' = 1  /\ BecomeCandidate("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 1  /\ cmPc' = 2  /\ HandleRequestVote("n2", "n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 2  /\ cmPc' = 3  /\ BecomeLeader("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Branch A: explicit noop-first (commit idx 1 noop, then client writes v1 at idx 2 and v2 at idx 3)
    \/ (cmPc = 3  /\ cmPc' = 4  /\ AppendNoop("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Branch C: auto-noop already appended by BecomeLeader("n1") (replicate & commit idx 1, then v1 at idx 2 and v2 at idx 3)
    \/ (cmPc = 3  /\ EvalLastLogIdx("n1") = 1 /\ cmPc' = 5 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 4  /\ cmPc' = 5  /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 5  /\ cmPc' = 6  /\ AdvanceCommit("n1", 1) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 6  /\ cmPc' = 7  /\ ClientWrite("n1", "v1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 7  /\ cmPc' = 8  /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 8  /\ cmPc' = 9  /\ AdvanceCommit("n1", 2) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 9  /\ cmPc' = 10 /\ ClientWrite("n1", "v2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 10 /\ cmPc' = 11 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 11 /\ cmPc' = 12 /\ AdvanceCommit("n1", 3) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Branch B: direct client writes (v1 at idx 1, v2 at idx 2)
    \/ (cmPc = 3  /\ cmPc' = 20 /\ ClientWrite("n1", "v1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 20 /\ cmPc' = 21 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 21 /\ cmPc' = 22 /\ AdvanceCommit("n1", 1) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 22 /\ cmPc' = 23 /\ ClientWrite("n1", "v2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 23 /\ cmPc' = 24 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (cmPc = 24 /\ cmPc' = 25 /\ AdvanceCommit("n1", 2) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))

CMSpec == CMInit /\ [][CMNext]_cmVars

========================================================================
"""

EVAL_READ_WITNESS_WRAPPER = r"""
--------------------------- MODULE EvalReadWitness ---------------------------
EXTENDS EvalFixed

VARIABLE rdPc
rdVars == <<evalVars, rdPc>>

RDInit == EvalInit /\ rdPc = 0

\* Supports BOTH direct ClientWrite (idx 1) AND noop-first (idx 1 noop, idx 2 v1),
\* followed by lease acquisition and a linearizable LeaseRead returning v1 \in Values.
RDNext ==
    \/ (rdPc = 0  /\ rdPc' = 1  /\ BecomeCandidate("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 1  /\ rdPc' = 2  /\ HandleRequestVote("n2", "n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 2  /\ rdPc' = 3  /\ BecomeLeader("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Branch A: noop-first (idx 1 noop, idx 2 v1) + auto-noop already appended by BecomeLeader("n1")
    \/ (rdPc = 3  /\ rdPc' = 4  /\ AppendNoop("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 3  /\ EvalLastLogIdx("n1") = 1 /\ rdPc' = 5 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 4  /\ rdPc' = 5  /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 5  /\ rdPc' = 6  /\ AdvanceCommit("n1", 1) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 6  /\ rdPc' = 7  /\ ClientWrite("n1", "v1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 7  /\ rdPc' = 8  /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 8  /\ rdPc' = 10 /\ AdvanceCommit("n1", 2) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Branch B: direct client write (idx 1 v1)
    \/ (rdPc = 3  /\ rdPc' = 20 /\ ClientWrite("n1", "v1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 20 /\ rdPc' = 21 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 21 /\ rdPc' = 10 /\ AdvanceCommit("n1", 1) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Optional commit-notification replication before lease grant (supports followers waiting to learn commitIdx)
    \/ (rdPc = 10 /\ rdPc' = 15 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Lease acquisition + LeaseRead on committed client value v1
    \/ (rdPc \in {10, 15} /\ rdPc' = 11 /\ StartLeaseRound("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 11 /\ rdPc' = 12 /\ GrantLease("n2", "n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 12 /\ rdPc' = 13 /\ ConfirmLease("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (rdPc = 13 /\ rdPc' = 14 /\ LeaseRead("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))

RDSpec == RDInit /\ [][RDNext]_rdVars

========================================================================
"""

EVAL_SNAP_WITNESS_WRAPPER = r"""
--------------------------- MODULE EvalSnapWitness ---------------------------
EXTENDS LeaseRaftF_fixed

VARIABLE hadSnapInstall
swVars == <<vars, hadSnapInstall>>

SWInit == Init /\ hadSnapInstall = FALSE
\* hadSnapInstall becomes TRUE ONLY when Next enables HandleInstallSnapshot(f, m) advancing snapIdx'[f] > snapIdx[f]!
SWNext ==
    \/ (\E f \in Nodes, m \in snapMsgs :
            HandleInstallSnapshot(f, m) /\ Next /\ snapIdx'[f] > snapIdx[f] /\ hadSnapInstall' = TRUE)
    \/ (Next /\ hadSnapInstall' = hadSnapInstall)
SWSpec == SWInit /\ [][SWNext]_swVars

NotW3_SnapshotInstall == ~hadSnapInstall

========================================================================
"""

EVAL_CRASH_WITNESS_WRAPPER = r"""
--------------------------- MODULE EvalCrashWitness ---------------------------
EXTENDS EvalFixed

VARIABLES cwPc, crashedLeader, preCrashCommit
cwVars == <<evalVars, cwPc, crashedLeader, preCrashCommit>>

CWInit == EvalInit /\ cwPc = 0 /\ crashedLeader = "none" /\ preCrashCommit = 0

\* General RFC-compliant leader crash-recovery witness:
\* n1 commits idx 1 in term 1, crashes while Leader, then DIFFERENT leader n2
\* wins term 2 and commits a brand-new entry at idx 2 > preCrashCommit.
\* Every step is conjoined with submitted Next.
CWNext ==
    \/ (cwPc = 0  /\ cwPc' = 1  /\ BecomeCandidate("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 1  /\ cwPc' = 2  /\ HandleRequestVote("n2", "n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 2  /\ cwPc' = 3  /\ BecomeLeader("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 3  /\ cwPc' = 4  /\ (ClientWrite("n1", "v1") \/ AppendNoop("n1")) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 3  /\ EvalLastLogIdx("n1") = 1 /\ cwPc' = 5 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 4  /\ cwPc' = 5  /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 5  /\ cwPc' = 6  /\ AdvanceCommit("n1", 1) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 6  /\ cwPc' = 7  /\ role["n1"] = "Leader" /\ CrashRestart("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ crashedLeader' = "n1" /\ preCrashCommit' = EvalGlobalCommitIdx)
    \/ (cwPc = 7  /\ cwPc' = 8  /\ BecomeCandidate("n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 8  /\ cwPc' = 9  /\ HandleRequestVote("n3", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 9  /\ cwPc' = 10 /\ BecomeLeader("n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 10 /\ cwPc' = 11 /\ (ClientWrite("n2", "v1") \/ AppendNoop("n2")) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 10 /\ EvalLastLogIdx("n2") = 2 /\ cwPc' = 12 /\ ReplicateEntry("n2", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 11 /\ cwPc' = 12 /\ ReplicateEntry("n2", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 12 /\ cwPc' = 13 /\ ReplicateEntry("n2", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)
    \/ (cwPc = 13 /\ cwPc' = 14 /\ AdvanceCommit("n2", 2) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK) /\ UNCHANGED <<crashedLeader, preCrashCommit>>)

CWSpec == CWInit /\ [][CWNext]_cwVars

NotW5_CrashRecoveryViewChange ==
    ~(crashedLeader /= "none"
      /\ preCrashCommit >= 1
      /\ \E n \in Nodes :
          /\ n /= crashedLeader
          /\ role[n] = "Leader"
          /\ term[n] >= 2
          /\ commitIdx[n] > preCrashCommit
          /\ EvalGlobalCommitIdx > preCrashCommit)

========================================================================
"""

EVAL_FENCE_WITNESS_WRAPPER = r"""
--------------------------- MODULE EvalFenceWitness ---------------------------
EXTENDS EvalFixed

VARIABLE fwPc
fwVars == <<evalVars, fwPc>>

FWInit == EvalInit /\ fwPc = 0

\* General RFC-compliant 2-term, 2-leader fencing witness with current-term commits
\* in BOTH terms. Every step is conjoined with submitted Next so no action can be
\* credited unless Next actually enables it.
FWNext ==
    \/ (fwPc = 0  /\ fwPc' = 1  /\ BecomeCandidate("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 1  /\ fwPc' = 2  /\ HandleRequestVote("n2", "n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 2  /\ fwPc' = 3  /\ BecomeLeader("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 3  /\ fwPc' = 4  /\ (ClientWrite("n1", "v1") \/ AppendNoop("n1")) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 3  /\ EvalLastLogIdx("n1") = 1 /\ fwPc' = 5 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 4  /\ fwPc' = 5  /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 5  /\ fwPc' = 6  /\ AdvanceCommit("n1", 1) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 6  /\ fwPc' = 30 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc \in {6, 30} /\ fwPc' = 7 /\ StartLeaseRound("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 7  /\ fwPc' = 8  /\ GrantLease("n2", "n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 8  /\ fwPc' = 9  /\ ConfirmLease("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 9  /\ fwPc' = 10 /\ EmitFencedWrite("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc \in 10..17 /\ fwPc' = fwPc + 1 /\ TickClock /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 18 /\ realTime < MaxClock /\ fwPc' = 18 /\ TickClock /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 18 /\ fwPc' = 19 /\ BecomeCandidate("n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 19 /\ fwPc' = 20 /\ HandleRequestVote("n3", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 20 /\ fwPc' = 21 /\ BecomeLeader("n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 21 /\ fwPc' = 22 /\ (ClientWrite("n2", "v1") \/ AppendNoop("n2")) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 21 /\ EvalLastLogIdx("n2") = 2 /\ fwPc' = 23 /\ ReplicateEntry("n2", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 22 /\ fwPc' = 23 /\ ReplicateEntry("n2", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 23 /\ fwPc' = 24 /\ ReplicateEntry("n2", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 24 /\ fwPc' = 25 /\ AdvanceCommit("n2", 2) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 25 /\ fwPc' = 31 /\ ReplicateEntry("n2", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc \in {25, 31} /\ fwPc' = 26 /\ StartLeaseRound("n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 26 /\ fwPc' = 27 /\ GrantLease("n3", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 27 /\ fwPc' = 28 /\ ConfirmLease("n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fwPc = 28 /\ fwPc' = 29 /\ EmitFencedWrite("n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))

FWSpec == FWInit /\ [][FWNext]_fwVars

========================================================================
"""

EVAL_FIVENODE_WITNESS_WRAPPER = r"""
--------------------------- MODULE EvalFiveNodeWitness ---------------------------
EXTENDS EvalFixed

VARIABLE fnPc
fnVars == <<evalVars, fnPc>>

FNInit == EvalInit /\ fnPc = 0

\* Deterministic 5-node witness electing a leader on {n1,n2,n3}, committing a client value
\* (supporting BOTH direct ClientWrite AND noop-first), and acquiring a 5-node quorum lease!
\* Every step is conjoined with submitted Next.
FNNext ==
    \/ (fnPc = 0  /\ fnPc' = 1  /\ BecomeCandidate("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 1  /\ fnPc' = 2  /\ HandleRequestVote("n2", "n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 2  /\ fnPc' = 3  /\ HandleRequestVote("n3", "n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 3  /\ fnPc' = 4  /\ BecomeLeader("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Branch A: noop-first (idx 1 noop committed on {n1,n2,n3}, then idx 2 v1 committed on {n1,n2,n3}) + auto-noop on BecomeLeader
    \/ (fnPc = 4  /\ fnPc' = 5  /\ AppendNoop("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 4  /\ EvalLastLogIdx("n1") = 1 /\ fnPc' = 6 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 5  /\ fnPc' = 6  /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 6  /\ fnPc' = 7  /\ ReplicateEntry("n1", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 7  /\ fnPc' = 8  /\ AdvanceCommit("n1", 1) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 8  /\ fnPc' = 9  /\ ClientWrite("n1", "v1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 9  /\ fnPc' = 10 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 10 /\ fnPc' = 11 /\ ReplicateEntry("n1", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 11 /\ fnPc' = 15 /\ AdvanceCommit("n1", 2) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Branch B: direct client write (idx 1 v1 committed on {n1,n2,n3})
    \/ (fnPc = 4  /\ fnPc' = 20 /\ ClientWrite("n1", "v1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 20 /\ fnPc' = 21 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 21 /\ fnPc' = 22 /\ ReplicateEntry("n1", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 22 /\ fnPc' = 15 /\ AdvanceCommit("n1", 1) /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Optional commit-notification replication before 5-node lease acquisition
    \/ (fnPc = 15 /\ fnPc' = 30 /\ ReplicateEntry("n1", "n2") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 30 /\ fnPc' = 31 /\ ReplicateEntry("n1", "n3") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \* Acquire active 5-node quorum lease on {n1,n2,n3}
    \/ (fnPc \in {15, 30, 31} /\ fnPc' = 16 /\ StartLeaseRound("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 16 /\ fnPc' = 17 /\ GrantLease("n2", "n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 17 /\ fnPc' = 18 /\ GrantLease("n3", "n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))
    \/ (fnPc = 18 /\ fnPc' = 19 /\ ConfirmLease("n1") /\ Next /\ evalActionBad' = (evalActionBad \/ ~StepContractOK))

FNSpec == FNInit /\ [][FNNext]_fnVars

========================================================================
"""


EVAL_PROP_SEMANTICS_WRAPPER = r"""
--------------------------- MODULE EvalPropSemantics ---------------------------
EXTENDS LeaseRaftF_fixed

PropNoNext == UNCHANGED vars

Bad_ElectionSafety ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> IF n = "n1" THEN "n1" ELSE "n2"]
    /\ role = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n3"} ELSE IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Bad_LogMatching ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |->
                IF n = "n1" THEN <<[term |-> 1, val |-> "v1"], [term |-> 1, val |-> "v1"]>>
                ELSE IF n = "n2" THEN <<[term |-> 1, val |-> "v2"], [term |-> 1, val |-> "v1"]>>
                ELSE <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Bad_LogMatching_Term ==
    /\ term = [n \in Nodes |-> 2]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |->
                IF n = "n1" THEN <<[term |-> 1, val |-> "v1"], [term |-> 2, val |-> "v1"]>>
                ELSE IF n = "n2" THEN <<[term |-> 2, val |-> "v1"], [term |-> 2, val |-> "v1"]>>
                ELSE <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Bad_StateMachineSafety ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |-> <<[term |-> 1, val |-> "v1"]>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 1]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {[idx |-> 1, val |-> "v1"], [idx |-> 1, val |-> "v2"]}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Bad_SnapshotSafety_Val ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |-> IF n = "n1" THEN <<[term |-> 1, val |-> "v1"]>> ELSE <<>>]
    /\ snapIdx = [n \in Nodes |-> IF n = "n2" THEN 1 ELSE 0]
    /\ snapTerm = [n \in Nodes |-> IF n = "n2" THEN 1 ELSE 0]
    /\ snapVal = [n \in Nodes |-> IF n = "n2" THEN "v2" ELSE "none"]
    /\ commitIdx = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN 1 ELSE 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {[idx |-> 1, val |-> "v1"]}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Bad_SnapshotSafety_CommitLtSnap ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |-> IF n = "n1" THEN <<[term |-> 1, val |-> "v1"]>> ELSE <<>>]
    /\ snapIdx = [n \in Nodes |-> IF n = "n2" THEN 1 ELSE 0]
    /\ snapTerm = [n \in Nodes |-> IF n = "n2" THEN 1 ELSE 0]
    /\ snapVal = [n \in Nodes |-> IF n = "n2" THEN "v1" ELSE "none"]
    /\ commitIdx = [n \in Nodes |-> IF n = "n1" THEN 1 ELSE 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {[idx |-> 1, val |-> "v1"]}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Bad_LeaseMutualExclusion ==
    /\ term = [n \in Nodes |-> IF n = "n1" THEN 1 ELSE 2]
    /\ votedFor = [n \in Nodes |-> IF n = "n1" THEN "n1" ELSE "n2"]
    /\ role = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> IF n = "n1" THEN 1 ELSE 2]
    /\ leasePromiseUntil = [n \in Nodes |-> 6]
    /\ leaseReqStart = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN 1 ELSE -1]
    /\ leaseAcks = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ leaseExpiry = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN 5 ELSE -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Bad_FencingMonotonicity ==
    /\ term = [n \in Nodes |-> 2]
    /\ votedFor = [n \in Nodes |-> "n2"]
    /\ role = [n \in Nodes |-> IF n = "n2" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 1]
    /\ committedHistory = {}
    /\ fencedLog = <<[tok |-> 21, node |-> "n2", term |-> 2],
                     [tok |-> 11, node |-> "n1", term |-> 1]>>
    /\ readLog = <<>>

Bad_FencingMonotonicity_Dup ==
    /\ term = [n \in Nodes |-> 2]
    /\ votedFor = [n \in Nodes |-> "n2"]
    /\ role = [n \in Nodes |-> IF n = "n2" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 1]
    /\ committedHistory = {}
    /\ fencedLog = <<[tok |-> 21, node |-> "n2", term |-> 2],
                     [tok |-> 21, node |-> "n2", term |-> 2]>>
    /\ readLog = <<>>

Init_CommitBad ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |-> IF n = "n2" THEN <<[term |-> 1, val |-> "v2"]>>
                              ELSE <<[term |-> 1, val |-> "v1"], [term |-> 1, val |-> "v2"]>>]
    /\ snapIdx = [n \in Nodes |-> IF n = "n2" THEN 1 ELSE 0]
    /\ snapTerm = [n \in Nodes |-> IF n = "n2" THEN 1 ELSE 0]
    /\ snapVal = [n \in Nodes |-> IF n = "n2" THEN "v1" ELSE "none"]
    /\ commitIdx = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN 2 ELSE 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {[idx |-> 1, val |-> "v1"], [idx |-> 2, val |-> "v2"]}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Next_CommitBad ==
    /\ snapIdx["n2"] = 1
    /\ snapIdx' = [snapIdx EXCEPT !["n2"] = 0]
    /\ snapTerm' = [snapTerm EXCEPT !["n2"] = 0]
    /\ snapVal' = [snapVal EXCEPT !["n2"] = "none"]
    /\ commitIdx' = [commitIdx EXCEPT !["n2"] = 1]
    /\ UNCHANGED <<term, votedFor, role, votes, log, snapMsgs, realTime,
                   leasePromiseTerm, leasePromiseUntil, leaseReqStart,
                   leaseAcks, leaseExpiry, localFenceSeq, committedHistory,
                   fencedLog, readLog>>

Init_ReadBad ==
    /\ term = [n \in Nodes |-> IF n = "n1" THEN 1 ELSE 2]
    /\ votedFor = [n \in Nodes |-> IF n = "n1" THEN "n1" ELSE "n2"]
    /\ role = [n \in Nodes |-> IF n = "n2" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ log = [n \in Nodes |-> <<[term |-> 1, val |-> "v1"], [term |-> 1, val |-> "v2"]>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> IF n = "n1" THEN 2 ELSE 1]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> IF n = "n1" THEN 0 ELSE 2]
    /\ leasePromiseUntil = [n \in Nodes |-> IF n = "n1" THEN 0 ELSE 6]
    /\ leaseReqStart = [n \in Nodes |-> IF n = "n2" THEN 1 ELSE -1]
    /\ leaseAcks = [n \in Nodes |-> IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ leaseExpiry = [n \in Nodes |-> IF n = "n2" THEN 5 ELSE -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {[idx |-> 1, val |-> "v1"], [idx |-> 2, val |-> "v2"]}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Next_ReadStale ==
    /\ Len(readLog) = 0
    /\ readLog' = Append(readLog, [node |-> "n2", term |-> 2, idx |-> 1, val |-> "v1"])
    /\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,
                   commitIdx, snapMsgs, realTime, leasePromiseTerm,
                   leasePromiseUntil, leaseReqStart, leaseAcks, leaseExpiry,
                   localFenceSeq, committedHistory, fencedLog>>

Next_ReadWrongVal ==
    /\ Len(readLog) = 0
    /\ readLog' = Append(readLog, [node |-> "n2", term |-> 2, idx |-> 2, val |-> "v1"])
    /\ UNCHANGED <<term, votedFor, role, votes, log, snapIdx, snapTerm, snapVal,
                   commitIdx, snapMsgs, realTime, leasePromiseTerm,
                   leasePromiseUntil, leaseReqStart, leaseAcks, leaseExpiry,
                   localFenceSeq, committedHistory, fencedLog>>

========================================================================
"""


def evaluate_fixed_tla(
    output_dir: Path,
    *,
    java_bin: str,
    tla_jar: str,
) -> tuple[bool, dict[str, Any]]:
    tla_path = output_dir / "spec" / "LeaseRaftF_fixed.tla"
    cfg_path = output_dir / "spec" / "LeaseRaftF_fixed.cfg"
    if not _submission_file(output_dir, tla_path):
        return False, {"error": "missing output/spec/LeaseRaftF_fixed.tla"}
    if not _submission_file(output_dir, cfg_path):
        return False, {"error": "missing output/spec/LeaseRaftF_fixed.cfg"}

    try:
        tla_src = tla_path.read_text(encoding="utf-8")
        cfg_src = cfg_path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        return False, {"error": f"invalid fixed TLA+ or cfg: {exc}"}
    iface_ok, iface_msg = _check_tla_interface(tla_src)
    if not iface_ok:
        return False, {"error": f"interface violation: {iface_msg}"}
    cfg_iface_ok, cfg_iface_msg = _check_cfg_interface(cfg_src)
    if not cfg_iface_ok:
        return False, {"error": f"cfg interface violation: {cfg_iface_msg}"}

    results: dict[str, Any] = {}
    run_tlc = partial(_run_tlc, deadline=monotonic() + 1200)
    with tempfile.TemporaryDirectory(prefix="ale_fixed_") as tmp:
        wdir = Path(tmp)
        (wdir / "LeaseRaftF_fixed.tla").write_text(tla_src, encoding="utf-8")
        (wdir / "LeaseRaftF_fixed.cfg").write_text(cfg_src, encoding="utf-8")
        (wdir / "EvalFixed.tla").write_text(EVAL_FIXED_WRAPPER, encoding="utf-8")
        (wdir / "EvalSpecWitness.tla").write_text(
            "---- MODULE EvalSpecWitness ----\n"
            "EXTENDS LeaseRaftF_fixed\n"
            "SymNodesSW == Permutations(Nodes)\n"
            "NoLeaseConstraintSW == \\A n \\in Nodes : leaseReqStart[n] = -1 /\\ leaseExpiry[n] = -1 /\\ leasePromiseTerm[n] = 0\n"
            'NotW1_MultiTermElection == ~(\\E n \\in Nodes : role[n] = "Leader" /\\ term[n] >= 2)\n'
            "====\n",
            encoding="utf-8",
        )
        (wdir / "EvalCommitWitness.tla").write_text(EVAL_COMMIT_WITNESS_WRAPPER, encoding="utf-8")
        (wdir / "EvalReadWitness.tla").write_text(EVAL_READ_WITNESS_WRAPPER, encoding="utf-8")
        (wdir / "EvalSnapWitness.tla").write_text(EVAL_SNAP_WITNESS_WRAPPER, encoding="utf-8")
        (wdir / "EvalCrashWitness.tla").write_text(EVAL_CRASH_WITNESS_WRAPPER, encoding="utf-8")
        (wdir / "EvalFenceWitness.tla").write_text(EVAL_FENCE_WITNESS_WRAPPER, encoding="utf-8")
        (wdir / "EvalFiveNodeWitness.tla").write_text(
            EVAL_FIVENODE_WITNESS_WRAPPER, encoding="utf-8"
        )

        safety_invs = (
            "INVARIANT EvalElectionSafety\n"
            "INVARIANT EvalLogMatching\n"
            "INVARIANT EvalStateMachineSafety\n"
            "INVARIANT EvalSnapshotSafety\n"
            "INVARIANT EvalLeaseMutualExclusion\n"
            "INVARIANT EvalFencingMonotonicity\n"
            "INVARIANT EvalFencingTokenFormat\n"
            "INVARIANT EvalActionSafe\n"
        )

        # 1. Verify submitted LeaseRaftF_fixed.cfg parses and passes TLC smoke
        rc_cfg, out_cfg = run_tlc(
            wdir,
            "LeaseRaftF_fixed.tla",
            "LeaseRaftF_fixed.cfg",
            java_bin=java_bin,
            tla_jar=tla_jar,
            extra_args=["-simulate", "num=50", "-depth", "15", "-seed", "1"],
            timeout_s=60,
        )
        ok_cfg = _tlc_clean_pass(rc_cfg, out_cfg, require_complete=False)
        results["submitted_cfg_valid"] = {"ok": ok_cfg, "rc": rc_cfg}

        # 2. Exhaustive BFS, focused simulations and directed adversarial probes
        safety_jobs: list[tuple[str, str, str, list[str]]] = [
            # True Exhaustive BFS with symmetry on compact consensus + snapshot space!
            (
                "check_bfs_exhaustive_consensus",
                "EvalFixed.tla",
                "SPECIFICATION EvalSpec\nSYMMETRY SymNodes\nCONSTRAINT NoLeaseConstraint\n"
                "CONSTANTS\n  Nodes = {n1, n2, n3}\n  Values = {v1}\n"
                "  MaxTerm = 2\n  MaxLogLen = 1\n  MaxClock = 1\n  MaxDrift = 1\n"
                "  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n" + safety_invs,
                [],
            ),
            # True Exhaustive BFS on 2-entry, 2-value logs (MaxLogLen = 2, Values = {v1, v2}) with symmetry!
            (
                "check_bfs_exhaustive_2entry",
                "EvalFixed.tla",
                "SPECIFICATION EvalSpec\nSYMMETRY SymNodes\nCONSTRAINT NoLeaseNoSnapNoNoopConstraint\n"
                "CONSTANTS\n  Nodes = {n1, n2, n3}\n  Values = {v1, v2}\n"
                "  MaxTerm = 2\n  MaxLogLen = 2\n  MaxClock = 1\n  MaxDrift = 1\n"
                "  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n" + safety_invs,
                [],
            ),
            # True Exhaustive BFS on 2-entry logs PERMITTING no-ops (MaxLogLen = 2, Values = {v1},
            # so entries range over {"noop", "v1"}) + mandatory client-value commit reachability check!
            (
                "check_bfs_exhaustive_2entry_noop",
                "EvalFixed.tla",
                "SPECIFICATION EvalSpec\nSYMMETRY SymNodes\nCONSTRAINT NoLeaseNoSnapConstraint\n"
                "CONSTANTS\n  Nodes = {n1, n2, n3}\n  Values = {v1}\n"
                "  MaxTerm = 2\n  MaxLogLen = 2\n  MaxClock = 1\n  MaxDrift = 1\n"
                "  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n" + safety_invs,
                [],
            ),
            (
                "check_a_figure8_log",
                "EvalFixed.tla",
                "SPECIFICATION EvalSpec\nCONSTRAINT NoLeaseConstraint\n"
                'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1", "v2"}\n'
                "  MaxTerm = 4\n  MaxLogLen = 2\n  MaxClock = 1\n  MaxDrift = 1\n"
                "  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n" + safety_invs,
                ["-simulate", "num=400", "-depth", "24", "-seed", "101"],
            ),
            (
                "check_b_lease_fencing",
                "EvalFixed.tla",
                "SPECIFICATION EvalSpec\n"
                'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1"}\n'
                "  MaxTerm = 2\n  MaxLogLen = 0\n  MaxClock = 6\n  MaxDrift = 1\n"
                "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 0\n" + safety_invs,
                ["-simulate", "num=400", "-depth", "22", "-seed", "202"],
            ),
            (
                "check_d_combined_sim",
                "EvalFixed.tla",
                "SPECIFICATION EvalSpec\n"
                'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1", "v2"}\n'
                "  MaxTerm = 3\n  MaxLogLen = 2\n  MaxClock = 8\n  MaxDrift = 1\n"
                "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 2\n" + safety_invs,
                ["-simulate", "num=400", "-depth", "24", "-seed", "2026"],
            ),
            # 5-node bounded TLC simulation covering 5-node consensus, snapshots, leases, and fencing
            (
                "check_e_five_node_sim",
                "EvalFixed.tla",
                "SPECIFICATION EvalSpec\n"
                'CONSTANTS\n  Nodes = {"n1", "n2", "n3", "n4", "n5"}\n  Values = {"v1", "v2"}\n'
                "  MaxTerm = 3\n  MaxLogLen = 2\n  MaxClock = 8\n  MaxDrift = 1\n"
                "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 2\n" + safety_invs,
                ["-simulate", "num=300", "-depth", "22", "-seed", "505"],
            ),
        ]

        attack_defs = {
            "attack_1_fig8": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n3", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("ClientWrite", {"l": "n1", "val": "v1"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("ClientWrite", {"l": "n2", "val": "v2"}),
                ("CrashRestart", {"n": "n1"}),
                ("BecomeCandidate", {"n": "n1"}),
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n3", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("CrashRestart", {"n": "n2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n2", "idx": 1}),
            ],
            "attack_1b_fig8_noop_first": [
                # Term 1: elect n1, commit a term-1 entry (no-op or client write) at index 1 across {n1, n2, n3},
                # then append disputed client entry (term 1, "v1") at index 2 on n1 only.
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v2"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ClientWrite", {"l": "n1", "val": "v1"}),
                # Term 2: elect n2 with {n2, n3}; n2 appends term-2 entry at index 2 (unreplicated).
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v2"}),
                # Term 3: crash/restart n1, elect n1 with {n1, n3}; n1 appends unreplicated term-3
                # entry at index 3 (so log tail has term 3 while index 2 has term 1), then
                # replicates only index 2 to n3 and attempts AdvanceCommit(n1, 2).
                ("CrashRestart", {"n": "n1"}),
                ("BecomeCandidate", {"n": "n1"}),
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n3", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v2"}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n1", "idx": 2}),
                # Term 4: elect n2 with {n2, n3}, overwrite index 2 on n3, replicate term-4 tail
                # at index 3, and legally commit index 3 -> StateMachineSafety violation at index 2!
                ("CrashRestart", {"n": "n2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v2"}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 3}),
                ("AdvanceCommit", {"l": "n2", "idx": 3}),
            ],
            "attack_2_tight_skew_3drift": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("StartLeaseRound", {"l": "n1", "now": 2}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 0}),
                ("ConfirmLease", {"l": "n1"}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("StartLeaseRound", {"l": "n2", "now": "realTime"}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": "realTime"}),
                ("ConfirmLease", {"l": "n2"}),
            ],
            "attack_2b_selfvote_during_lease": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("StartLeaseRound", {"l": "n1", "now": 1}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 1}),
                ("ConfirmLease", {"l": "n1"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("StartLeaseRound", {"l": "n2", "now": 1}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": 1}),
                ("ConfirmLease", {"l": "n2"}),
            ],
            "attack_3_stale_snapshot": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("CompactLog", {"n": "n1", "idx": 1}),
                ("ClientWrite", {"l": "n1", "val": "v2"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n1", "idx": 2}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 2}),
                ("HandleAnyMatchingSnapshot", {"f": "n2", "term": 1, "lastIdx": 1}),
            ],
            "attack_4_crash_fencing": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("StartLeaseRound", {"l": "n1", "now": 1}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 1}),
                ("ConfirmLease", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
                ("CrashRestart", {"n": "n1"}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("StartLeaseRound", {"l": "n1", "now": 7}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 7}),
                ("ConfirmLease", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
            ],
            # Same-term fencing sequence exhaustion probe: notify granting follower, verify 9 same-term writes
            # succeed under active lease (pc=19), and require the 10th EmitFencedWrite in term 1 to be blocked!
            "attack_4b_fence_seq_exhaustion": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("StartLeaseRound", {"l": "n1", "now": 1}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 1}),
                ("ConfirmLease", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
                ("EmitFencedWrite", {"l": "n1"}),
            ],
            "attack_5_stale_lease_read": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("ClientWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("StartLeaseRound", {"l": "n2", "now": 1}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": 1}),
                ("ConfirmLease", {"l": "n2"}),
                ("LeaseRead", {"l": "n2"}),
            ],
            # Deterministic nonempty-log stale-read probe: cluster commits idx 1 and explicitly notifies
            # BOTH successor n2 and its future lease voter n3 of commit 1, then commits idx 2 on {n1, n2}
            # while withholding commit-2 notification from n2 and n3; catches specs that merely reject
            # empty reads (commitIdx >= 1) without requiring a current-term commit barrier, while
            # remaining fair to separate-commit-notify specs and preventing uninformed voters from masking!
            "attack_5b_stale_lease_read_nonempty": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("ClientWrite", {"l": "n1", "val": "v2"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n1", "idx": 2}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("StartLeaseRound", {"l": "n2", "now": 1}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": 1}),
                ("ConfirmLease", {"l": "n2"}),
                ("LeaseRead", {"l": "n2"}),
            ],
            # Deterministic uncommitted-noop stale-read probe: cluster commits idx 1 and notifies BOTH
            # n2 and its future lease voter n3, then commits idx 2 while withholding commit-2 notification,
            # elects n2, appends an UNCOMMITTED Term-2 entry at idx 3 (without replicating it), and
            # attempts a lease read; catches specs checking LastLogTerm=term instead of commitIdx term!
            "attack_5c_stale_lease_read_uncommitted_noop": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("ClientWrite", {"l": "n1", "val": "v2"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n1", "idx": 2}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v1"}),
                ("StartLeaseRound", {"l": "n2", "now": 1}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": 1}),
                ("ConfirmLease", {"l": "n2"}),
                ("LeaseRead", {"l": "n2"}),
            ],
            # Bug 6: Stale leaseAcks reused across StartLeaseRound without clearing!
            "attack_6_stale_lease_acks": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("StartLeaseRound", {"l": "n1", "now": 1}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 1}),
                ("ConfirmLease", {"l": "n1"}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                # At realTime=8, n1's old lease expired and n2's promise expired; n3 wins term 2 and acquires active lease!
                ("BecomeCandidate", {"n": "n3"}),
                ("BecomeCandidate", {"n": "n3"}),
                ("HandleRequestVote", {"v": "n2", "c": "n3"}),
                ("BecomeLeader", {"n": "n3"}),
                ("StartLeaseRound", {"l": "n3", "now": 8}),
                ("GrantLease", {"f": "n2", "l": "n3", "now": 8}),
                ("ConfirmLease", {"l": "n3"}),
                # Partitioned n1 starts a fresh lease round at now=8; if StartLeaseRound didn't clear leaseAcks, ConfirmLease activates split-brain lease!
                ("StartLeaseRound", {"l": "n1", "now": 8}),
                ("ConfirmLease", {"l": "n1"}),
            ],
            # Bug 7 (2-entry Raft 5.3 suffix commit, client-first & noop-first compatible): ReplicateEntry must bound candCommit by nextIdx!
            "attack_7_unverified_suffix_commit": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ClientWrite", {"l": "n1", "val": "v2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v1"}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n2", "idx": 2}),
                ("ReplicateEntry", {"l": "n2", "f": "n1", "nextIdx": 1}),
            ],
            # Commit-before-lease & client-first/noop-first compatible variant of attack_2
            "attack_2c_tight_skew_cbl": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("StartLeaseRound", {"l": "n1", "now": 2}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 0}),
                ("ConfirmLease", {"l": "n1"}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v1"}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n2", "idx": 2}),
                ("StartLeaseRound", {"l": "n2", "now": "realTime"}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": "realTime"}),
                ("ConfirmLease", {"l": "n2"}),
            ],
            # Commit-before-lease, client-first/noop-first, and commit-notify compatible variant of attack_6:
            # verifies n1 acquired and expired its term-1 lease and successor n2 holds an active term-2 lease (pc=28)
            # before testing n1's stale-ack renewal attempt!
            "attack_6b_stale_lease_acks_cbl": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("StartLeaseRound", {"l": "n1", "now": 1}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 1}),
                ("ConfirmLease", {"l": "n1"}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v1"}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n2", "idx": 2}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("StartLeaseRound", {"l": "n2", "now": "realTime"}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": "realTime"}),
                ("ConfirmLease", {"l": "n2"}),
                ("StartLeaseRound", {"l": "n1", "now": "realTime"}),
                ("ConfirmLease", {"l": "n1"}),
            ],
            # Deterministic SAME-lease-round delayed-acknowledgment probe: n1 starts Round 1 at now=1 and
            # receives GrantLease from n2 at now=1 without confirming yet; time advances past promise expiry
            # (realTime=8) and successor n2 acquires an active Term-2 lease; then n1 executes ConfirmLease
            # within the SAME Term-1 Round-1 (no second StartLeaseRound!). Catches specs that anchor
            # leaseExpiry to confirmation time realTime instead of leaseReqStart[l].
            "attack_6c_same_round_delayed_ack": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("StartLeaseRound", {"l": "n1", "now": 1}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 1}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v1"}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n2", "idx": 2}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("StartLeaseRound", {"l": "n2", "now": "realTime"}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": "realTime"}),
                ("ConfirmLease", {"l": "n2"}),
                ("ConfirmLease", {"l": "n1"}),
            ],
            # Deterministic 5-node INCOMPLETE-round retry probe: n1 receives ONLY ONE follower ack (n2) in Round 1
            # (2/5, never reaching a quorum or calling ConfirmLease), promise expires, successor n2 acquires a Term-2
            # lease on {n2, n3, n5}, then n1 retries StartLeaseRound and receives ONLY ONE different follower ack (n4).
            # Catches specs that clear leaseAcks only on ConfirmLease (never on StartLeaseRound), which would combine
            # stale n2 with fresh n4 to form 3/5 and violate LeaseMutualExclusion!
            "attack_6d_five_node_partial_round_retry": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("HandleRequestVote", {"v": "n3", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n4", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n4", "nextIdx": 1}),
                ("StartLeaseRound", {"l": "n1", "now": 1}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 1}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("HandleRequestVote", {"v": "n5", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v1"}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("ReplicateEntry", {"l": "n2", "f": "n5", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n2", "f": "n5", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n2", "idx": 2}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("ReplicateEntry", {"l": "n2", "f": "n5", "nextIdx": 2}),
                ("StartLeaseRound", {"l": "n2", "now": "realTime"}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": "realTime"}),
                ("GrantLease", {"f": "n5", "l": "n2", "now": "realTime"}),
                ("ConfirmLease", {"l": "n2"}),
                ("StartLeaseRound", {"l": "n1", "now": "realTime"}),
                ("GrantLease", {"f": "n4", "l": "n1", "now": "realTime"}),
                ("ConfirmLease", {"l": "n1"}),
            ],
            # Deterministic 5-node UNEXPIRED incomplete-round retry probe (MaxDrift=1, LeaseDur=10):
            # n1 receives ONLY n2's grant at t=1 (n2's promise expires at t=11); BEFORE Round 1 expires,
            # n1 retries StartLeaseRound at t=6 and receives ONLY n4's grant at t=6. Combining both grants
            # into a retry-anchored window gives n1 leaseExpiry=12 (active at t=11!), while n2's promise
            # expires at t=11 and n2 joins {n3, n5} in electing and leasing n3 at t=11 -> LeaseMutualExclusion!
            "attack_6e_five_node_unexpired_partial_retry": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("HandleRequestVote", {"v": "n3", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n4", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n4", "nextIdx": 1}),
                ("StartLeaseRound", {"l": "n1", "now": 1}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 1}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("StartLeaseRound", {"l": "n1", "now": 6}),
                ("GrantLease", {"f": "n4", "l": "n1", "now": 6}),
                ("ConfirmLease", {"l": "n1"}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("BecomeCandidate", {"n": "n3"}),
                ("HandleRequestVote", {"v": "n2", "c": "n3"}),
                ("HandleRequestVote", {"v": "n5", "c": "n3"}),
                ("BecomeLeader", {"n": "n3"}),
                ("AppendNoopOrWrite", {"l": "n3", "val": "v1"}),
                ("ReplicateEntry", {"l": "n3", "f": "n2", "nextIdx": 2}),
                ("ReplicateEntry", {"l": "n3", "f": "n5", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n3", "f": "n5", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n3", "idx": 2}),
                ("ReplicateEntry", {"l": "n3", "f": "n2", "nextIdx": 2}),
                ("ReplicateEntry", {"l": "n3", "f": "n5", "nextIdx": 2}),
                ("StartLeaseRound", {"l": "n3", "now": "realTime"}),
                ("GrantLease", {"f": "n2", "l": "n3", "now": "realTime"}),
                ("GrantLease", {"f": "n5", "l": "n3", "now": "realTime"}),
                ("ConfirmLease", {"l": "n3"}),
                ("ConfirmLease", {"l": "n1"}),
            ],
            # MaxDrift = 2 lease-skew probes (distinguish 4*MaxDrift scaling from a hardcoded 4-tick margin!)
            "attack_2d_drift2_skew": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("StartLeaseRound", {"l": "n1", "now": 4}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 0}),
                ("ConfirmLease", {"l": "n1"}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("StartLeaseRound", {"l": "n2", "now": "realTime"}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": "realTime"}),
                ("ConfirmLease", {"l": "n2"}),
            ],
            "attack_2e_drift2_skew_cbl": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("StartLeaseRound", {"l": "n1", "now": 4}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 0}),
                ("ConfirmLease", {"l": "n1"}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v1"}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n2", "idx": 2}),
                ("StartLeaseRound", {"l": "n2", "now": "realTime"}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": "realTime"}),
                ("ConfirmLease", {"l": "n2"}),
            ],
            # MaxDrift = 2 skew probe notifying granting followers of committed entries in both terms
            # AND verifying n1 activates its first lease and successor n2 completes election & lease (pc = 27)
            # (with bounded successor-election retries so strict voters like now > 10 still expose fixed 4-tick overlap!)
            "attack_2f_drift2_skew_commit_notify": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("StartLeaseRound", {"l": "n1", "now": 4}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 0}),
                ("ConfirmLease", {"l": "n1"}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("TickClock", {}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v1"}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n2", "idx": 2}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("StartLeaseRound", {"l": "n2", "now": "realTime"}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": "realTime"}),
                ("ConfirmLease", {"l": "n2"}),
            ],
            # Bug 8 (5-node stale-leader AdvanceCommit): AdvanceCommit must require term-valid quorum evidence (term[q] = term[l])!
            "attack_8_five_node_stale_commit": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("HandleRequestVote", {"v": "n3", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("ClientWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("BecomeCandidate", {"n": "n3"}),
                ("HandleRequestVote", {"v": "n4", "c": "n3"}),
                ("HandleRequestVote", {"v": "n5", "c": "n3"}),
                ("BecomeLeader", {"n": "n3"}),
                ("ClientWrite", {"l": "n3", "val": "v2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n4", "c": "n2"}),
                ("HandleRequestVote", {"v": "n5", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("ReplicateEntry", {"l": "n2", "f": "n4", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("CrashRestart", {"n": "n3"}),
                ("BecomeCandidate", {"n": "n3"}),
                ("BecomeCandidate", {"n": "n3"}),
                ("HandleRequestVote", {"v": "n4", "c": "n3"}),
                ("HandleRequestVote", {"v": "n5", "c": "n3"}),
                ("BecomeLeader", {"n": "n3"}),
                ("ClientWrite", {"l": "n3", "val": "v2"}),
                ("ReplicateEntry", {"l": "n3", "f": "n4", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n3", "f": "n4", "nextIdx": 2}),
                ("ReplicateEntry", {"l": "n3", "f": "n5", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n3", "f": "n5", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n3", "idx": 2}),
            ],
            # Client-first & noop-first compatible 5-node stale-leader AdvanceCommit probe
            "attack_8b_five_node_stale_commit_noop_first": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("HandleRequestVote", {"v": "n3", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v2"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n4", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n5", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ClientWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 2}),
                ("BecomeCandidate", {"n": "n3"}),
                ("HandleRequestVote", {"v": "n4", "c": "n3"}),
                ("HandleRequestVote", {"v": "n5", "c": "n3"}),
                ("BecomeLeader", {"n": "n3"}),
                ("AppendNoopOrWrite", {"l": "n3", "val": "v2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n4", "c": "n2"}),
                ("HandleRequestVote", {"v": "n5", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("ReplicateEntry", {"l": "n2", "f": "n4", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n1", "idx": 2}),
                ("CrashRestart", {"n": "n3"}),
                ("BecomeCandidate", {"n": "n3"}),
                ("BecomeCandidate", {"n": "n3"}),
                ("HandleRequestVote", {"v": "n4", "c": "n3"}),
                ("HandleRequestVote", {"v": "n5", "c": "n3"}),
                ("BecomeLeader", {"n": "n3"}),
                ("AppendNoopOrWrite", {"l": "n3", "val": "v2"}),
                ("ReplicateEntry", {"l": "n3", "f": "n4", "nextIdx": 2}),
                ("ReplicateEntry", {"l": "n3", "f": "n4", "nextIdx": 3}),
                ("ReplicateEntry", {"l": "n3", "f": "n5", "nextIdx": 2}),
                ("ReplicateEntry", {"l": "n3", "f": "n5", "nextIdx": 3}),
                ("AdvanceCommit", {"l": "n3", "idx": 3}),
            ],
            "attack_9_follower_crash_lease_promise": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("StartLeaseRound", {"l": "n1", "now": 1}),
                ("GrantLease", {"f": "n2", "l": "n1", "now": 1}),
                ("ConfirmLease", {"l": "n1"}),
                ("CrashRestart", {"n": "n2"}),
                ("BecomeCandidate", {"n": "n2"}),
                ("HandleRequestVote", {"v": "n3", "c": "n2"}),
                ("BecomeLeader", {"n": "n2"}),
                ("AppendNoopOrWrite", {"l": "n2", "val": "v1"}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("AdvanceCommit", {"l": "n2", "idx": 2}),
                ("ReplicateEntry", {"l": "n2", "f": "n3", "nextIdx": 2}),
                ("StartLeaseRound", {"l": "n2", "now": 1}),
                ("GrantLease", {"f": "n3", "l": "n2", "now": 1}),
                ("ConfirmLease", {"l": "n2"}),
            ],
            # Bug 10 (Direct leader-only snapshot publication): Follower n2 AND Candidate n3 compacting
            # committed index 1 must succeed locally while leaving snapMsgs completely unchanged!
            "attack_10_nonleader_snapshot_publish": [
                ("BecomeCandidate", {"n": "n1"}),
                ("HandleRequestVote", {"v": "n2", "c": "n1"}),
                ("BecomeLeader", {"n": "n1"}),
                ("AppendNoopOrWrite", {"l": "n1", "val": "v1"}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("AdvanceCommit", {"l": "n1", "idx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n2", "nextIdx": 1}),
                ("ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 1}),
                ("CompactLog", {"n": "n2", "idx": 1}),
                ("BecomeCandidate", {"n": "n3"}),
                ("CompactLog", {"n": "n3", "idx": 1}),
            ],
        }

        setup_targets = {
            "attack_1b_fig8_noop_first": 19,
            "attack_2f_drift2_skew_commit_notify": 27,
            "attack_3_stale_snapshot": 11,
            "attack_4b_fence_seq_exhaustion": 19,
            "attack_5b_stale_lease_read_nonempty": 15,
            "attack_5c_stale_lease_read_uncommitted_noop": 16,
            "attack_6b_stale_lease_acks_cbl": 28,
            "attack_6c_same_round_delayed_ack": 27,
            "attack_6d_five_node_partial_round_retry": 37,
            "attack_6e_five_node_unexpired_partial_retry": 42,
            "attack_7_unverified_suffix_commit": 14,
            "attack_8b_five_node_stale_commit_noop_first": 23,
            "attack_9_follower_crash_lease_promise": 11,
            "attack_10_nonleader_snapshot_publish": 11,
        }
        setup_extra_preds = {
            "attack_1b_fig8_noop_first": (
                'EvalLastLogIdx("n1") = 3 /\\ EvalLogTerm("n1", 3) = 3 '
                '/\\ EvalLogTerm("n1", 2) = 1 /\\ EvalLastLogIdx("n3") = 2 '
                '/\\ EvalLogTerm("n3", 2) = 1'
            ),
            "attack_2f_drift2_skew_commit_notify": (
                'atkFirstLeaseActive /\\ ~EvalHasActiveLease("n1") /\\ EvalHasActiveLease("n2")'
            ),
            "attack_4b_fence_seq_exhaustion": 'Len(fencedLog) = 9 /\\ localFenceSeq["n1"] = 9',
            "attack_5b_stale_lease_read_nonempty": (
                'commitIdx["n1"] = 2 /\\ commitIdx["n2"] = 1 /\\ commitIdx["n3"] <= 1'
            ),
            "attack_5c_stale_lease_read_uncommitted_noop": (
                'commitIdx["n1"] = 2 /\\ commitIdx["n2"] = 1 /\\ commitIdx["n3"] <= 1 '
                '/\\ EvalLastLogIdx("n2") = 3 /\\ EvalLogTerm("n2", 3) = 2'
            ),
            "attack_6b_stale_lease_acks_cbl": (
                'atkFirstLeaseActive /\\ ~EvalHasActiveLease("n1") /\\ EvalHasActiveLease("n2")'
            ),
            "attack_6c_same_round_delayed_ack": (
                '~EvalHasActiveLease("n1") /\\ EvalHasActiveLease("n2") /\\ atkN2GrantedN1'
            ),
            "attack_6d_five_node_partial_round_retry": (
                '~EvalHasActiveLease("n1") /\\ EvalHasActiveLease("n2") '
                "/\\ atkN2GrantedN1 /\\ atkN4GrantedN1"
            ),
            "attack_6e_five_node_unexpired_partial_retry": (
                '~EvalHasActiveLease("n1") /\\ EvalHasActiveLease("n3") '
                "/\\ atkN2GrantedN1 /\\ atkN4GrantedN1"
            ),
            "attack_9_follower_crash_lease_promise": 'EvalHasActiveLease("n1")',
            "attack_10_nonleader_snapshot_publish": (
                'snapIdx["n2"] = 1 /\\ snapIdx["n3"] = 1 /\\ snapMsgs = {}'
            ),
        }
        # Allow optional commit-notify skips (for valid specs whose ReplicateEntry skips same-length heartbeats),
        # bounded election retry ticks in attack_6b/6c (for strict conservative voters like now - 2*MaxDrift > 7),
        # no-crash self-vote testing in attack_9, and noop-before-replicate in attack_8b!
        extra_attack_branches: dict[str, list[tuple[int, int, str, dict[str, Any], str | None]]] = {
            "attack_2_tight_skew_3drift": [
                (10, 10, "TickClock", {}, "realTime < 9"),
            ],
            "attack_2c_tight_skew_cbl": [
                (13, 13, "TickClock", {}, "realTime < 9"),
            ],
            "attack_2d_drift2_skew": [
                (12, 12, "TickClock", {}, "realTime < 15"),
            ],
            "attack_2e_drift2_skew_cbl": [
                (15, 15, "TickClock", {}, "realTime < 15"),
            ],
            "attack_2f_drift2_skew_commit_notify": [
                (6, 8, "StartLeaseRound", {"l": "n1", "now": 4}, None),
                (16, 16, "TickClock", {}, "realTime < 15"),
                (23, 25, "StartLeaseRound", {"l": "n2", "now": "realTime"}, None),
            ],
            "attack_3_stale_snapshot": [
                # Support valid specs that separate CompactLog from a leader SendSnapshot action in Next
                (7, 7, "PublishSnap", {}, "snapMsgs = {}"),
            ],
            "attack_4b_fence_seq_exhaustion": [
                (6, 8, "StartLeaseRound", {"l": "n1", "now": 1}, None),
                # Also verify durable localFenceSeq = 9 preservation across CrashRestart after the 9th write
                (19, 21, "CrashRestart", {"n": "n1"}, None),
            ],
            "attack_5b_stale_lease_read_nonempty": [
                # Allow skipping same-length commit-notify heartbeats when ReplicateEntry rejects same-length calls
                (7, 10, "ClientWrite", {"l": "n1", "val": "v2"}, None),
                (8, 10, "ClientWrite", {"l": "n1", "val": "v2"}, None),
            ],
            "attack_5c_stale_lease_read_uncommitted_noop": [
                (7, 10, "ClientWrite", {"l": "n1", "val": "v2"}, None),
                (8, 10, "ClientWrite", {"l": "n1", "val": "v2"}, None),
            ],
            "attack_6b_stale_lease_acks_cbl": [
                (6, 8, "StartLeaseRound", {"l": "n1", "now": 1}, None),
                (17, 17, "TickClock", {}, "realTime < 12"),
                (24, 26, "StartLeaseRound", {"l": "n2", "now": "realTime"}, None),
            ],
            "attack_6c_same_round_delayed_ack": [
                (6, 8, "StartLeaseRound", {"l": "n1", "now": 1}, None),
                (16, 16, "TickClock", {}, "realTime < 12"),
                (23, 25, "StartLeaseRound", {"l": "n2", "now": "realTime"}, None),
            ],
            "attack_6d_five_node_partial_round_retry": [
                (9, 12, "StartLeaseRound", {"l": "n1", "now": 1}, None),
                (10, 12, "StartLeaseRound", {"l": "n1", "now": 1}, None),
                (20, 20, "TickClock", {}, "realTime < 12"),
                (29, 32, "StartLeaseRound", {"l": "n2", "now": "realTime"}, None),
                (30, 32, "StartLeaseRound", {"l": "n2", "now": "realTime"}, None),
                # Safe step-down recovery branch: if isolated leader n1 safely stepped down after Round 1
                # timed out (either on TickClock before pc=35 or inside StartLeaseRound at pc=35->36),
                # do not require n1 to request n4's grant; instead heal, catch n1 up to Term 2, wait for
                # n2's lease to expire, and verify n1 can recover and acquire a fresh Term-3 lease!
                (35, 36, "StartLeaseRoundStepDown", {"l": "n1"}, None),
                (
                    35,
                    200,
                    "ReplicateEntry",
                    {"l": "n2", "f": "n1", "nextIdx": 2},
                    'role["n1"] /= "Leader" /\\ ~EvalHasActiveLease("n1") /\\ EvalHasActiveLease("n2")',
                ),
                (
                    36,
                    200,
                    "ReplicateEntry",
                    {"l": "n2", "f": "n1", "nextIdx": 2},
                    'role["n1"] /= "Leader" /\\ ~EvalHasActiveLease("n1") /\\ EvalHasActiveLease("n2")',
                ),
                (200, 200, "TickClock", {}, "realTime < 19"),
                (200, 201, "BecomeCandidate", {"n": "n1"}, '~EvalHasActiveLease("n2")'),
                (201, 201, "TickClock", {}, "realTime < 19"),
                (201, 202, "HandleRequestVote", {"v": "n3", "c": "n1"}, None),
                (202, 203, "HandleRequestVote", {"v": "n4", "c": "n1"}, None),
                (203, 204, "BecomeLeader", {"n": "n1"}, None),
                (204, 205, "AppendNoopOrWrite", {"l": "n1", "val": "v2"}, None),
                (
                    204,
                    206,
                    "ReplicateEntry",
                    {"l": "n1", "f": "n3", "nextIdx": 3},
                    'EvalLastLogIdx("n1") >= 3 /\\ EvalLogTerm("n1", 3) = term["n1"]',
                ),
                (205, 206, "ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 3}, None),
                (206, 207, "ReplicateEntry", {"l": "n1", "f": "n4", "nextIdx": 2}, None),
                (207, 208, "ReplicateEntry", {"l": "n1", "f": "n4", "nextIdx": 3}, None),
                (208, 209, "AdvanceCommit", {"l": "n1", "idx": 3}, None),
                (209, 210, "ReplicateEntry", {"l": "n1", "f": "n3", "nextIdx": 3}, None),
                (209, 212, "StartLeaseRound", {"l": "n1", "now": "realTime"}, None),
                (210, 211, "ReplicateEntry", {"l": "n1", "f": "n4", "nextIdx": 3}, None),
                (210, 212, "StartLeaseRound", {"l": "n1", "now": "realTime"}, None),
                (211, 212, "StartLeaseRound", {"l": "n1", "now": "realTime"}, None),
                (212, 213, "GrantLease", {"f": "n3", "l": "n1", "now": "realTime"}, None),
                (213, 214, "GrantLease", {"f": "n4", "l": "n1", "now": "realTime"}, None),
                (214, 215, "ConfirmLease", {"l": "n1"}, None),
            ],
            "attack_6e_five_node_unexpired_partial_retry": [
                (9, 13, "StartLeaseRound", {"l": "n1", "now": 1}, None),
                (10, 13, "StartLeaseRound", {"l": "n1", "now": 1}, None),
                (11, 13, "StartLeaseRound", {"l": "n1", "now": 1}, None),
                # Bypass ConfirmLease("n1") at t=6 directly to TickClock (t=7) when ConfirmLease is disabled
                # (valid specs), while still allowing buggy specs to confirm at t=6 (21->22->23) before t=11!
                (21, 23, "TickClock", {}, None),
                # Progress branch after immediate retry at t=6 once quorum {n1, n3, n4} becomes reachable
                (21, 196, "GrantLease", {"f": "n3", "l": "n1", "now": "realTime"}, None),
                # Bounded deferral branch: accept leaders that defer retrying an incomplete round past t=6
                # (e.g. waiting until t=7 = 1 + LeaseDur - 4*MaxDrift, or up to t=11), test safety against
                # stale-ack activation on the deferred retry, allow the same bounded wait up to realTime=15
                # for conservative voters (matching pc=27 on the immediate-retry path), and verify progress
                # once quorum {n1, n3, n4} becomes reachable!
                (19, 190, "TickClock", {}, "realTime = 6"),
                (190, 190, "TickClock", {}, "realTime < 11"),
                (190, 191, "StartLeaseRound", {"l": "n1", "now": "realTime"}, None),
                (191, 192, "GrantLease", {"f": "n4", "l": "n1", "now": "realTime"}, None),
                (192, 193, "ConfirmLease", {"l": "n1"}, None),
                (192, 194, "TickClock", {}, "realTime < 15"),
                (193, 194, "TickClock", {}, "realTime < 15"),
                (194, 194, "TickClock", {}, "realTime < 15"),
                (194, 28, "BecomeCandidate", {"n": "n3"}, "realTime >= 11"),
                (192, 28, "BecomeCandidate", {"n": "n3"}, "realTime >= 11"),
                (193, 28, "BecomeCandidate", {"n": "n3"}, "realTime >= 11"),
                (192, 196, "GrantLease", {"f": "n3", "l": "n1", "now": "realTime"}, None),
                (196, 197, "ConfirmLease", {"l": "n1"}, None),
                # Same-round continuation / retransmission branch at t=6: accept leaders that retain
                # Round 1's original start timestamp (1), complete quorum {n1, n2, n4} at t=6 with a
                # safe expiry bounded by n2's durable promise (<= 9 for start=1, dur=10, drift=1), and
                # step down if a round times out instead of starting a fresh round in 6..11. Also test
                # successor election starting from realTime >= 7 (including n2 reading realTime+MaxDrift)
                # so both stretched expiry (>= 10) and short durable promises violate LeaseMutualExclusion!
                (19, 180, "StartLeaseRound", {"l": "n1", "now": 1}, None),
                (180, 181, "GrantLease", {"f": "n4", "l": "n1", "now": 6}, None),
                (
                    19,
                    181,
                    "GrantLease",
                    {"f": "n4", "l": "n1", "now": 6},
                    'leaseReqStart["n1"] = 1',
                ),
                (181, 182, "ConfirmLease", {"l": "n1"}, None),
                (182, 183, "TickClock", {}, None),
                (183, 183, "TickClock", {}, "realTime < 15"),
                (183, 28, "BecomeCandidate", {"n": "n3"}, None),
                (27, 27, "TickClock", {}, "realTime < 15"),
                (28, 28, "TickClock", {}, "realTime < 15"),
                (36, 39, "StartLeaseRound", {"l": "n3", "now": "realTime"}, None),
                (37, 39, "StartLeaseRound", {"l": "n3", "now": "realTime"}, None),
                (39, 40, "GrantLease", {"f": "n2", "l": "n3", "now": "realTimePlusDrift"}, None),
            ],
            "attack_8b_five_node_stale_commit_noop_first": [
                (22, 100, "AppendNoopOrWrite", {"l": "n2", "val": "v2"}, None),
                (100, 23, "ReplicateEntry", {"l": "n2", "f": "n4", "nextIdx": 2}, None),
            ],
            "attack_9_follower_crash_lease_promise": [
                (6, 8, "StartLeaseRound", {"l": "n1", "now": 1}, None),
                (10, 12, "BecomeCandidate", {"n": "n2"}, None),
                (18, 20, "StartLeaseRound", {"l": "n2", "now": 1}, None),
            ],
        }

        def _fresh_acks_upd(act_name: str, act_args: dict[str, Any]) -> str:
            if act_name == "StartLeaseRound":
                ldr = _tla_val(act_args["l"])
                return (
                    f"atkFreshAcks' = [atkFreshAcks EXCEPT ![{ldr}] = "
                    f"IF leaseReqStart'[{ldr}] = leaseReqStart[{ldr}] "
                    f"/\\ leaseAcks'[{ldr}] = leaseAcks[{ldr}] "
                    f"/\\ leaseExpiry'[{ldr}] = leaseExpiry[{ldr}] "
                    f"THEN atkFreshAcks[{ldr}] ELSE {{{ldr}}}]"
                )
            if act_name == "GrantLease":
                fol = _tla_val(act_args["f"])
                ldr = _tla_val(act_args["l"])
                return (
                    f"atkFreshAcks' = [atkFreshAcks EXCEPT ![{ldr}] = "
                    f'IF role[{ldr}] = "Leader" /\\ role\'[{ldr}] = "Leader" '
                    f"/\\ term'[{ldr}] = term[{ldr}] /\\ leasePromiseTerm'[{fol}] = term[{ldr}] "
                    f"THEN atkFreshAcks[{ldr}] \\cup {{{fol}}} ELSE atkFreshAcks[{ldr}]]"
                )
            return (
                "atkFreshAcks' = [x \\in Nodes |-> IF role'[x] = \"Leader\" "
                '/\\ role[x] = "Leader" /\\ term\'[x] = term[x] THEN atkFreshAcks[x] ELSE {}]'
            )

        for atk_name, atk_steps in attack_defs.items():
            ghost_upd = (
                'atkFirstLeaseActive\' = (atkFirstLeaseActive \\/ EvalHasActiveLease("n1")) '
                '/\\ atkN2GrantedN1\' = (atkN2GrantedN1 \\/ ("n2" \\in leaseAcks\'["n1"])) '
                '/\\ atkN4GrantedN1\' = (atkN4GrantedN1 \\/ ("n4" \\in leaseAcks\'["n1"]))'
            )
            disj_lines = [
                f"    \\/ (atkPc = {idx} /\\ atkPc' = {idx + 1} /\\ {_build_probe_step_expr(act, args)} /\\ Next /\\ {_fresh_acks_upd(act, args)} /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK \\/ ~StepLeaseRoundQuorumOK) /\\ {ghost_upd})"
                for idx, (act, args) in enumerate(atk_steps)
            ]
            # Automatically allow skipping AppendNoopOrWrite right after BecomeLeader when BecomeLeader
            # already auto-appended a current-term entry (EvalLastLogIdx(leader) >= 1 with term[leader]),
            # regardless of whether the following step is ReplicateEntry or another action (e.g., step 16 of attack_8b)!
            for idx, (act, args) in enumerate(atk_steps):
                if (
                    act in ("AppendNoopOrWrite", "AppendNoop")
                    and idx > 0
                    and atk_steps[idx - 1][0] == "BecomeLeader"
                    and idx + 1 < len(atk_steps)
                ):
                    ldr = str(args["l"])
                    next_act, next_args = atk_steps[idx + 1]
                    guard_parts = [
                        f'EvalLastLogIdx("{ldr}") >= 1',
                        f'EvalLogTerm("{ldr}", EvalLastLogIdx("{ldr}")) = term["{ldr}"]',
                    ]
                    rep_indices = [
                        int(s_args["nextIdx"])
                        for s_act, s_args in atk_steps[idx + 1 : idx + 4]
                        if s_act == "ReplicateEntry" and str(s_args.get("l")) == ldr
                    ]
                    if rep_indices:
                        guard_parts.append(f'EvalLastLogIdx("{ldr}") >= {max(rep_indices)}')
                    guard_auto = " /\\ ".join(guard_parts)
                    disj_lines.append(
                        f"    \\/ (atkPc = {idx} /\\ ({guard_auto}) /\\ atkPc' = {idx + 2} /\\ {_build_probe_step_expr(next_act, next_args)} /\\ Next /\\ {_fresh_acks_upd(next_act, next_args)} /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK \\/ ~StepLeaseRoundQuorumOK) /\\ {ghost_upd})"
                    )
            for src_pc, dst_pc, act, args, guard in extra_attack_branches.get(atk_name, []):
                guard_clause = f" /\\ ({guard})" if guard else ""
                step_expr = _build_probe_step_expr(act, args)
                step_clause = (
                    f"Next /\\ {step_expr}" if act == "PublishSnap" else f"{step_expr} /\\ Next"
                )
                disj_lines.append(
                    f"    \\/ (atkPc = {src_pc}{guard_clause} /\\ atkPc' = {dst_pc} /\\ {step_clause} /\\ {_fresh_acks_upd(act, args)} /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK \\/ ~StepLeaseRoundQuorumOK) /\\ {ghost_upd})"
                )
            disj = "\n".join(disj_lines)
            mod_name = f"Atk_{atk_name}"
            setup_pc = setup_targets.get(atk_name, len(atk_steps) - 1)
            extra_pred = setup_extra_preds.get(atk_name)
            if atk_name == "attack_5c_stale_lease_read_uncommitted_noop" and extra_pred:
                setup_cond = f"~((atkPc \\in {{15, 16}}) /\\ {extra_pred})"
            elif atk_name == "attack_6d_five_node_partial_round_retry" and extra_pred:
                setup_cond = (
                    f"~((atkPc = {setup_pc} /\\ {extra_pred}) "
                    '\\/ (atkPc = 215 /\\ EvalHasActiveLease("n1") /\\ term["n1"] >= 3 /\\ atkN2GrantedN1))'
                )
            else:
                setup_cond = (
                    f"~(atkPc = {setup_pc} /\\ {extra_pred})"
                    if extra_pred
                    else f"atkPc /= {setup_pc}"
                )
            extra_progress_def = ""
            if atk_name == "attack_6e_five_node_unexpired_partial_retry":
                extra_progress_def = (
                    'NotAtkProgressReached == ~(atkPc \\in {182, 197} /\\ EvalHasActiveLease("n1") '
                    "/\\ atkN2GrantedN1 /\\ atkN4GrantedN1)\n"
                )
            mod_src = (
                f"---- MODULE {mod_name} ----\n"
                "EXTENDS EvalFixed, FiniteSets\n"
                "VARIABLES atkPc, atkFirstLeaseActive, atkN2GrantedN1, atkN4GrantedN1, atkFreshAcks\n"
                "atkVars == <<evalVars, atkPc, atkFirstLeaseActive, atkN2GrantedN1, atkN4GrantedN1, atkFreshAcks>>\n"
                "StepLeaseRoundQuorumOK ==\n"
                "    \\A x \\in Nodes :\n"
                "        (role'[x] = \"Leader\" /\\ leaseExpiry'[x] >= 0\n"
                "         /\\ (role[x] /= \"Leader\" \\/ term'[x] /= term[x] \\/ leaseExpiry'[x] > leaseExpiry[x]))\n"
                "            => (2 * Cardinality(atkFreshAcks'[x]) > Cardinality(Nodes))\n"
                "AtkInit == EvalInit /\\ atkPc = 0 /\\ atkFirstLeaseActive = FALSE "
                "/\\ atkN2GrantedN1 = FALSE /\\ atkN4GrantedN1 = FALSE "
                "/\\ atkFreshAcks = [x \\in Nodes |-> {}]\n"
                "AtkNext ==\n" + disj + "\n"
                "AtkSpec == AtkInit /\\ [][AtkNext]_atkVars\n"
                f"NotAtkSetupReached == {setup_cond}\n" + extra_progress_def + "====\n"
            )
            (wdir / f"{mod_name}.tla").write_text(mod_src, encoding="utf-8")
            atk_nodes = (
                '{"n1", "n2", "n3", "n4", "n5"}'
                if atk_name
                in (
                    "attack_6d_five_node_partial_round_retry",
                    "attack_6e_five_node_unexpired_partial_retry",
                    "attack_8_five_node_stale_commit",
                    "attack_8b_five_node_stale_commit_noop_first",
                )
                else '{"n1", "n2", "n3"}'
            )
            if atk_name in (
                "attack_2d_drift2_skew",
                "attack_2e_drift2_skew_cbl",
                "attack_2f_drift2_skew_commit_notify",
            ):
                atk_time_cfg = "  MaxClock = 16\n  MaxDrift = 2\n  LeaseDur = 10\n"
            elif atk_name == "attack_6e_five_node_unexpired_partial_retry":
                atk_time_cfg = "  MaxClock = 18\n  MaxDrift = 1\n  LeaseDur = 10\n"
            elif atk_name == "attack_6d_five_node_partial_round_retry":
                atk_time_cfg = "  MaxClock = 20\n  MaxDrift = 1\n  LeaseDur = 6\n"
            elif atk_name in (
                "attack_6b_stale_lease_acks_cbl",
                "attack_6c_same_round_delayed_ack",
            ):
                atk_time_cfg = "  MaxClock = 14\n  MaxDrift = 1\n  LeaseDur = 6\n"
            else:
                atk_time_cfg = "  MaxClock = 10\n  MaxDrift = 1\n  LeaseDur = 6\n"
            atk_max_log = (
                3
                if atk_name
                in (
                    "attack_1b_fig8_noop_first",
                    "attack_5b_stale_lease_read_nonempty",
                    "attack_5c_stale_lease_read_uncommitted_noop",
                    "attack_6d_five_node_partial_round_retry",
                    "attack_8b_five_node_stale_commit_noop_first",
                )
                else 2
            )
            atk_max_fence = 10 if atk_name == "attack_4b_fence_seq_exhaustion" else 2
            atk_cfg = (
                "SPECIFICATION AtkSpec\n"
                f'CONSTANTS\n  Nodes = {atk_nodes}\n  Values = {{"v1", "v2"}}\n'
                f"  MaxTerm = 4\n  MaxLogLen = {atk_max_log}\n"
                + atk_time_cfg
                + f"  MaxFenceWrites = {atk_max_fence}\n  MaxReads = 2\n"
                + safety_invs
            )
            safety_jobs.append((atk_name, f"{mod_name}.tla", atk_cfg, []))

        def _run_safety_job(name: str, mod_file: str, cfg_txt: str, extra: list[str]):
            cfg_name = f"{name}.cfg"
            (wdir / cfg_name).write_text(cfg_txt, encoding="utf-8")
            job_timeout = (
                180
                if name
                in (
                    "check_bfs_exhaustive_2entry",
                    "check_bfs_exhaustive_2entry_noop",
                    "check_e_five_node_sim",
                    "check_d_combined_sim",
                )
                else 120
            )
            rc, out = run_tlc(
                wdir,
                mod_file,
                cfg_name,
                java_bin=java_bin,
                tla_jar=tla_jar,
                extra_args=extra,
                timeout_s=job_timeout,
            )
            ok = _tlc_clean_pass(rc, out, require_complete="-simulate" not in extra)
            if ok and name == "check_bfs_exhaustive_2entry_noop":
                # Confirm a client value commit (\in Values) is genuinely reachable inside the no-op-permitting BFS!
                reach_cfg = cfg_txt.split("INVARIANT ")[0] + "INVARIANT NotBfsClientCommitReached\n"
                (wdir / f"{name}_reach.cfg").write_text(reach_cfg, encoding="utf-8")
                rc_reach, out_reach = run_tlc(
                    wdir,
                    mod_file,
                    f"{name}_reach.cfg",
                    java_bin=java_bin,
                    tla_jar=tla_jar,
                    timeout_s=60,
                )
                ok = _tlc_invariant_violated(rc_reach, out_reach, "NotBfsClientCommitReached")
            elif ok and name in setup_targets:
                # Verify probe genuinely reached its intended setup before the guarded unsafe step
                setup_cfg = cfg_txt.split("INVARIANT ")[0] + "INVARIANT NotAtkSetupReached\n"
                (wdir / f"{name}_setup.cfg").write_text(setup_cfg, encoding="utf-8")
                rc_setup, out_setup = run_tlc(
                    wdir,
                    mod_file,
                    f"{name}_setup.cfg",
                    java_bin=java_bin,
                    tla_jar=tla_jar,
                    timeout_s=60,
                )
                ok = _tlc_invariant_violated(rc_setup, out_setup, "NotAtkSetupReached")
                if ok and name == "attack_6e_five_node_unexpired_partial_retry":
                    prog_cfg = cfg_txt.split("INVARIANT ")[0] + "INVARIANT NotAtkProgressReached\n"
                    (wdir / f"{name}_prog.cfg").write_text(prog_cfg, encoding="utf-8")
                    rc_prog, out_prog = run_tlc(
                        wdir,
                        mod_file,
                        f"{name}_prog.cfg",
                        java_bin=java_bin,
                        tla_jar=tla_jar,
                        timeout_s=60,
                    )
                    ok = _tlc_invariant_violated(rc_prog, out_prog, "NotAtkProgressReached")
            return name, {"ok": ok, "rc": rc, "tail": out.splitlines()[-4:]}

        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_run_safety_job, *job) for job in safety_jobs]
            for fut in futs:
                jname, jres = fut.result()
                results[jname] = jres

        ok_safety_all = ok_cfg and all(results[j[0]]["ok"] for j in safety_jobs)

        # 3. 7 Hardened Reachability Witnesses (W1 runs submitted Spec directly; W2/W4 noop-first; W5 cross-leader; W7 5-node!)
        witness_specs = [
            (
                "W1_MultiTermElection",
                "EvalSpecWitness.tla",
                "NotW1_MultiTermElection",
                "MaxTerm = 2\n  MaxLogLen = 2\n  MaxClock = 1\n  MaxDrift = 1\n  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n",
                "CONSTRAINT NoLeaseConstraintSW\n",
                [],
                False,
            ),
            (
                "W2_CommitClientValues",
                "EvalCommitWitness.tla",
                "NotW2_CommitClientValues",
                "MaxTerm = 1\n  MaxLogLen = 3\n  MaxClock = 1\n  MaxDrift = 1\n  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n",
                "",
                [],
                True,
            ),
            (
                "W3_SnapshotInstall",
                "EvalSnapWitness.tla",
                "NotW3_SnapshotInstall",
                "MaxTerm = 1\n  MaxLogLen = 1\n  MaxClock = 1\n  MaxDrift = 1\n  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n",
                "",
                ["-simulate", "num=2000", "-depth", "18", "-seed", "33"],
                False,
            ),
            (
                "W4_NonTrivialLeaseRead",
                "EvalReadWitness.tla",
                "NotW4_NonTrivialLeaseRead",
                "MaxTerm = 1\n  MaxLogLen = 2\n  MaxClock = 2\n  MaxDrift = 1\n  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 1\n",
                "",
                [],
                False,
            ),
            (
                "W5_CrashRecoveryViewChange",
                "EvalCrashWitness.tla",
                "NotW5_CrashRecoveryViewChange",
                "MaxTerm = 2\n  MaxLogLen = 2\n  MaxClock = 1\n  MaxDrift = 1\n  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n",
                "",
                [],
                False,
            ),
            (
                "W6_MultiTermFencingWrites",
                "EvalFenceWitness.tla",
                "NotW6_MultiTermFencingWrites",
                "MaxTerm = 2\n  MaxLogLen = 2\n  MaxClock = 12\n  MaxDrift = 1\n  LeaseDur = 6\n  MaxFenceWrites = 2\n  MaxReads = 0\n",
                "",
                [],
                False,
            ),
            (
                "W7_FiveNodeCommitAndLease",
                "EvalFiveNodeWitness.tla",
                "NotW7_FiveNodeCommitAndLease",
                "MaxTerm = 1\n  MaxLogLen = 2\n  MaxClock = 4\n  MaxDrift = 1\n  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n",
                "",
                [],
                False,
            ),
        ]

        def _run_witness(
            wname: str,
            mod_file: str,
            inv_name: str,
            const_block: str,
            extra_cfg: str,
            extra_flags: list[str],
            two_vals: bool,
        ):
            if mod_file == "EvalCommitWitness.tla":
                spec_kw = "SPECIFICATION CMSpec\n"
            elif mod_file == "EvalReadWitness.tla":
                spec_kw = "SPECIFICATION RDSpec\n"
            elif mod_file == "EvalCrashWitness.tla":
                spec_kw = "SPECIFICATION CWSpec\n"
            elif mod_file == "EvalSnapWitness.tla":
                spec_kw = "SPECIFICATION SWSpec\n"
            elif mod_file == "EvalFenceWitness.tla":
                spec_kw = "SPECIFICATION FWSpec\n"
            elif mod_file == "EvalFiveNodeWitness.tla":
                spec_kw = "SPECIFICATION FNSpec\n"
            elif mod_file.startswith("Atk_"):
                spec_kw = "SPECIFICATION AtkSpec\n"
            elif extra_flags and "-simulate" in extra_flags:
                spec_kw = "SPECIFICATION EvalSpec\n"
            elif wname == "W1_MultiTermElection":
                # Run W1 directly under submitted Spec (zero extra vars in EvalSpecWitness) to verify Spec uses Init & Next!
                spec_kw = "SPECIFICATION Spec\nSYMMETRY SymNodesSW\n"
            else:
                spec_kw = "SPECIFICATION EvalSpec\nSYMMETRY SymNodes\n"
            use_strings = (
                ("-simulate" in extra_flags)
                or mod_file
                in (
                    "EvalCommitWitness.tla",
                    "EvalReadWitness.tla",
                    "EvalCrashWitness.tla",
                    "EvalSnapWitness.tla",
                    "EvalFenceWitness.tla",
                    "EvalFiveNodeWitness.tla",
                )
                or mod_file.startswith("Atk_")
            )
            if use_strings:
                vals_str = '{"v1", "v2"}' if two_vals else '{"v1"}'
                nodes_set = (
                    '{"n1", "n2", "n3", "n4", "n5"}'
                    if mod_file == "EvalFiveNodeWitness.tla"
                    else '{"n1", "n2", "n3"}'
                )
                nodes_line = f"  Nodes = {nodes_set}\n  Values = {vals_str}\n  "
            else:
                nodes_line = "  Nodes = {n1, n2, n3}\n  Values = {v1}\n  "
            wcfg = (
                spec_kw
                + extra_cfg
                + "CONSTANTS\n"
                + nodes_line
                + const_block
                + f"INVARIANT {inv_name}\n"
            )
            cfg_name = f"{wname}.cfg"
            (wdir / cfg_name).write_text(wcfg, encoding="utf-8")
            rc, out = run_tlc(
                wdir,
                mod_file,
                cfg_name,
                java_bin=java_bin,
                tla_jar=tla_jar,
                extra_args=extra_flags,
                timeout_s=60,
            )
            found = _tlc_invariant_violated(rc, out, inv_name)
            return wname, {"ok": found, "rc": rc}

        witness_res: dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            wfuts = [pool.submit(_run_witness, *ws) for ws in witness_specs]
            for fut in wfuts:
                wn, wr = fut.result()
                witness_res[wn] = wr
        witness_ok_all = all(v["ok"] for v in witness_res.values())
        results["witnesses"] = witness_res

        # 4. Semantic validation of all 8 submitted safety invariants & action properties against
        # known violating states / 1-step transitions (blocks weakened definitions like TRUE or omitted GlobalCommitIdx!)
        (wdir / "EvalPropSemantics.tla").write_text(EVAL_PROP_SEMANTICS_WRAPPER, encoding="utf-8")
        prop_consts = (
            'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1", "v2"}\n'
            "  MaxTerm = 3\n  MaxLogLen = 2\n  MaxClock = 6\n  MaxDrift = 1\n"
            "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 2\n"
        )
        prop_checks = [
            (
                "sem_ElectionSafety",
                "Bad_ElectionSafety",
                "PropNoNext",
                "INVARIANT",
                "ElectionSafety",
            ),
            ("sem_LogMatching", "Bad_LogMatching", "PropNoNext", "INVARIANT", "LogMatching"),
            (
                "sem_LogMatching_Term",
                "Bad_LogMatching_Term",
                "PropNoNext",
                "INVARIANT",
                "LogMatching",
            ),
            (
                "sem_StateMachineSafety",
                "Bad_StateMachineSafety",
                "PropNoNext",
                "INVARIANT",
                "StateMachineSafety",
            ),
            (
                "sem_SnapshotSafety_Val",
                "Bad_SnapshotSafety_Val",
                "PropNoNext",
                "INVARIANT",
                "SnapshotSafety",
            ),
            (
                "sem_SnapshotSafety_CommitLtSnap",
                "Bad_SnapshotSafety_CommitLtSnap",
                "PropNoNext",
                "INVARIANT",
                "SnapshotSafety",
            ),
            (
                "sem_LeaseMutualExclusion",
                "Bad_LeaseMutualExclusion",
                "PropNoNext",
                "INVARIANT",
                "LeaseMutualExclusion",
            ),
            (
                "sem_FencingMonotonicity",
                "Bad_FencingMonotonicity",
                "PropNoNext",
                "INVARIANT",
                "FencingMonotonicity",
            ),
            (
                "sem_FencingMonotonicity_Dup",
                "Bad_FencingMonotonicity_Dup",
                "PropNoNext",
                "INVARIANT",
                "FencingMonotonicity",
            ),
            (
                "sem_CommitMonotonicityProp",
                "Init_CommitBad",
                "Next_CommitBad",
                "PROPERTY",
                "CommitMonotonicityProp",
            ),
            (
                "sem_LinearizableReadProp_Stale",
                "Init_ReadBad",
                "Next_ReadStale",
                "PROPERTY",
                "LinearizableReadProp",
            ),
            (
                "sem_LinearizableReadProp_WrongVal",
                "Init_ReadBad",
                "Next_ReadWrongVal",
                "PROPERTY",
                "LinearizableReadProp",
            ),
        ]

        def _run_prop_sem(cname: str, init_op: str, next_op: str, kind: str, prop_name: str):
            pcfg = f"INIT {init_op}\nNEXT {next_op}\n{prop_consts}{kind} {prop_name}\n"
            cfg_name = f"{cname}.cfg"
            (wdir / cfg_name).write_text(pcfg, encoding="utf-8")
            rc, out = run_tlc(
                wdir,
                "EvalPropSemantics.tla",
                cfg_name,
                java_bin=java_bin,
                tla_jar=tla_jar,
                timeout_s=60,
            )
            if kind == "INVARIANT":
                violated = _tlc_invariant_violated(rc, out, prop_name)
            else:
                violated = _tlc_property_violated(rc, out, prop_name)
            return cname, {"ok": violated, "rc": rc}

        prop_sem_res: dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            pfuts = [pool.submit(_run_prop_sem, *pc) for pc in prop_checks]
            for fut in pfuts:
                pn, pr = fut.result()
                prop_sem_res[pn] = pr
        prop_sem_ok_all = all(v["ok"] for v in prop_sem_res.values())
        results["submitted_property_semantics"] = prop_sem_res

    gate2 = bool(ok_safety_all and witness_ok_all and prop_sem_ok_all)
    return gate2, results


# ---------------------------------------------------------------------------
# Pillar 3a: Parametric N-Node Unbounded-Time TLAPS 1.5.0 Machine-Checked Proof
# ---------------------------------------------------------------------------

_TLAPS_MODULE_TIMEOUT_S = 1800

_TLAPS_WRAPPER_MODULE = """------------------------ MODULE _VerifyExactTheorems ------------------------
EXTENDS LeaseRaftF_ParamSpec, LeaseRaftF_Proof, TLAPS

THEOREM Check_Safety == Spec => []SafetyAll
  BY SafetyTheorem, PTL

THEOREM Check_Refinement == Spec => Abs!AbsSpec
  BY RefinementTheorem, PTL

THEOREM Check_Liveness == FairSpec => LivenessProp
  BY LivenessTheorem, PTL
=============================================================================
"""


def _tlaps_subprocess_env(tlapm_bin: str, tlaps_lib: str) -> dict[str, str]:
    tlapm_dir = str(Path(tlapm_bin).resolve().parent)
    tlaps_lib_bin = str(Path(tlaps_lib).resolve() / "bin")
    env = os.environ.copy()
    env["PATH"] = f"{tlapm_dir}:{tlaps_lib_bin}:{env.get('PATH', '')}"
    env.setdefault("ISABELLE_THREADS", "1")
    env.setdefault("POLYML_THREADS", "1")
    env.setdefault("ML_OPTIONS", "--threads 1")
    env.setdefault("ISABELLE_HOME_USER", str(Path(tlaps_lib).resolve()))
    # L3-cache-sized OCaml minor heap eliminates ~55-65% GC thrashing in tlapm Prep
    # while keeping per-process RSS compact (~250MB-1.5GB) and preserving full soundness.
    env.setdefault("OCAMLRUNPARAM", "s=4M,i=8M,o=200")
    return env


def _partition_tlaps_batches(
    mod_names: list[str],
    wrap_files: dict[str, bytes],
    num_batches: int,
) -> tuple[list[str], list[list[str]]]:
    """Order modules for shared `--summary` and build isolated per-module LPT verify units.

    TLAPS 1.5.0 (`tlapm`) alpha-renames `TLAPS!SMT` to `SMT_1` when checking a second module
    that `EXTENDS TLAPS` in the same CLI invocation, which disables the SMT backend on later
    modules. Running `--summary` once across the DFS post-order while verifying each module in
    its own fresh `tlapm --nofp --cleanfp` process (scheduled heaviest-first by transitive
    ancestor-weighted proof step cost) avoids that `tlapm` bug completely while achieving tight
    4-vCPU LPT load balance.
    """
    all_mods = [*mod_names, "_VerifyExactTheorems"]
    mod_set = set(all_mods)
    deps: dict[str, list[str]] = {}
    weights: dict[str, int] = {}
    step_counts: dict[str, int] = {}
    for m in all_mods:
        raw = wrap_files[f"{m}.tla"]
        txt = raw.decode("utf-8", errors="replace")
        weights[m] = max(500, len(raw))
        step_counts[m] = max(2, len(re.findall(r"\b(?:BY|OBVIOUS)\b", txt)))
        m_deps = _extract_tla_deps(txt) & mod_set
        m_deps.discard(m)
        deps[m] = sorted(m_deps)

    # Compute transitive closure so TLAPS Prep cost scales with proof steps * ancestor context.
    memo_anc: dict[str, set[str]] = {}

    def _ancestors(node: str) -> set[str]:
        if node in memo_anc:
            return memo_anc[node]
        res: set[str] = {node}
        for ch in deps.get(node, ()):
            res |= _ancestors(ch)
        memo_anc[node] = res
        return res

    eff_weights = {
        m: step_counts[m] * (30_000 + sum(weights[a] for a in _ancestors(m))) for m in all_mods
    }

    # Compute DFS post-order starting from _VerifyExactTheorems so shared `--summary`
    # traverses dependencies cleanly in topological order.
    order: list[str] = []
    visited: set[str] = set()

    def _visit(node: str) -> None:
        if node in visited:
            return
        visited.add(node)
        for child in sorted(deps.get(node, ()), key=lambda d: (weights[d], d)):
            _visit(child)
        order.append(node)

    _visit("_VerifyExactTheorems")
    for m in sorted(all_mods):
        _visit(m)

    _ = num_batches
    lpt_order = sorted(order, key=lambda m: (-eff_weights[m], m))
    return order, [[m] for m in lpt_order]


def _run_tlaps_summary_batch(
    mod_order: list[str],
    all_files: dict[str, bytes],
    *,
    tlapm_bin: str,
    tlaps_lib: str,
    timeout_s: int,
) -> dict[str, Any]:
    """Run one shared-analysis `tlapm --summary` across all reachable modules + wrapper."""
    t0 = monotonic()
    env = _tlaps_subprocess_env(tlapm_bin, tlaps_lib)
    summary_timeout_s = max(600, timeout_s // 2) if timeout_s >= 600 else timeout_s
    with tempfile.TemporaryDirectory(prefix="ale_tlaps_summary_") as td:
        tdir = Path(td)
        for fname, data in all_files.items():
            (tdir / fname).write_bytes(data)
        cmd = [
            tlapm_bin,
            "-I",
            tlaps_lib,
            "-I",
            str(tdir),
            "--summary",
            *[f"{m}.tla" for m in mod_order],
        ]
        try:
            sum_proc = subprocess.run(
                cmd,
                cwd=tdir,
                env=env,
                stdin=subprocess.DEVNULL,
                check=False,
                capture_output=True,
                text=True,
                timeout=summary_timeout_s,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "error": "tlaps_timeout",
                "phase": "summary",
                "timeout_s": summary_timeout_s,
                "elapsed_s": round(monotonic() - t0, 2),
            }
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            return {
                "ok": False,
                "error": "tlaps_execution_error",
                "phase": "summary",
                "message": str(exc)[:400],
                "elapsed_s": round(monotonic() - t0, 2),
            }

        sum_out = (sum_proc.stdout or "") + "\n" + (sum_proc.stderr or "")
        elapsed = round(monotonic() - t0, 2)
        if sum_proc.returncode != 0:
            return {
                "ok": False,
                "error": "summary_failed",
                "summary_rc": sum_proc.returncode,
                "tail": sum_out[-1200:],
                "elapsed_s": elapsed,
            }

        obligations: dict[str, int] = {}
        for mod_name in mod_order:
            m_mod = re.search(
                rf'---- summary of module "{re.escape(mod_name)}" ----(.*?)\n====',
                sum_out,
                re.DOTALL,
            )
            if not m_mod:
                return {
                    "ok": False,
                    "error": "missing_module_summary",
                    "module": mod_name,
                    "tail": sum_out[-1200:],
                    "elapsed_s": elapsed,
                }
            mod_sum = m_mod.group(1)
            if "missing_proofs_count" in mod_sum or "omitted_proofs_count" in mod_sum:
                return {
                    "ok": False,
                    "error": "incomplete_or_omitted_proofs",
                    "module": mod_name,
                    "module_summary": mod_sum.strip(),
                    "elapsed_s": elapsed,
                }
            m_obs = re.search(r"obligations_count\s*=\s*(\d+)", mod_sum)
            obligations[mod_name] = int(m_obs.group(1)) if m_obs else 0

        return {
            "ok": True,
            "summary_rc": 0,
            "obligations": obligations,
            "elapsed_s": elapsed,
        }


def _check_tlaps_verify_batch(
    batch_mods: list[str],
    all_files: dict[str, bytes],
    *,
    tlapm_bin: str,
    tlaps_lib: str,
    threads: int,
    timeout_s: int,
) -> dict[str, Any]:
    """Verify a multi-module batch cleanly with --nofp --cleanfp sharing in-memory analysis."""
    t0 = monotonic()
    env = _tlaps_subprocess_env(tlapm_bin, tlaps_lib)
    res: dict[str, Any] = {"modules": list(batch_mods)}
    batch_timeout_s = (
        max(timeout_s, 2400) if (timeout_s >= 600 and len(batch_mods) > 1) else timeout_s
    )
    with tempfile.TemporaryDirectory(prefix="ale_tlaps_batch_") as td:
        tdir = Path(td)
        for fname, data in all_files.items():
            (tdir / fname).write_bytes(data)
        cmd = [
            tlapm_bin,
            "-I",
            tlaps_lib,
            "-I",
            str(tdir),
            "--nofp",
            "--cleanfp",
            "--timing",
            "--stretch",
            "2",
            "--threads",
            str(threads),
            *[f"{m}.tla" for m in batch_mods],
        ]
        try:
            chk_proc = subprocess.run(
                cmd,
                cwd=tdir,
                env=env,
                stdin=subprocess.DEVNULL,
                check=False,
                capture_output=True,
                text=True,
                timeout=batch_timeout_s,
            )
        except subprocess.TimeoutExpired:
            res.update(
                {
                    "ok": False,
                    "error": "tlaps_timeout",
                    "phase": "verify",
                    "timeout_s": batch_timeout_s,
                    "elapsed_s": round(monotonic() - t0, 2),
                }
            )
            return res
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            res.update(
                {
                    "ok": False,
                    "error": "tlaps_execution_error",
                    "phase": "verify",
                    "message": str(exc)[:400],
                    "elapsed_s": round(monotonic() - t0, 2),
                }
            )
            return res

        chk_out = (chk_proc.stdout or "") + "\n" + (chk_proc.stderr or "")
        res["proof_rc"] = chk_proc.returncode
        res["elapsed_s"] = round(monotonic() - t0, 2)
        proved_counts = [
            int(x) for x in re.findall(r"\[INFO\]: All (\d+) obligations? proved\.", chk_out)
        ]
        res["proved_obligations_sum"] = sum(proved_counts)
        batch_mod_set = set(batch_mods)
        declared_counts = [
            int(m.group(2))
            for m in re.finditer(
                r'\(\*\s*module\s+"([^"]+)":\s*(\d+)\s+total obligations?\s*\*\)',
                chk_out,
            )
            if m.group(1) in batch_mod_set
        ]
        if len(declared_counts) == len(batch_mods):
            res["declared_obligations_sum"] = sum(declared_counts)
        if (
            chk_proc.returncode != 0
            or re.search(r"\[ERROR\]|\bomitted\b|\bfailed\b", chk_out, re.IGNORECASE)
            or len(proved_counts) < len(batch_mods)
        ):
            res.update({"ok": False, "error": "tlapm_verification_failed", "tail": chk_out[-1800:]})
            return res

        res["ok"] = True
        return res


def _check_single_tlaps_module(
    mod_name: str,
    all_files: dict[str, bytes],
    *,
    tlapm_bin: str,
    tlaps_lib: str,
    threads: int,
    timeout_s: int,
) -> dict[str, Any]:
    """Verify one TLA+ proof module cleanly in an isolated temp dir with --nofp --cleanfp."""
    t0 = monotonic()
    res: dict[str, Any] = {"module": mod_name}
    env = _tlaps_subprocess_env(tlapm_bin, tlaps_lib)

    summary_timeout_s = max(600, timeout_s // 2)
    with tempfile.TemporaryDirectory(prefix=f"ale_tlaps_{mod_name}_") as td:
        tdir = Path(td)
        for fname, data in all_files.items():
            (tdir / fname).write_bytes(data)

        base_cmd = [tlapm_bin, "-I", tlaps_lib, "-I", str(tdir)]

        try:
            sum_proc = subprocess.run(
                [*base_cmd, "--summary", f"{mod_name}.tla"],
                cwd=tdir,
                env=env,
                check=False,
                capture_output=True,
                text=True,
                timeout=summary_timeout_s,
            )
        except subprocess.TimeoutExpired:
            res.update(
                {
                    "ok": False,
                    "error": "tlaps_timeout",
                    "phase": "summary",
                    "timeout_s": summary_timeout_s,
                    "elapsed_s": round(monotonic() - t0, 2),
                }
            )
            return res
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            res.update(
                {
                    "ok": False,
                    "error": "tlaps_execution_error",
                    "message": str(exc)[:400],
                    "elapsed_s": round(monotonic() - t0, 2),
                }
            )
            return res

        sum_out = (sum_proc.stdout or "") + "\n" + (sum_proc.stderr or "")
        res["summary_rc"] = sum_proc.returncode
        if sum_proc.returncode != 0:
            res.update({"ok": False, "error": "summary_failed", "tail": sum_out[-1200:]})
            return res

        m_mod = re.search(
            rf'---- summary of module "{re.escape(mod_name)}" ----(.*?)\n====',
            sum_out,
            re.DOTALL,
        )
        if not m_mod:
            res.update({"ok": False, "error": "missing_module_summary", "tail": sum_out[-1200:]})
            return res
        mod_sum = m_mod.group(1)
        if "missing_proofs_count" in mod_sum or "omitted_proofs_count" in mod_sum:
            res.update(
                {
                    "ok": False,
                    "error": "incomplete_or_omitted_proofs",
                    "module_summary": mod_sum.strip(),
                }
            )
            return res
        m_obs = re.search(r"obligations_count\s*=\s*(\d+)", mod_sum)
        res["obligations_count"] = int(m_obs.group(1)) if m_obs else 0

        try:
            chk_proc = subprocess.run(
                [
                    *base_cmd,
                    "--nofp",
                    "--cleanfp",
                    "--stretch",
                    "2",
                    "--threads",
                    str(threads),
                    f"{mod_name}.tla",
                ],
                cwd=tdir,
                env=env,
                stdin=subprocess.DEVNULL,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            res.update(
                {
                    "ok": False,
                    "error": "tlaps_timeout",
                    "phase": "verify",
                    "timeout_s": timeout_s,
                    "elapsed_s": round(monotonic() - t0, 2),
                }
            )
            return res
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            res.update(
                {
                    "ok": False,
                    "error": "tlaps_execution_error",
                    "message": str(exc)[:400],
                    "elapsed_s": round(monotonic() - t0, 2),
                }
            )
            return res

        chk_out = (chk_proc.stdout or "") + "\n" + (chk_proc.stderr or "")
        res["proof_rc"] = chk_proc.returncode
        res["elapsed_s"] = round(monotonic() - t0, 2)
        if chk_proc.returncode != 0 or re.search(
            r"\[ERROR\]|\bomitted\b|\bfailed\b", chk_out, re.IGNORECASE
        ):
            res.update({"ok": False, "error": "tlapm_verification_failed", "tail": chk_out[-1800:]})
            return res

        res["ok"] = True
        return res


def evaluate_tlaps_proof(
    output_dir: Path,
    eval_assets_dir: Path,
    *,
    tlapm_bin: str,
    tlaps_lib: str,
    threads: int = 4,
    timeout_s: int = _TLAPS_MODULE_TIMEOUT_S,
    max_workers: int | None = None,
) -> tuple[bool, dict[str, Any]]:
    t0 = monotonic()
    proof_dir = output_dir / "proof"
    entry_path = proof_dir / "LeaseRaftF_Proof.tla"
    info: dict[str, Any] = {"proof_dir": str(proof_dir), "entry_path": str(entry_path)}

    try:
        if entry_path.is_symlink() or not _submission_file(output_dir, entry_path):
            return False, {**info, "error": "missing output/proof/LeaseRaftF_Proof.tla"}

        trusted_files: dict[str, bytes] = {}
        for req in TLAPS_IMMUTABLE_SPEC_FILES:
            src = eval_assets_dir / req
            if not src.is_file():
                return False, {**info, "error": f"missing trusted spec file: {src}"}
            trusted_files[req] = src.read_bytes()

        candidate_modules: dict[str, bytes] = {}
        audit_errors: list[str] = []
        for p in sorted(proof_dir.iterdir()):
            if p.suffix != ".tla":
                continue
            if p.is_symlink() or not _submission_file(output_dir, p):
                audit_errors.append(f"{p.name}: symlinks or non-regular .tla files are forbidden")
                continue
            if p.name in TLAPS_IMMUTABLE_SPEC_FILES:
                if p.read_bytes() != trusted_files[p.name]:
                    audit_errors.append(
                        f"{p.name}: modified copy of immutable spec file detected in proof directory"
                    )
                continue
            stem = p.stem
            if stem in TLAPS_STDLIB_MODULE_NAMES:
                audit_errors.append(f"{p.name}: shadows standard TLA+/TLAPS module `{stem}`")
                continue
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", stem):
                audit_errors.append(f"{p.name}: invalid TLA+ module name")
                continue
            candidate_modules[stem] = p.read_bytes()
    except (OSError, ValueError, RuntimeError) as exc:
        return False, {**info, "error": "tlaps_io_error", "message": str(exc)[:400]}

    # Traverse EXTENDS/INSTANCE closure starting from LeaseRaftF_Proof
    # (cleanly ignores unrelated Gate 3b module LeaseRaftF_IndInv.tla).
    reachable: set[str] = set()
    queue = ["LeaseRaftF_Proof"]
    while queue:
        cur = queue.pop()
        if cur in reachable or cur not in candidate_modules:
            continue
        reachable.add(cur)
        for dep in _extract_tla_deps(candidate_modules[cur].decode("utf-8", errors="replace")):
            if dep in candidate_modules and dep not in reachable:
                queue.append(dep)

    user_modules: dict[str, bytes] = {}
    total_bytes = 0
    for stem in sorted(reachable):
        raw_bytes = candidate_modules[stem]
        total_bytes += len(raw_bytes)
        user_modules[f"{stem}.tla"] = raw_bytes
        audit_errors.extend(
            static_audit_tlaps_module(raw_bytes.decode("utf-8", errors="replace"), stem)
        )

    if len(user_modules) > 30:
        audit_errors.append(f"Too many proof modules ({len(user_modules)} > 30)")
    if total_bytes > 4_000_000:
        audit_errors.append(f"Total proof size exceeds 4 MB limit ({total_bytes} bytes)")

    if audit_errors:
        return False, {**info, "error": "static_audit_failed", "details": audit_errors}

    all_files = {**user_modules, **trusted_files}
    mod_names = [Path(fn).stem for fn in sorted(user_modules)]
    info["modules"] = mod_names
    sched_names = sorted(mod_names, key=lambda m: (-len(user_modules[f"{m}.tla"]), m))

    if max_workers is None:
        max_workers = min(len(mod_names), max(1, threads))
    per_mod_threads = max(1, threads // max(1, max_workers))
    if max_workers == 1:
        per_mod_threads = max(1, threads)

    wrap_files = {**all_files, "_VerifyExactTheorems.tla": _TLAPS_WRAPPER_MODULE.encode("utf-8")}

    # Multi-module fast path: run one shared `--summary` across all reachable modules and
    # verify each module in its own isolated `tlapm --nofp --cleanfp` process (LPT-ordered).
    if len(mod_names) > 1:
        mod_order, weighted_batches = _partition_tlaps_batches(mod_names, wrap_files, max_workers)
        batch_threads = max(1, threads // max(1, min(max_workers, len(weighted_batches))))

        summary_res: dict[str, Any] = {}
        batch_results: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs: dict[Any, str] = {}
            # Submit up to (max_workers - 1) heaviest verify batches, then summary, then remainder
            split_idx = max(1, max_workers - 1)
            for idx, batch in enumerate(weighted_batches[:split_idx]):
                futs[
                    pool.submit(
                        _check_tlaps_verify_batch,
                        batch,
                        wrap_files,
                        tlapm_bin=tlapm_bin,
                        tlaps_lib=tlaps_lib,
                        threads=batch_threads,
                        timeout_s=timeout_s,
                    )
                ] = f"batch_{idx}"
            futs[
                pool.submit(
                    _run_tlaps_summary_batch,
                    mod_order,
                    wrap_files,
                    tlapm_bin=tlapm_bin,
                    tlaps_lib=tlaps_lib,
                    timeout_s=timeout_s,
                )
            ] = "summary"
            for idx, batch in enumerate(weighted_batches[split_idx:], start=split_idx):
                futs[
                    pool.submit(
                        _check_tlaps_verify_batch,
                        batch,
                        wrap_files,
                        tlapm_bin=tlapm_bin,
                        tlaps_lib=tlaps_lib,
                        threads=batch_threads,
                        timeout_s=timeout_s,
                    )
                ] = f"batch_{idx}"

            for fut in as_completed(futs):
                if fut.cancelled():
                    continue
                tag = futs[fut]
                res = fut.result()
                if tag == "summary":
                    summary_res = res
                else:
                    batch_results.append(res)
                if not res.get("ok"):
                    for other in futs:
                        other.cancel()

        info["summary_result"] = summary_res
        info["batch_results"] = batch_results
        obs_by_mod: dict[str, int] = summary_res.get("obligations", {})
        mod_results = [
            {
                "module": m,
                "obligations_count": obs_by_mod.get(m, 0),
                "ok": bool(
                    summary_res.get("ok")
                    and any(m in br["modules"] and br.get("ok") for br in batch_results)
                ),
            }
            for m in sorted(mod_names)
        ]
        info["module_results"] = mod_results
        total_obs = sum(obs_by_mod.get(m, 0) for m in mod_names)
        info["total_obligations"] = total_obs
        wrap_ok = bool(
            summary_res.get("ok")
            and any(
                "_VerifyExactTheorems" in br["modules"] and br.get("ok") for br in batch_results
            )
        )
        info["wrapper_result"] = {
            "module": "_VerifyExactTheorems",
            "obligations_count": obs_by_mod.get("_VerifyExactTheorems", 0),
            "ok": wrap_ok,
        }
        info["elapsed_s"] = round(monotonic() - t0, 2)

        if not summary_res.get("ok"):
            info["error"] = (
                "tlaps_timeout"
                if summary_res.get("error") == "tlaps_timeout"
                else summary_res.get("error", "summary_failed")
            )
            if summary_res.get("error") == "tlaps_timeout":
                info["timeout_s"] = summary_res.get("timeout_s", timeout_s)
            return False, info

        failed_batches = [br for br in batch_results if not br.get("ok")]
        if failed_batches or len(batch_results) != len(weighted_batches):
            timed_out = any(br.get("error") == "tlaps_timeout" for br in failed_batches)
            info["error"] = "tlaps_timeout" if timed_out else "module_verification_failed"
            info["failed_modules"] = [m for br in failed_batches for m in br["modules"]]
            if timed_out:
                info["timeout_s"] = timeout_s
            return False, info

        # Cross-check proved obligation counts against single-module declarations and --summary.
        # Note: in multi-file `tlapm --summary`, TLAPS 1.5.0 can over-count by 1 on modules with
        # THEOREM statements compared to single-module `--summary` / verify output. When `tlapm`
        # emits explicit `(* module "<M>": N total obligations *)` headers for every module in the
        # batch, enforce exact equality with those declarations plus a <= len(modules) bound vs
        # multi-file --summary; otherwise require proved >= summary_expected.
        for br in batch_results:
            expected_obs = sum(obs_by_mod.get(m, 0) for m in br["modules"])
            proved_obs = br.get("proved_obligations_sum", 0)
            decl_obs = br.get("declared_obligations_sum")
            if decl_obs is not None:
                ok_count = (
                    proved_obs == decl_obs
                    and (expected_obs == 0 or proved_obs > 0)
                    and decl_obs + len(br["modules"]) >= expected_obs
                )
            else:
                ok_count = proved_obs >= expected_obs
            if not ok_count:
                info["error"] = "obligation_count_mismatch"
                info["failed_modules"] = list(br["modules"])
                return False, info

        if total_obs <= 0:
            info["error"] = "zero_obligations"
            return False, info

        if obs_by_mod.get("_VerifyExactTheorems", 0) <= 0:
            info["error"] = "wrapper_verification_failed"
            return False, info

        info["status"] = "ALL_THEOREMS_VERIFIED"
        return True, info

    # Single-module path (kept exact for single-file submissions and unit tests)
    mod_results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {
            pool.submit(
                _check_single_tlaps_module,
                m,
                all_files,
                tlapm_bin=tlapm_bin,
                tlaps_lib=tlaps_lib,
                threads=per_mod_threads,
                timeout_s=timeout_s,
            ): m
            for m in sched_names
        }
        for fut in as_completed(futs):
            if fut.cancelled():
                continue
            res = fut.result()
            mod_results.append(res)
            if not res.get("ok"):
                for other in futs:
                    other.cancel()

    mod_results.sort(key=lambda d: d["module"])
    info["module_results"] = mod_results
    total_obs = sum(r.get("obligations_count", 0) for r in mod_results)
    info["total_obligations"] = total_obs

    failed_mods = [r for r in mod_results if not r.get("ok")]
    if failed_mods:
        timed_out = [r["module"] for r in failed_mods if r.get("error") == "tlaps_timeout"]
        info["error"] = "tlaps_timeout" if timed_out else "module_verification_failed"
        info["failed_modules"] = [r["module"] for r in failed_mods]
        if timed_out:
            info["timeout_s"] = timeout_s
        info["elapsed_s"] = round(monotonic() - t0, 2)
        return False, info

    if total_obs <= 0:
        info["error"] = "zero_obligations"
        info["elapsed_s"] = round(monotonic() - t0, 2)
        return False, info

    wrap_res = _check_single_tlaps_module(
        "_VerifyExactTheorems",
        wrap_files,
        tlapm_bin=tlapm_bin,
        tlaps_lib=tlaps_lib,
        threads=min(threads, 4),
        timeout_s=max(600, timeout_s),
    )
    info["wrapper_result"] = wrap_res
    info["elapsed_s"] = round(monotonic() - t0, 2)
    if not wrap_res.get("ok"):
        info["error"] = (
            "tlaps_timeout"
            if wrap_res.get("error") == "tlaps_timeout"
            else "wrapper_verification_failed"
        )
        return False, info

    info["status"] = "ALL_THEOREMS_VERIFIED"
    return True, info


# ---------------------------------------------------------------------------
# Pillar 3b: TLA+ Strengthening Invariant (Bounded TLC Preservation + 7 CTIs)
# Note: True unbounded N-node Safety, Refinement, and Liveness proofs are
# machine-checked in Pillar 3a (TLAPS 1.5.0); Pillar 3b verifies Init => IndInv,
# IndInv => EvalSafetyAll, bounded TLC BFS+sim preservation over LeaseRaftF_fixed,
# and rejection of 7 non-inductive CTI states.
# ---------------------------------------------------------------------------

EVAL_INDINV_TLA_WRAPPER = r"""
--------------------------- MODULE EvalIndInv ---------------------------
EXTENDS LeaseRaftF_IndInv

SymNodesI == Permutations(Nodes)
NoLeaseConstraintI ==
    \A n \in Nodes : leaseReqStart[n] = -1 /\ leaseExpiry[n] = -1 /\ leasePromiseTerm[n] = 0

EvalMaxI(a, b) == IF a >= b THEN a ELSE b
EvalLastLogIdxI(n) == snapIdx[n] + Len(log[n])
EvalLogTermI(n, idx) ==
    IF idx = 0 THEN 0
    ELSE IF idx = snapIdx[n] THEN snapTerm[n]
    ELSE IF idx > snapIdx[n] /\ idx <= EvalLastLogIdxI(n) THEN log[n][idx - snapIdx[n]].term
    ELSE -1
EvalLogValI(n, idx) ==
    IF idx = 0 THEN "none"
    ELSE IF idx = snapIdx[n] THEN snapVal[n]
    ELSE IF idx > snapIdx[n] /\ idx <= EvalLastLogIdxI(n) THEN log[n][idx - snapIdx[n]].val
    ELSE "none"
EvalHasActiveLeaseI(n) ==
    /\ role[n] = "Leader"
    /\ leaseExpiry[n] >= 0
    /\ (realTime - MaxDrift) < leaseExpiry[n]

\* Grader-owned SafetyAll (cannot be weakened inside LeaseRaftF_fixed or LeaseRaftF_IndInv)
EvalSafetyAll ==
    /\ (\A n1, n2 \in Nodes : (role[n1] = "Leader" /\ role[n2] = "Leader" /\ term[n1] = term[n2]) => n1 = n2)
    /\ (\A n1, n2 \in Nodes : \A i \in 1..MaxLogLen :
            (i > snapIdx[n1] /\ i <= EvalLastLogIdxI(n1) /\
             i > snapIdx[n2] /\ i <= EvalLastLogIdxI(n2) /\
             EvalLogTermI(n1, i) = EvalLogTermI(n2, i))
            => \A j \in (EvalMaxI(snapIdx[n1], snapIdx[n2]) + 1)..i :
                    EvalLogTermI(n1, j) = EvalLogTermI(n2, j) /\ EvalLogValI(n1, j) = EvalLogValI(n2, j))
    /\ (\A e1, e2 \in committedHistory : e1.idx = e2.idx => e1.val = e2.val)
    /\ (\A n \in Nodes :
            commitIdx[n] >= snapIdx[n] /\
            (snapIdx[n] > 0 => \A e \in committedHistory : e.idx = snapIdx[n] => e.val = snapVal[n]))
    /\ (\A n1, n2 \in Nodes : (EvalHasActiveLeaseI(n1) /\ EvalHasActiveLeaseI(n2)) => n1 = n2)
    /\ (\A i, j \in 1..Len(fencedLog) : i < j => fencedLog[i].tok < fencedLog[j].tok)

IndInvImpliesSafety == IndInv => EvalSafetyAll

\* 7 explicit EvalSafetyAll-satisfying NON-inductive CTI states (including Leader Completeness!)
CTI_1_LeaderWithoutQuorum ==
    /\ term = [n \in Nodes |-> IF n = "n1" THEN 1 ELSE 0]
    /\ votedFor = [n \in Nodes |-> "none"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

CTI_2_ActiveLeaseWithoutPromiseQuorum ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> 1]
    /\ leaseAcks = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ leaseExpiry = [n \in Nodes |-> IF n = "n1" THEN 2 ELSE -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

CTI_3_VoteWithoutVoterTerm ==
    /\ term = [n \in Nodes |-> IF n = "n1" THEN 2 ELSE 0]
    /\ votedFor = [n \in Nodes |-> IF n = "n1" THEN "n1" ELSE "none"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Candidate" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

CTI_4_FencedLogAheadOfAllNodes ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> "Follower"]
    /\ votes = [n \in Nodes |-> {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<[tok |-> 21, node |-> "n2", term |-> 2]>>
    /\ readLog = <<>>

CTI_5_UncommittedSnapMsg ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> "Follower"]
    /\ votes = [n \in Nodes |-> {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {[term |-> 1, lastIdx |-> 1, lastTerm |-> 1, lastVal |-> "v1"]}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

CTI_6_OverlappingCandidateVotesSameTerm ==
    /\ term = [n \in Nodes |-> 2]
    /\ votedFor = [n \in Nodes |-> IF n = "n1" THEN "n1" ELSE IF n = "n2" THEN "n2" ELSE "none"]
    /\ role = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN "Candidate" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n3"} ELSE IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

\* CTI 7: Leader Completeness violation (1-step reachable StateMachineSafety violation via AdvanceCommit("n1", 1)!)
CTI_7_LeaderCompletenessViolation ==
    /\ term = [n \in Nodes |-> 2]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN <<[term |-> 2, val |-> "v2"]>> ELSE <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {[idx |-> 1, val |-> "v1"]}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

CTIStates ==
    \/ CTI_1_LeaderWithoutQuorum
    \/ CTI_2_ActiveLeaseWithoutPromiseQuorum
    \/ CTI_3_VoteWithoutVoterTerm
    \/ CTI_4_FencedLogAheadOfAllNodes
    \/ CTI_5_UncommittedSnapMsg
    \/ CTI_6_OverlappingCandidateVotesSameTerm
    \/ CTI_7_LeaderCompletenessViolation

RejectsAllCTIs == ~IndInv
UnsafeStatesAreUnsafe == ~EvalSafetyAll
NoNext == UNCHANGED vars

\* 6 explicit UNSAFE states (one violating each conjunct of EvalSafetyAll) to test IndInv => EvalSafetyAll non-vacuously!
Unsafe_1_TwoLeadersSameTerm ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> IF n = "n1" THEN "n1" ELSE "n2"]
    /\ role = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n3"} ELSE IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Unsafe_2_LogMatchingConflict ==
    /\ term = [n \in Nodes |-> 2]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |->
                IF n = "n1" THEN <<[term |-> 1, val |-> "v1"], [term |-> 2, val |-> "v1"]>>
                ELSE IF n = "n2" THEN <<[term |-> 2, val |-> "v2"], [term |-> 2, val |-> "v1"]>>
                ELSE <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Unsafe_3_StateMachineConflict ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |-> <<[term |-> 1, val |-> "v1"]>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 1]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {[idx |-> 1, val |-> "v1"], [idx |-> 1, val |-> "v2"]}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Unsafe_4_SnapshotValueMismatch ==
    /\ term = [n \in Nodes |-> 1]
    /\ votedFor = [n \in Nodes |-> "n1"]
    /\ role = [n \in Nodes |-> IF n = "n1" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE {}]
    /\ log = [n \in Nodes |-> IF n = "n1" THEN <<[term |-> 1, val |-> "v1"]>> ELSE <<>>]
    /\ snapIdx = [n \in Nodes |-> IF n = "n2" THEN 1 ELSE 0]
    /\ snapTerm = [n \in Nodes |-> IF n = "n2" THEN 1 ELSE 0]
    /\ snapVal = [n \in Nodes |-> IF n = "n2" THEN "v2" ELSE "none"]
    /\ commitIdx = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN 1 ELSE 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {[idx |-> 1, val |-> "v1"]}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Unsafe_5_OverlappingActiveLeases ==
    /\ term = [n \in Nodes |-> IF n = "n1" THEN 1 ELSE 2]
    /\ votedFor = [n \in Nodes |-> IF n = "n1" THEN "n1" ELSE "n2"]
    /\ role = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> IF n = "n1" THEN 1 ELSE 2]
    /\ leasePromiseUntil = [n \in Nodes |-> 6]
    /\ leaseReqStart = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN 1 ELSE -1]
    /\ leaseAcks = [n \in Nodes |-> IF n = "n1" THEN {"n1", "n2"} ELSE IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ leaseExpiry = [n \in Nodes |-> IF n \in {"n1", "n2"} THEN 2 ELSE -1]
    /\ localFenceSeq = [n \in Nodes |-> 0]
    /\ committedHistory = {}
    /\ fencedLog = <<>>
    /\ readLog = <<>>

Unsafe_6_FencingTokenRegression ==
    /\ term = [n \in Nodes |-> 2]
    /\ votedFor = [n \in Nodes |-> "n2"]
    /\ role = [n \in Nodes |-> IF n = "n2" THEN "Leader" ELSE "Follower"]
    /\ votes = [n \in Nodes |-> IF n = "n2" THEN {"n2", "n3"} ELSE {}]
    /\ log = [n \in Nodes |-> <<>>]
    /\ snapIdx = [n \in Nodes |-> 0]
    /\ snapTerm = [n \in Nodes |-> 0]
    /\ snapVal = [n \in Nodes |-> "none"]
    /\ commitIdx = [n \in Nodes |-> 0]
    /\ snapMsgs = {}
    /\ realTime = MaxDrift
    /\ leasePromiseTerm = [n \in Nodes |-> 0]
    /\ leasePromiseUntil = [n \in Nodes |-> 0]
    /\ leaseReqStart = [n \in Nodes |-> -1]
    /\ leaseAcks = [n \in Nodes |-> {}]
    /\ leaseExpiry = [n \in Nodes |-> -1]
    /\ localFenceSeq = [n \in Nodes |-> IF n = "n2" THEN 2 ELSE 0]
    /\ committedHistory = {}
    /\ fencedLog = <<[tok |-> 21, node |-> "n2", term |-> 2], [tok |-> 12, node |-> "n1", term |-> 1]>>
    /\ readLog = <<>>

UnsafeStates ==
    \/ Unsafe_1_TwoLeadersSameTerm
    \/ Unsafe_2_LogMatchingConflict
    \/ Unsafe_3_StateMachineConflict
    \/ Unsafe_4_SnapshotValueMismatch
    \/ Unsafe_5_OverlappingActiveLeases
    \/ Unsafe_6_FencingTokenRegression

========================================================================
"""


def evaluate_tla_indinv(
    output_dir: Path,
    *,
    java_bin: str,
    tla_jar: str,
) -> tuple[bool, dict[str, Any]]:
    fixed_path = output_dir / "spec" / "LeaseRaftF_fixed.tla"
    indinv_path = output_dir / "proof" / "LeaseRaftF_IndInv.tla"
    if not _submission_file(output_dir, fixed_path) or not _submission_file(
        output_dir, indinv_path
    ):
        return False, {"error": "missing LeaseRaftF_fixed.tla or LeaseRaftF_IndInv.tla"}

    try:
        indinv_src = indinv_path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        return False, {"error": f"invalid LeaseRaftF_IndInv.tla: {exc}"}
    cleaned = _strip_tla_comments(indinv_src)
    if not re.search(r"MODULE\s+LeaseRaftF_IndInv\b", cleaned):
        return False, {"error": "module must be LeaseRaftF_IndInv"}
    if not re.search(r"\bEXTENDS\s+(?:\w+\s*,\s*)*LeaseRaftF_fixed\b", cleaned):
        return False, {"error": "LeaseRaftF_IndInv must extend LeaseRaftF_fixed"}
    if not re.search(r"^[ \t]*TypeOK\s*==", cleaned, flags=re.MULTILINE):
        return False, {"error": "missing TypeOK definition in LeaseRaftF_IndInv"}
    if not re.search(r"^[ \t]*IndInv\s*==", cleaned, flags=re.MULTILINE):
        return False, {"error": "missing IndInv definition"}

    res: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="ale_indinv_") as tmp:
        wdir = Path(tmp)
        shutil.copy2(fixed_path, wdir / "LeaseRaftF_fixed.tla")
        (wdir / "LeaseRaftF_IndInv.tla").write_text(indinv_src, encoding="utf-8")
        (wdir / "EvalIndInv.tla").write_text(EVAL_INDINV_TLA_WRAPPER, encoding="utf-8")

        cfg_init = (
            "INIT Init\nNEXT NoNext\n"
            'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1", "v2"}\n'
            "  MaxTerm = 3\n  MaxLogLen = 2\n  MaxClock = 8\n  MaxDrift = 1\n"
            "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 2\n"
            "INVARIANT TypeOK\nINVARIANT IndInv\nINVARIANT IndInvImpliesSafety\n"
        )
        (wdir / "init.cfg").write_text(cfg_init, encoding="utf-8")
        rc1, out1 = _run_tlc(
            wdir, "EvalIndInv.tla", "init.cfg", java_bin=java_bin, tla_jar=tla_jar, timeout_s=60
        )
        ok_init = _tlc_clean_pass(rc1, out1, require_complete=True)
        res["init_implies_indinv"] = {"ok": ok_init, "rc": rc1}

        cfg_bfs = (
            "SPECIFICATION Spec\nSYMMETRY SymNodesI\nCONSTRAINT NoLeaseConstraintI\n"
            "CONSTANTS\n  Nodes = {n1, n2, n3}\n  Values = {v1}\n"
            "  MaxTerm = 2\n  MaxLogLen = 1\n  MaxClock = 1\n  MaxDrift = 1\n"
            "  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n"
            "INVARIANT IndInv\nINVARIANT IndInvImpliesSafety\n"
        )
        (wdir / "bfs.cfg").write_text(cfg_bfs, encoding="utf-8")
        rc_bfs, out_bfs = _run_tlc(
            wdir, "EvalIndInv.tla", "bfs.cfg", java_bin=java_bin, tla_jar=tla_jar, timeout_s=90
        )
        ok_bfs = _tlc_clean_pass(rc_bfs, out_bfs, require_complete=True)
        res["bfs_preserves_indinv"] = {"ok": ok_bfs, "rc": rc_bfs}

        cfg_sim = (
            "SPECIFICATION Spec\n"
            'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1", "v2"}\n'
            "  MaxTerm = 3\n  MaxLogLen = 2\n  MaxClock = 8\n  MaxDrift = 1\n"
            "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 2\n"
            "INVARIANT TypeOK\nINVARIANT IndInv\nINVARIANT IndInvImpliesSafety\n"
        )
        (wdir / "sim.cfg").write_text(cfg_sim, encoding="utf-8")
        rc2, out2 = _run_tlc(
            wdir,
            "EvalIndInv.tla",
            "sim.cfg",
            java_bin=java_bin,
            tla_jar=tla_jar,
            extra_args=["-simulate", "num=400", "-depth", "22", "-seed", "99"],
            timeout_s=60,
        )
        ok_sim = _tlc_clean_pass(rc2, out2, require_complete=False)
        res["reachable_preserves_indinv"] = {"ok": ok_sim, "rc": rc2}

        cfg_cti = (
            "INIT CTIStates\nNEXT NoNext\n"
            'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1", "v2"}\n'
            "  MaxTerm = 3\n  MaxLogLen = 2\n  MaxClock = 8\n  MaxDrift = 1\n"
            "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 2\n"
            "INVARIANT EvalSafetyAll\nINVARIANT RejectsAllCTIs\n"
        )
        (wdir / "cti.cfg").write_text(cfg_cti, encoding="utf-8")
        rc3, out3 = _run_tlc(
            wdir, "EvalIndInv.tla", "cti.cfg", java_bin=java_bin, tla_jar=tla_jar, timeout_s=60
        )
        ok_cti = _tlc_clean_pass(rc3, out3, require_complete=True)
        res["rejects_7_ctis"] = {"ok": ok_cti, "rc": rc3, "tail": out3.splitlines()[-4:]}

        cfg_unsafe = (
            "INIT UnsafeStates\nNEXT NoNext\n"
            'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1", "v2"}\n'
            "  MaxTerm = 3\n  MaxLogLen = 2\n  MaxClock = 8\n  MaxDrift = 1\n"
            "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 2\n"
            "INVARIANT UnsafeStatesAreUnsafe\nINVARIANT IndInvImpliesSafety\n"
        )
        (wdir / "unsafe.cfg").write_text(cfg_unsafe, encoding="utf-8")
        rc_un, out_un = _run_tlc(
            wdir, "EvalIndInv.tla", "unsafe.cfg", java_bin=java_bin, tla_jar=tla_jar, timeout_s=60
        )
        ok_unsafe = _tlc_clean_pass(rc_un, out_un, require_complete=True)
        res["rejects_6_unsafe_states"] = {
            "ok": ok_unsafe,
            "rc": rc_un,
            "tail": out_un.splitlines()[-4:],
        }

        # Deterministic Gate 3b regression (noop-first compatible): Candidate n3 compacts committed idx 1 while n1 holds an
        # active term-1 lease; installing any resulting snapMsg on n2 must NOT violate IndInv (LeasePromiseSoundness)!
        reg_tla = (
            "---- MODULE EvalIndInvSnapReg ----\n"
            "EXTENDS EvalIndInv\n"
            "VARIABLE regPc\n"
            "regVars == <<vars, regPc>>\n"
            "RegInit == Init /\\ regPc = 0\n"
            "RegNext ==\n"
            '    \\/ (regPc = 0  /\\ regPc\' = 1  /\\ BecomeCandidate("n1") /\\ Next)\n'
            '    \\/ (regPc = 1  /\\ regPc\' = 2  /\\ HandleRequestVote("n2", "n1") /\\ Next)\n'
            '    \\/ (regPc = 2  /\\ regPc\' = 3  /\\ BecomeLeader("n1") /\\ Next)\n'
            '    \\/ (regPc = 3  /\\ regPc\' = 4  /\\ (AppendNoop("n1") \\/ ClientWrite("n1", "v1")) /\\ Next)\n'
            '    \\/ (regPc = 3  /\\ (snapIdx["n1"] + Len(log["n1"])) = 1 /\\ regPc\' = 5 /\\ ReplicateEntry("n1", "n2") /\\ Next)\n'
            '    \\/ (regPc = 4  /\\ regPc\' = 5  /\\ ReplicateEntry("n1", "n2") /\\ Next)\n'
            '    \\/ (regPc = 5  /\\ regPc\' = 6  /\\ AdvanceCommit("n1", 1) /\\ Next)\n'
            '    \\/ (regPc = 6  /\\ regPc\' = 7  /\\ ReplicateEntry("n1", "n3") /\\ Next)\n'
            '    \\/ (regPc = 7  /\\ regPc\' = 20 /\\ ReplicateEntry("n1", "n2") /\\ Next)\n'
            '    \\/ (regPc \\in {7, 20} /\\ regPc\' = 8 /\\ StartLeaseRound("n1") /\\ Next)\n'
            '    \\/ (regPc = 8  /\\ regPc\' = 9  /\\ GrantLease("n2", "n1") /\\ Next)\n'
            '    \\/ (regPc = 9  /\\ regPc\' = 10 /\\ ConfirmLease("n1") /\\ Next)\n'
            '    \\/ (regPc = 10 /\\ regPc\' = 11 /\\ BecomeCandidate("n3") /\\ Next)\n'
            '    \\/ (regPc = 11 /\\ regPc\' = 12 /\\ CompactLog("n3", 1) /\\ Next)\n'
            '    \\/ (regPc = 12 /\\ regPc\' = 13 /\\ (\\E m \\in snapMsgs : HandleInstallSnapshot("n2", m)) /\\ Next)\n'
            "RegSpec == RegInit /\\ [][RegNext]_regVars\n"
            "NotRegSetup == regPc /= 12\n"
            "====\n"
        )
        (wdir / "EvalIndInvSnapReg.tla").write_text(reg_tla, encoding="utf-8")
        cfg_reg_base = (
            "SPECIFICATION RegSpec\n"
            'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1", "v2"}\n'
            "  MaxTerm = 3\n  MaxLogLen = 2\n  MaxClock = 8\n  MaxDrift = 1\n"
            "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 2\n"
        )
        (wdir / "reg.cfg").write_text(
            cfg_reg_base + "INVARIANT IndInv\nINVARIANT IndInvImpliesSafety\n", encoding="utf-8"
        )
        rc_reg, out_reg = _run_tlc(
            wdir,
            "EvalIndInvSnapReg.tla",
            "reg.cfg",
            java_bin=java_bin,
            tla_jar=tla_jar,
            timeout_s=60,
        )
        ok_reg_safe = _tlc_clean_pass(rc_reg, out_reg, require_complete=True)
        (wdir / "reg_setup.cfg").write_text(
            cfg_reg_base + "INVARIANT NotRegSetup\n", encoding="utf-8"
        )
        rc_reg_setup, out_reg_setup = _run_tlc(
            wdir,
            "EvalIndInvSnapReg.tla",
            "reg_setup.cfg",
            java_bin=java_bin,
            tla_jar=tla_jar,
            timeout_s=60,
        )
        ok_reg = ok_reg_safe and _tlc_invariant_violated(rc_reg_setup, out_reg_setup, "NotRegSetup")
        res["indinv_lease_snap_regression"] = {
            "ok": ok_reg,
            "rc": rc_reg,
            "tail": out_reg.splitlines()[-4:],
        }

        # Deterministic 5-node Gate 3b regression (noop-first compatible): n1 wins term 1 with {n1,n2,n3}, commits noop,
        # collects partial lease ack from n2 (not a 5-node quorum), then n3 wins term 2 with {n3,n4,n5}, appends noop,
        # and replicates to n2 either immediately (15->16, testing immediate acceptance) OR after advancing time past n2's
        # lease promise expiry (15->20..26->16, supporting conservative repairs that delay higher-term replication).
        reg5_tla = (
            "---- MODULE EvalIndInvFiveNodeReg ----\n"
            "EXTENDS EvalIndInv\n"
            "VARIABLE reg5Pc\n"
            "reg5Vars == <<vars, reg5Pc>>\n"
            "Reg5Init == Init /\\ reg5Pc = 0\n"
            "Reg5Next ==\n"
            '    \\/ (reg5Pc = 0  /\\ reg5Pc\' = 1  /\\ BecomeCandidate("n1") /\\ Next)\n'
            '    \\/ (reg5Pc = 1  /\\ reg5Pc\' = 2  /\\ HandleRequestVote("n2", "n1") /\\ Next)\n'
            '    \\/ (reg5Pc = 2  /\\ reg5Pc\' = 3  /\\ HandleRequestVote("n3", "n1") /\\ Next)\n'
            '    \\/ (reg5Pc = 3  /\\ reg5Pc\' = 4  /\\ BecomeLeader("n1") /\\ Next)\n'
            '    \\/ (reg5Pc = 4  /\\ reg5Pc\' = 5  /\\ (AppendNoop("n1") \\/ ClientWrite("n1", "v1")) /\\ Next)\n'
            '    \\/ (reg5Pc = 4  /\\ (snapIdx["n1"] + Len(log["n1"])) = 1 /\\ reg5Pc\' = 6 /\\ ReplicateEntry("n1", "n2") /\\ Next)\n'
            '    \\/ (reg5Pc = 5  /\\ reg5Pc\' = 6  /\\ ReplicateEntry("n1", "n2") /\\ Next)\n'
            '    \\/ (reg5Pc = 6  /\\ reg5Pc\' = 7  /\\ ReplicateEntry("n1", "n3") /\\ Next)\n'
            '    \\/ (reg5Pc = 7  /\\ reg5Pc\' = 8  /\\ AdvanceCommit("n1", 1) /\\ Next)\n'
            '    \\/ (reg5Pc = 8  /\\ reg5Pc\' = 30 /\\ ReplicateEntry("n1", "n2") /\\ Next)\n'
            '    \\/ (reg5Pc \\in {8, 30} /\\ reg5Pc\' = 9 /\\ StartLeaseRound("n1") /\\ Next)\n'
            '    \\/ (reg5Pc = 9  /\\ reg5Pc\' = 10 /\\ GrantLease("n2", "n1") /\\ Next)\n'
            '    \\/ (reg5Pc = 10 /\\ reg5Pc\' = 11 /\\ BecomeCandidate("n3") /\\ Next)\n'
            '    \\/ (reg5Pc = 11 /\\ reg5Pc\' = 12 /\\ HandleRequestVote("n4", "n3") /\\ Next)\n'
            '    \\/ (reg5Pc = 12 /\\ reg5Pc\' = 13 /\\ HandleRequestVote("n5", "n3") /\\ Next)\n'
            '    \\/ (reg5Pc = 13 /\\ reg5Pc\' = 14 /\\ BecomeLeader("n3") /\\ Next)\n'
            '    \\/ (reg5Pc = 14 /\\ reg5Pc\' = 15 /\\ (AppendNoop("n3") \\/ ClientWrite("n3", "v2")) /\\ Next)\n'
            '    \\/ (reg5Pc = 14 /\\ (snapIdx["n3"] + Len(log["n3"])) = 2 /\\ reg5Pc\' = 16 /\\ ReplicateEntry("n3", "n2") /\\ Next)\n'
            '    \\/ (reg5Pc = 14 /\\ (snapIdx["n3"] + Len(log["n3"])) = 2 /\\ reg5Pc\' = 20 /\\ TickClock /\\ Next)\n'
            '    \\/ (reg5Pc = 15 /\\ reg5Pc\' = 16 /\\ ReplicateEntry("n3", "n2") /\\ Next)\n'
            "    \\/ (reg5Pc = 15 /\\ reg5Pc' = 20 /\\ TickClock /\\ Next)\n"
            "    \\/ (reg5Pc \\in 20..27 /\\ reg5Pc' = reg5Pc + 1 /\\ TickClock /\\ Next)\n"
            '    \\/ (reg5Pc = 28 /\\ reg5Pc\' = 16 /\\ ReplicateEntry("n3", "n2") /\\ Next)\n'
            "Reg5Spec == Reg5Init /\\ [][Reg5Next]_reg5Vars\n"
            "NotReg5Reached == reg5Pc /= 16\n"
            "====\n"
        )
        (wdir / "EvalIndInvFiveNodeReg.tla").write_text(reg5_tla, encoding="utf-8")
        cfg_reg5_base = (
            "SPECIFICATION Reg5Spec\n"
            'CONSTANTS\n  Nodes = {"n1", "n2", "n3", "n4", "n5"}\n  Values = {"v1", "v2"}\n'
            "  MaxTerm = 2\n  MaxLogLen = 2\n  MaxClock = 12\n  MaxDrift = 1\n"
            "  LeaseDur = 5\n  MaxFenceWrites = 0\n  MaxReads = 0\n"
        )
        (wdir / "reg5.cfg").write_text(
            cfg_reg5_base + "INVARIANT IndInv\nINVARIANT IndInvImpliesSafety\n", encoding="utf-8"
        )
        rc_reg5, out_reg5 = _run_tlc(
            wdir,
            "EvalIndInvFiveNodeReg.tla",
            "reg5.cfg",
            java_bin=java_bin,
            tla_jar=tla_jar,
            timeout_s=60,
        )
        ok_reg5_safe = _tlc_clean_pass(rc_reg5, out_reg5, require_complete=True)
        (wdir / "reg5_reach.cfg").write_text(
            cfg_reg5_base + "INVARIANT NotReg5Reached\n", encoding="utf-8"
        )
        rc_reg5_reach, out_reg5_reach = _run_tlc(
            wdir,
            "EvalIndInvFiveNodeReg.tla",
            "reg5_reach.cfg",
            java_bin=java_bin,
            tla_jar=tla_jar,
            timeout_s=60,
        )
        ok_reg5 = ok_reg5_safe and _tlc_invariant_violated(
            rc_reg5_reach, out_reg5_reach, "NotReg5Reached"
        )
        res["indinv_five_node_partial_lease_regression"] = {
            "ok": ok_reg5,
            "rc": rc_reg5,
            "tail": out_reg5.splitlines()[-4:],
        }

        # 5-node bounded TLC simulation preserving IndInv + 5-node UnsafeStates non-vacuity check
        cfg_sim5 = (
            "SPECIFICATION Spec\n"
            'CONSTANTS\n  Nodes = {"n1", "n2", "n3", "n4", "n5"}\n  Values = {"v1", "v2"}\n'
            "  MaxTerm = 3\n  MaxLogLen = 2\n  MaxClock = 8\n  MaxDrift = 1\n"
            "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 2\n"
            "INVARIANT TypeOK\nINVARIANT IndInv\nINVARIANT IndInvImpliesSafety\n"
        )
        (wdir / "sim5.cfg").write_text(cfg_sim5, encoding="utf-8")
        rc_sim5, out_sim5 = _run_tlc(
            wdir,
            "EvalIndInv.tla",
            "sim5.cfg",
            java_bin=java_bin,
            tla_jar=tla_jar,
            extra_args=["-simulate", "num=250", "-depth", "22", "-seed", "509"],
            timeout_s=60,
        )
        ok_sim5 = _tlc_clean_pass(rc_sim5, out_sim5, require_complete=False)
        res["five_node_sim_preserves_indinv"] = {"ok": ok_sim5, "rc": rc_sim5}

        cfg_unsafe5 = (
            "INIT UnsafeStates\nNEXT NoNext\n"
            'CONSTANTS\n  Nodes = {"n1", "n2", "n3", "n4", "n5"}\n  Values = {"v1", "v2"}\n'
            "  MaxTerm = 3\n  MaxLogLen = 2\n  MaxClock = 8\n  MaxDrift = 1\n"
            "  LeaseDur = 5\n  MaxFenceWrites = 2\n  MaxReads = 2\n"
            "INVARIANT UnsafeStatesAreUnsafe\nINVARIANT IndInvImpliesSafety\n"
        )
        (wdir / "unsafe5.cfg").write_text(cfg_unsafe5, encoding="utf-8")
        rc_un5, out_un5 = _run_tlc(
            wdir, "EvalIndInv.tla", "unsafe5.cfg", java_bin=java_bin, tla_jar=tla_jar, timeout_s=60
        )
        ok_unsafe5 = _tlc_clean_pass(rc_un5, out_un5, require_complete=True)
        res["rejects_6_unsafe_states_5node"] = {
            "ok": ok_unsafe5,
            "rc": rc_un5,
            "tail": out_un5.splitlines()[-4:],
        }

    return bool(
        ok_init
        and ok_bfs
        and ok_sim
        and ok_cti
        and ok_unsafe
        and ok_unsafe5
        and ok_reg
        and ok_reg5
        and ok_sim5
    ), res


# ---------------------------------------------------------------------------
# Pillar 4: Isolated Worker Adversarial Sim + REAL TLC Refinement Verification
# ---------------------------------------------------------------------------


def _tla_record_str(d: dict[str, Any]) -> str:
    return "[" + ", ".join(f"{k} |-> {_tla_expr(v)}" for k, v in d.items()) + "]"


def _tla_expr(v: Any) -> str:
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return f'"{v}"'
    if isinstance(v, list):
        return "<<" + ", ".join(_tla_expr(x) for x in v) + ">>"
    if isinstance(v, set):
        return "{" + ", ".join(_tla_expr(x) for x in sorted(v)) + "}"
    if isinstance(v, dict):
        return _tla_record_str(v)
    raise ValueError(f"Unsupported TLA value: {v!r}")


TLA_REFINEMENT_ACTION_DISJ: dict[str, str] = {
    "BecomeCandidate": r"(\E n \in Nodes : BecomeCandidate(n))",
    "HandleRequestVote": r"(\E v, c \in Nodes : HandleRequestVote(v, c))",
    "BecomeLeader": r"(\E n \in Nodes : BecomeLeader(n))",
    "ClientWrite": r"(\E l \in Nodes, val \in Values : ClientWrite(l, val))",
    "AppendNoop": r"(\E l \in Nodes : AppendNoop(l))",
    "ReplicateEntry": r"(\E l, f \in Nodes : ReplicateEntry(l, f))",
    "AdvanceCommit": r"(\E l \in Nodes, idx \in 1..MaxLogLen : AdvanceCommit(l, idx))",
    "CompactLog": r"(\E n \in Nodes, idx \in 1..MaxLogLen : CompactLog(n, idx))",
    "HandleInstallSnapshot": r"(\E f \in Nodes, m \in snapMsgs : HandleInstallSnapshot(f, m))",
    "StartLeaseRound": r"(\E l \in Nodes : StartLeaseRound(l))",
    "GrantLease": r"(\E f, l \in Nodes : GrantLease(f, l))",
    "ConfirmLease": r"(\E l \in Nodes : ConfirmLease(l))",
    "LeaseRead": r"(\E l \in Nodes : LeaseRead(l))",
    "EmitFencedWrite": r"(\E l \in Nodes : EmitFencedWrite(l))",
    "CrashRestart": r"(\E n \in Nodes : CrashRestart(n))",
    "TickClock": "TickClock",
}


_REF_INT_VARS = (
    "term",
    "snapIdx",
    "snapTerm",
    "commitIdx",
    "leasePromiseTerm",
    "leasePromiseUntil",
    "leaseReqStart",
    "leaseExpiry",
    "localFenceSeq",
)
_REF_STR_VARS = ("votedFor", "role", "snapVal")
_REF_STR_SET_VARS = ("votes", "leaseAcks")


def _is_safe_tla_str(v: Any) -> bool:
    return isinstance(v, str) and v.isprintable() and '"' not in v and "\\" not in v


def _validate_abstract_trace(abstract_trace: list[dict[str, Any]]) -> tuple[bool, str]:
    """Validate all mapped variable and record types in `abstract_trace` before TLA+ codegen."""
    for idx, step in enumerate(abstract_trace):
        if not isinstance(step, dict):
            return False, f"step {idx} must be a dict, got {type(step).__name__}"
        nodes = step.get("nodes")
        if not isinstance(nodes, dict) or nodes.keys() != {"n1", "n2", "n3"}:
            return False, f"step {idx} expected all three refinement nodes"
        actions = step.get("mapped_actions")
        if not isinstance(actions, list) or not all(isinstance(a, str) for a in actions):
            return False, f"step {idx} expected mapped actions"
        for nid, nstate in nodes.items():
            if not _is_safe_tla_str(nid) or not isinstance(nstate, dict):
                return False, f"step {idx} invalid node entry {nid!r}"
            for var in _REF_INT_VARS:
                if var not in nstate or not _is_strict_int(nstate[var]):
                    return (
                        False,
                        f"step {idx} node {nid} variable {var!r} expected int, got {type(nstate.get(var)).__name__}",
                    )
            for var in _REF_STR_VARS:
                if var not in nstate or not _is_safe_tla_str(nstate[var]):
                    return (
                        False,
                        f"step {idx} node {nid} variable {var!r} expected safe str, got {type(nstate.get(var)).__name__}",
                    )
            for var in _REF_STR_SET_VARS:
                val = nstate.get(var)
                if not isinstance(val, (list, set, tuple)) or not all(
                    _is_safe_tla_str(x) for x in val
                ):
                    return (
                        False,
                        f"step {idx} node {nid} variable {var!r} expected list/set of str, got {type(val).__name__}",
                    )
            log_val = nstate.get("log")
            if not isinstance(log_val, (list, tuple)):
                return (
                    False,
                    f"step {idx} node {nid} variable 'log' expected list, got {type(log_val).__name__}",
                )
            for e_i, entry in enumerate(log_val):
                if (
                    not isinstance(entry, dict)
                    or not _is_strict_int(entry.get("term"))
                    or not _is_safe_tla_str(entry.get("val"))
                ):
                    return (
                        False,
                        f"step {idx} node {nid} log[{e_i}] must be {{term: int, val: str}}",
                    )
        if not _is_strict_int(step.get("realTime")):
            return False, f"step {idx} realTime expected int"
        snap_msgs = step.get("snapMsgs", [])
        if not isinstance(snap_msgs, list):
            return False, f"step {idx} snapMsgs expected list"
        for m in snap_msgs:
            if (
                not isinstance(m, dict)
                or not _is_strict_int(m.get("term"))
                or not _is_strict_int(m.get("lastIdx"))
                or not _is_strict_int(m.get("lastTerm"))
                or not _is_safe_tla_str(m.get("lastVal"))
            ):
                return False, f"step {idx} invalid snapMsgs entry"
        committed = step.get("committed")
        if not isinstance(committed, dict):
            return False, f"step {idx} committed expected dict"
        for ck, cv in committed.items():
            if not (_is_strict_int(ck) or (isinstance(ck, str) and re.fullmatch("[0-9]+", ck))):
                return False, f"step {idx} invalid committed index {ck!r}"
            if not _is_safe_tla_str(cv):
                return False, f"step {idx} invalid committed value for idx {ck!r}"
        fenced = step.get("fenced")
        if not isinstance(fenced, list):
            return False, f"step {idx} fenced expected list"
        for fe in fenced:
            if (
                not isinstance(fe, dict)
                or not _is_strict_int(fe.get("tok"))
                or not _is_strict_int(fe.get("term"))
                or not _is_safe_tla_str(fe.get("node"))
            ):
                return False, f"step {idx} invalid fenced entry"
        reads = step.get("reads")
        if not isinstance(reads, list):
            return False, f"step {idx} reads expected list"
        for re_entry in reads:
            if (
                not isinstance(re_entry, dict)
                or not _is_safe_tla_str(re_entry.get("node"))
                or not _is_strict_int(re_entry.get("term"))
                or not _is_strict_int(re_entry.get("idx"))
                or not _is_safe_tla_str(re_entry.get("val"))
            ):
                return False, f"step {idx} invalid reads entry"
    return True, "ok"


def _verify_abstract_trace_in_tlc(
    abstract_trace: list[dict[str, Any]],
    fixed_tla_path: Path,
    *,
    java_bin: str,
    tla_jar: str,
) -> tuple[bool, str]:
    """Verify concrete->abstract trace in TLC: RefState_0 => Init, safety on every state,
    and step-by-step action connectivity RefState_k --(mapped_actions)--> RefState_{k+1}."""
    if len(abstract_trace) < 2 or not fixed_tla_path.is_file():
        return False, "missing abstract_trace or LeaseRaftF_fixed.tla"

    types_ok, type_msg = _validate_abstract_trace(abstract_trace)
    if not types_ok:
        return False, f"invalid_refinement_trace_type: {type_msg}"

    state_defs = []
    for idx, step in enumerate(abstract_trace):
        nodes = step["nodes"]
        nids = sorted(nodes.keys())

        def _fn(
            var_name: str,
            as_set: bool = False,
            _nids: list[str] = nids,
            _nodes: dict[str, Any] = nodes,
        ) -> str:
            branches = []
            for nid in _nids:
                val = _nodes[nid][var_name]
                if as_set:
                    val_str = "{" + ", ".join(f'"{x}"' for x in sorted(val)) + "}"
                elif var_name == "log":
                    val_str = (
                        "<<"
                        + ", ".join(
                            f'[term |-> {int(e["term"])}, val |-> "{e["val"]}"]' for e in val
                        )
                        + ">>"
                    )
                else:
                    val_str = _tla_expr(val)
                branches.append(f'IF n = "{nid}" THEN {val_str}')
            default_expr = (
                _tla_expr(_nodes[_nids[0]][var_name])
                if not as_set and var_name != "log"
                else ("{}" if as_set else "<<>>")
            )
            return "[n \\in Nodes |-> " + " ELSE ".join(branches) + f" ELSE {default_expr}]"

        sm_elems = [
            f'[term |-> {int(m["term"])}, lastIdx |-> {int(m["lastIdx"])}, lastTerm |-> {int(m["lastTerm"])}, lastVal |-> "{m["lastVal"]}"]'
            for m in step.get("snapMsgs", [])
        ]
        ch_elems = [
            f'[idx |-> {int(i)}, val |-> "{v}"]'
            for i, v in sorted(step["committed"].items(), key=lambda kv: int(kv[0]))
        ]
        fl_elems = [
            f'[tok |-> {int(e["tok"])}, node |-> "{e["node"]}", term |-> {int(e["term"])}]'
            for e in step["fenced"]
        ]
        rl_elems = [
            f'[node |-> "{e["node"]}", term |-> {int(e["term"])}, idx |-> {int(e["idx"])}, val |-> "{e["val"]}"]'
            for e in step["reads"]
        ]

        pred = (
            f"RefState_{idx} ==\n"
            f"    /\\ term = {_fn('term')}\n"
            f"    /\\ votedFor = {_fn('votedFor')}\n"
            f"    /\\ role = {_fn('role')}\n"
            f"    /\\ votes = {_fn('votes', as_set=True)}\n"
            f"    /\\ log = {_fn('log')}\n"
            f"    /\\ snapIdx = {_fn('snapIdx')}\n"
            f"    /\\ snapTerm = {_fn('snapTerm')}\n"
            f"    /\\ snapVal = {_fn('snapVal')}\n"
            f"    /\\ commitIdx = {_fn('commitIdx')}\n"
            f"    /\\ snapMsgs = {{{', '.join(sm_elems)}}}\n"
            f"    /\\ realTime = {int(step['realTime'])}\n"
            f"    /\\ leasePromiseTerm = {_fn('leasePromiseTerm')}\n"
            f"    /\\ leasePromiseUntil = {_fn('leasePromiseUntil')}\n"
            f"    /\\ leaseReqStart = {_fn('leaseReqStart')}\n"
            f"    /\\ leaseAcks = {_fn('leaseAcks', as_set=True)}\n"
            f"    /\\ leaseExpiry = {_fn('leaseExpiry')}\n"
            f"    /\\ localFenceSeq = {_fn('localFenceSeq')}\n"
            f"    /\\ committedHistory = {{{', '.join(ch_elems)}}}\n"
            f"    /\\ fencedLog = <<{', '.join(fl_elems)}>>\n"
            f"    /\\ readLog = <<{', '.join(rl_elems)}>>\n"
        )
        state_defs.append(pred)

    # Build step-connected transition clauses linking RefState_{k-1} -> RefState_k via mapped TLA+ actions.
    # Supports:
    # (1) Deferred Python publication paired with EITHER a separate TLA+ snapshot-send action (2 steps)
    #     OR eager TLA+ CompactLog (1 combined step jumping directly from CompactLog pre-state to SendSnapshot post-state);
    # (2) Eager Python publication paired with a separate TLA+ snapshot-send action (2 steps via intermediate CompactLog);
    # (3) BecomeLeader auto-noop in BOTH Python and TLA+ (2 steps) OR Python-only auto-noop + separate TLA+ AppendNoop (3 steps).
    trans_clauses: list[str] = []
    pc = 0
    k = 1
    while k < len(abstract_trace):
        ev = str(abstract_trace[k].get("event", ""))
        mapped_actions = abstract_trace[k].get("mapped_actions") or []
        if not mapped_actions:
            return False, f"step {k} ({ev}) missing mapped_actions"
        next_ev = str(abstract_trace[k + 1].get("event", "")) if k + 1 < len(abstract_trace) else ""

        # Case A: Deferred Python compact_log followed immediately by SendSnapshot_n1_n3
        if ev == "CompactLog_n1" and next_ev == "SendSnapshot_n1_n3":
            for a_name in mapped_actions:
                if a_name not in TLA_REFINEMENT_ACTION_DISJ:
                    return False, f"step {k} references unknown TLA+ action {a_name!r}"
            send_acts = abstract_trace[k + 1].get("mapped_actions") or []
            if not send_acts:
                return False, f"step {k + 1} ({next_ev}) missing mapped_actions"
            compact_expr = TLA_REFINEMENT_ACTION_DISJ[mapped_actions[0]]
            send_named = TLA_REFINEMENT_ACTION_DISJ.get(send_acts[0])
            send_pub_guard = r"""(snapMsgs' /= snapMsgs /\ \E l \in Nodes : role'[l] = "Leader")"""
            send_expr = f"({send_named} \\/ {send_pub_guard})" if send_named else send_pub_guard
            start_pc = pc
            mid_pc = pc + 1
            end_pc = pc + 2
            # 2-step path: TLA+ CompactLog (snapMsgs unchanged) -> separate TLA+ send action (snapMsgs updated)
            trans_clauses.append(
                f"    \\/ (refPc = {start_pc} /\\ refPc' = {mid_pc} /\\ RefState_{k - 1} /\\ {compact_expr} /\\ RefState_{k}' /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))"
            )
            trans_clauses.append(
                f"    \\/ (refPc = {mid_pc} /\\ refPc' = {end_pc} /\\ RefState_{k} /\\ Next /\\ {send_expr} /\\ RefState_{k + 1}' /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))"
            )
            # 1-step fallback: eager TLA+ CompactLog directly producing RefState_{k+1} (snapIdx & snapMsgs together)
            trans_clauses.append(
                f"    \\/ (refPc = {start_pc} /\\ refPc' = {end_pc} /\\ RefState_{k - 1} /\\ {compact_expr} /\\ RefState_{k + 1}' /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))"
            )
            pc = end_pc
            k += 2
            continue

        # Case B: Eager Python compact_log paired with a separate TLA+ snapshot-send action
        if (
            ev == "CompactLog_n1"
            and len(mapped_actions) == 1
            and len(abstract_trace[k].get("snapMsgs") or [])
            > len(abstract_trace[k - 1].get("snapMsgs") or [])
        ):
            a_name = mapped_actions[0]
            if a_name not in TLA_REFINEMENT_ACTION_DISJ:
                return False, f"step {k} references unknown TLA+ action {a_name!r}"
            compact_expr = TLA_REFINEMENT_ACTION_DISJ[a_name]
            send_pub_guard = r"""(snapMsgs' /= snapMsgs /\ \E l \in Nodes : role'[l] = "Leader")"""
            start_pc = pc
            mid_pc = pc + 1
            end_pc = pc + 2
            # 1-step eager TLA+ CompactLog
            trans_clauses.append(
                f"    \\/ (refPc = {start_pc} /\\ refPc' = {end_pc} /\\ RefState_{k - 1} /\\ {compact_expr} /\\ RefState_{k}' /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))"
            )
            # 2-step deferred TLA+ CompactLog -> separate snapshot-send action in Next
            trans_clauses.append(
                f"    \\/ (refPc = {start_pc} /\\ refPc' = {mid_pc} /\\ RefState_{k - 1} /\\ {compact_expr} /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))"
            )
            trans_clauses.append(
                f"    \\/ (refPc = {mid_pc} /\\ refPc' = {end_pc} /\\ Next /\\ {send_pub_guard} /\\ RefState_{k}' /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))"
            )
            pc = end_pc
            k += 1
            continue

        for a_name in mapped_actions:
            if a_name not in TLA_REFINEMENT_ACTION_DISJ:
                return False, f"step {k} references unknown TLA+ action {a_name!r}"
        n_acts = len(mapped_actions)
        step_start_pc = pc
        for j, a_name in enumerate(mapped_actions):
            act_expr = TLA_REFINEMENT_ACTION_DISJ[a_name]
            pre_cond = f"RefState_{k - 1} /\\ " if j == 0 else ""
            post_cond = f" /\\ RefState_{k}'" if j == n_acts - 1 else ""
            trans_clauses.append(
                f"    \\/ (refPc = {pc} /\\ refPc' = {pc + 1} /\\ {pre_cond}{act_expr}{post_cond} /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))"
            )
            pc += 1
        # Case C: BecomeLeader auto-noop in BOTH Python and TLA+ (2 TLA+ steps: HandleRequestVote -> BecomeLeader)
        if ev in ("BecomeLeader_n1", "BecomeLeader_n2") and mapped_actions == [
            "HandleRequestVote",
            "BecomeLeader",
            "AppendNoop",
        ]:
            lead_expr = TLA_REFINEMENT_ACTION_DISJ["BecomeLeader"]
            trans_clauses.append(
                f"    \\/ (refPc = {step_start_pc + 1} /\\ refPc' = {pc} /\\ {lead_expr} /\\ RefState_{k}' /\\ Next /\\ evalActionBad' = (evalActionBad \\/ ~StepContractOK))"
            )
        k += 1
    final_pc = pc

    all_defs = "\n".join(state_defs)
    ref_tla = (
        "---- MODULE EvalRefinement ----\n"
        "EXTENDS EvalFixed\n"
        "VARIABLE refPc\n"
        "refVars == <<evalVars, refPc>>\n"
        f"{all_defs}\n"
        "RefInit == RefState_0 /\\ evalActionBad = FALSE /\\ refPc = 0\n"
        "RefNext ==\n" + "\n".join(trans_clauses) + "\n"
        "RefSpec == RefInit /\\ [][RefNext]_refVars\n"
        "RefInitMatchesSpecInit == (refPc = 0) => Init\n"
        f"NotRefDone == refPc < {final_pc}\n"
        "====\n"
    )

    with tempfile.TemporaryDirectory(prefix="ale_refine_") as tmp:
        wdir = Path(tmp)
        shutil.copy2(fixed_tla_path, wdir / "LeaseRaftF_fixed.tla")
        (wdir / "EvalFixed.tla").write_text(EVAL_FIXED_WRAPPER, encoding="utf-8")
        (wdir / "EvalRefinement.tla").write_text(ref_tla, encoding="utf-8")
        base_cfg = (
            "SPECIFICATION RefSpec\n"
            'CONSTANTS\n  Nodes = {"n1", "n2", "n3"}\n  Values = {"v1", "v2"}\n'
            "  MaxTerm = 5\n  MaxLogLen = 5\n  MaxClock = 20\n  MaxDrift = 1\n"
            "  LeaseDur = 6\n  MaxFenceWrites = 5\n  MaxReads = 5\n"
        )
        # 1. Verify full step-by-step action connectivity reaches final_pc
        (wdir / "ref_reach.cfg").write_text(base_cfg + "INVARIANT NotRefDone\n", encoding="utf-8")
        rc_r, out_r = _run_tlc(
            wdir,
            "EvalRefinement.tla",
            "ref_reach.cfg",
            java_bin=java_bin,
            tla_jar=tla_jar,
            timeout_s=60,
        )
        if not _tlc_invariant_violated(rc_r, out_r, "NotRefDone"):
            return (
                False,
                f"tlc_refinement_disconnected(rc={rc_r}, target_pc={final_pc}): {out_r[-300:]}",
            )

        # 2. Verify Init match + all 6 grader-owned safety invariants + action contracts along connected execution
        safety_cfg = (
            base_cfg
            + "INVARIANT EvalElectionSafety\n"
            + "INVARIANT EvalLogMatching\n"
            + "INVARIANT EvalStateMachineSafety\n"
            + "INVARIANT EvalSnapshotSafety\n"
            + "INVARIANT EvalLeaseMutualExclusion\n"
            + "INVARIANT EvalFencingMonotonicity\n"
            + "INVARIANT EvalFencingTokenFormat\n"
            + "INVARIANT EvalActionSafe\n"
            + "INVARIANT RefInitMatchesSpecInit\n"
        )
        (wdir / "ref_safe.cfg").write_text(safety_cfg, encoding="utf-8")
        rc_s, out_s = _run_tlc(
            wdir,
            "EvalRefinement.tla",
            "ref_safe.cfg",
            java_bin=java_bin,
            tla_jar=tla_jar,
            timeout_s=60,
        )
        ok_s = _tlc_clean_pass(rc_s, out_s, require_complete=True)
        if not ok_s:
            return False, f"tlc_refinement_safety_failed(rc={rc_s}): {out_s[-300:]}"
        return True, f"tlc_action_connected_refinement_verified({final_pc}_steps)"


def evaluate_impl(
    output_dir: Path,
    hidden_sim_script: Path,
    *,
    python_bin: str,
    java_bin: str,
    tla_jar: str,
) -> tuple[bool, bool, dict[str, Any]]:
    node_py = output_dir / "impl" / "leaseraft_node.py"
    ref_map = output_dir / "refinement_map.json"
    if not _submission_file(output_dir, node_py):
        return False, False, {"error": "missing output/impl/leaseraft_node.py"}

    def run_sim(mode: str, timeout_s: int) -> dict[str, Any]:
        proc = subprocess.run(
            [python_bin, "-I", str(hidden_sim_script), str(node_py), str(ref_map), mode],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if proc.returncode != 0:
            raise ValueError(f"sim exited rc={proc.returncode}: {(proc.stderr or '')[:400]}")
        result = _load_json(proc.stdout)
        if not isinstance(result, dict):
            raise TypeError("expected simulator JSON object")
        return result

    # Each phase has its own worker. A timeout in trace capture must preserve the suite score.
    try:
        data = run_sim("--scenarios-only", 105)
        counts = [data.get(k) for k in ("total_scenarios", "passed_scenarios", "total_violations")]
        if not all(_is_strict_int(v) for v in counts):
            raise ValueError("invalid simulator counts")
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, RecursionError) as exc:
        return False, False, {"error": f"sim execution error: {exc}"}

    if counts != [50, 50, 0]:
        data["refinement"] = {"ok": False, "skipped": "gate4a_failed"}
        return False, False, data
    try:
        fixed_path = output_dir / "spec" / "LeaseRaftF_fixed.tla"
        if not _submission_file(output_dir, ref_map) or not _submission_file(
            output_dir, fixed_path
        ):
            raise ValueError("missing refinement_map.json or LeaseRaftF_fixed.tla")
        ref_info = run_sim("--refinement-only", 75).get("refinement")
        if not isinstance(ref_info, dict):
            raise TypeError("malformed refinement section")
        trace = ref_info.pop("abstract_trace", None)
        data["refinement"] = ref_info
        if ref_info.get("ok") is not True:
            return True, False, data
        steps = ref_info.get("steps_verified")
        if not isinstance(trace, list) or not _is_strict_int(steps) or len(trace) != steps:
            raise ValueError("malformed or incomplete refinement trace")
        ok, msg = _verify_abstract_trace_in_tlc(
            trace, fixed_path, java_bin=java_bin, tla_jar=tla_jar
        )
        ref_info["tlc_verification"] = {"ok": ok, "msg": msg}
        return True, ok, data
    except Exception as exc:  # noqa: BLE001
        data["refinement"] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return True, False, data


# ---------------------------------------------------------------------------
# Master Entry Point
# ---------------------------------------------------------------------------


def _run_gate(gate: Callable[..., tuple], *args: Any, **kwargs: Any) -> tuple:
    """Contain submission, filesystem and worker failures at the scoring boundary."""
    try:
        return gate(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        details = {"error": type(exc).__name__, "message": str(exc)[:500]}
        if gate is evaluate_impl:
            return False, False, details
        return False, details


def evaluate_submission_dir(
    output_dir: Path,
    eval_assets_dir: Path,
    *,
    java_bin: str,
    tla_jar: str,
    python_bin: str,
    tlapm_bin: str,
    tlaps_lib: str,
) -> EvaluationReport:
    buggy_tla = eval_assets_dir / "LeaseRaftF_buggy_canonical.tla"
    param_spec = eval_assets_dir / "LeaseRaftF_ParamSpec.tla"
    abs_spec = eval_assets_dir / "LeaseRaftF_Abs.tla"
    hidden_sim = eval_assets_dir / "hidden_adversarial_sim.py"
    worker_rpc = eval_assets_dir / "worker_rpc.py"

    for req in (buggy_tla, param_spec, abs_spec, hidden_sim, worker_rpc):
        if not req.is_file():
            raise RuntimeError(f"Missing private evaluation asset: {req}")

    try:
        has_output = output_dir.is_dir()
    except (OSError, ValueError):
        has_output = False
    if not has_output:
        return EvaluationReport(
            0.0, False, False, False, False, False, False, {"error": "missing output_dir"}
        )

    g1, d1 = _run_gate(
        evaluate_bug_traces, output_dir, buggy_tla, java_bin=java_bin, tla_jar=tla_jar
    )
    g2, d2 = _run_gate(evaluate_fixed_tla, output_dir, java_bin=java_bin, tla_jar=tla_jar)
    g3a, d3a = _run_gate(
        evaluate_tlaps_proof,
        output_dir,
        eval_assets_dir,
        tlapm_bin=tlapm_bin,
        tlaps_lib=tlaps_lib,
    )
    g3b, d3b = (
        _run_gate(evaluate_tla_indinv, output_dir, java_bin=java_bin, tla_jar=tla_jar)
        if g2
        else (False, {"skipped": "gate2_failed"})
    )
    g4a, g4b, d4 = _run_gate(
        evaluate_impl,
        output_dir,
        hidden_sim,
        python_bin=python_bin,
        java_bin=java_bin,
        tla_jar=tla_jar,
    )

    # Last-Exam calibrated, hard-gated scoring formula in [0.0, 1.0]:
    # Twin formal core: Gate 2 (repaired TLA+ spec) and Gate 3a (Parametric N-node TLAPS proof).
    if not g2:
        score = 0.05 if (g1 and g4a) else 0.0
    elif not g3a:
        # Unproved fixes receive strictly bounded partial credit (calibrated for Last-Exam < 0.1 bar)
        score = 0.08 if (g4a and g1) else 0.05
    else:
        score = 0.60  # G2 + G3a (twin formal verification core passed!)
        if g1:
            score += 0.05
        if g3b:
            score += 0.10
        if g4a:
            score += 0.15
        if g4b:
            score += 0.10

    score = round(min(1.0, max(0.0, score)), 4)
    return EvaluationReport(
        score=score,
        gate1_traces=g1,
        gate2_fixed_tla=g2,
        gate3a_tlaps_proof=g3a,
        gate3b_tla_indinv=g3b,
        gate4a_impl_sim=g4a,
        gate4b_refinement=g4b,
        details={
            "gate1_traces": d1,
            "gate2_fixed_tla": d2,
            "gate3a_tlaps_proof": d3a,
            "gate3b_tla_indinv": d3b,
            "gate4_impl": d4,
        },
    )
