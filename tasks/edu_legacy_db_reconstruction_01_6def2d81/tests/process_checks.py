from pathlib import Path
import re
import subprocess


def confirm_entry_files(command, directory):
    from audit import CandidateFailure, InspectionFailure

    paths = [Path(directory)]
    executable = Path(command[0])
    if not executable.is_absolute() and '/' in command[0]:
        paths.append(Path(directory) / executable)
    if (len(command) > 1 and not command[1].startswith('-') and
            re.fullmatch(r'python(?:\d+(?:\.\d+)*)?|bash|sh|node', executable.name)):
        script = Path(command[1])
        if not script.is_absolute() or script.is_relative_to(directory):
            paths.append(Path(directory) / script)
    for path in paths:
        try:
            path.stat()
        except FileNotFoundError as error:
            raise CandidateFailure('Declared candidate entry asset is absent: ' + str(path)) from error
        except OSError as error:
            raise InspectionFailure('Cannot inspect declared entry asset: ' + str(path)) from error


def run_entry(command, directory, **kwargs):
    from audit import CandidateFailure, InspectionFailure

    confirm_entry_files(command, directory)
    try:
        result = subprocess.run(command, cwd=directory, **kwargs)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InspectionFailure('Cannot reliably execute submitted entry: ' + str(command)) from error
    if result.returncode:
        # The submitted entry started, ran and exited non-zero: an observed candidate failure, not an
        # inspection problem.
        error = subprocess.CalledProcessError(result.returncode, command, output=result.stdout, stderr=result.stderr)
        stderr = result.stderr.decode('utf-8', 'replace')[-4000:] if isinstance(result.stderr, bytes) else str(result.stderr or '')[-4000:]
        raise CandidateFailure(f'Submitted entry exited with status {result.returncode}: ' + stderr) from error
    return result
