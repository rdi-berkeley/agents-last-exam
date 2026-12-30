import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import uuid

from circuit_check import audit_source


class SubmissionError(Exception):
    pass


def run_lean(arguments: list[str], working_dir: Path, environment: dict, log: Path,
             timeout: float, *, trusted: bool = False) -> None:
    if timeout <= 0:
        raise TimeoutError("proof verification exceeded its resource deadline")
    try:
        with log.open("w") as stream:
            process = subprocess.run(arguments, cwd=working_dir, env=environment, stdout=stream,
                                     stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("proof verification exceeded its resource deadline") from error
    if process.returncode < 0 or process.returncode in (137, 143):
        raise RuntimeError(f"Lean was interrupted by a signal/resource failure: {process.returncode}")
    if process.returncode:
        with log.open() as stream:
            excerpt = stream.read(8000)
        failure = RuntimeError if trusted else SubmissionError
        raise failure(f"Lean rejected {arguments[-1]} (exit {process.returncode}): {excerpt}")


def compile_proof(output: Path, workspace: Path, circuit: dict, stage: Path, timeout: int = 3000) -> dict:
    started = time.monotonic()
    workspace.mkdir(parents=True, exist_ok=True)
    source_root = workspace / "source"
    source_root.mkdir()
    logs = workspace / "logs"
    logs.mkdir()
    trusted_paths = Path("/opt/mathlib-path").read_text().strip().split(":")
    trusted_paths.extend(["/opt/lean/lib/lean"])
    environment = dict(os.environ, LEAN_PATH=str(source_root) + ":" + ":".join(trusted_paths))
    compiler = "/opt/lean/bin/lean"
    records = []

    def command(arguments: list[str], log: Path, *, trusted: bool = False, working_dir: Path = source_root) -> None:
        run_lean(arguments, working_dir, environment, log,
                 timeout - (time.monotonic() - started), trusted=trusted)

    dependencies = {}
    visiting = set()
    try:
        supplied_spec = output / "CircuitSpec.lean"
        pristine_spec = stage / "assets/CircuitSpec.lean"
        if supplied_spec.exists() and supplied_spec.read_bytes() != pristine_spec.read_bytes():
            raise SubmissionError("submitted CircuitSpec.lean differs from the fixed specification")
        shutil.copyfile(pristine_spec, source_root / "CircuitSpec.lean")
        command([compiler, "-j", "1", "-o", "CircuitSpec.olean", "CircuitSpec.lean"], logs / "CircuitSpec.log", trusted=True)
        command([compiler, "-R", str(stage), "-j", "1", "-o", str(workspace / "Imports.olean"), str(stage / "Imports.lean")], logs / "import-parser.log", trusted=True)

        def visit(relative: Path) -> None:
            if relative in dependencies or relative == Path("CircuitSpec.lean"):
                return
            if relative in visiting:
                raise SubmissionError("cyclic local module imports")
            candidate = output / relative
            if not candidate.is_file():
                if any((Path(prefix) / relative.with_suffix(".olean")).is_file() for prefix in trusted_paths):
                    return
                raise SubmissionError(f"missing source dependency: {relative}")
            if not candidate.resolve().is_relative_to(output.resolve()):
                raise SubmissionError(f"source dependency escapes output: {relative}")
            visiting.add(relative)
            destination = source_root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(candidate, destination)
            import_log = logs / (str(relative).replace("/", "_") + ".imports.json")
            command([compiler, "-j", "1", "-R", str(stage), "--run", str(stage / "Imports.lean"), str(destination)], import_log)
            imports = [Path(item) for item in json.loads(import_log.read_text())]
            for imported in imports:
                visit(imported)
            dependencies[relative] = imports
            visiting.remove(relative)

        if not (output / "Solution.lean").is_file():
            raise SubmissionError("missing Solution.lean")
        visit(Path("Solution.lean"))
        completed = {Path("CircuitSpec.lean")}
        pending = set(dependencies)

        def compile_one(relative: Path) -> dict:
            before = time.monotonic()
            log = logs / (str(relative).replace("/", "_") + ".log")
            command([compiler, "-j", "1", "-R", str(output), "-o",
                     str(source_root / relative.with_suffix(".olean")), str(output / relative)],
                    log, working_dir=output)
            return {"module": str(relative), "seconds": time.monotonic() - before}

        while pending:
            ready = sorted(relative for relative in pending
                           if all(dep in completed or dep not in dependencies for dep in dependencies[relative]))
            if not ready:
                raise SubmissionError("unresolvable local module imports")
            records.extend(compile_one(relative) for relative in ready)
            completed.update(ready)
            pending.difference_update(ready)
        audit_name = "AleKernelAudit_" + uuid.uuid4().hex
        audit = source_root / f"{audit_name}.lean"
        audit.write_text(audit_source(circuit, audit_name))
        command([compiler, "-j", "1", "-o", f"{audit_name}.olean", f"{audit_name}.lean"], logs / "audit.log")
        result = {"passed": True, "reason": "fresh source build, exact types, data equality and axiom audit passed"}
    except SubmissionError as error:
        result = {"passed": False, "reason": str(error)}
    result.update(seconds=time.monotonic() - started, modules=records)
    (workspace / "result.json").write_text(json.dumps(result, indent=2))
    return result
