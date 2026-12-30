import os
from pathlib import Path
import sys
import time

from ale_verify import VerificationRecord

from watchdog import OwnedProcess, atomic_json


STAGE_SECONDS = 1680


def failed_record(path, message):
    path = Path(path)
    if path.exists():
        record = VerificationRecord.from_json(path.read_text()).to_dict()
    else:
        record = VerificationRecord().to_dict()
    if record['status'] == 'failed':
        record['diagnostics'] = list(record['diagnostics']) + [message]
    else:
        record.update(status='failed', failure=message)
    atomic_json(path, record)


def supervise(command, record_path, verdict_path, status_path, *, seconds=STAGE_SECONDS):
    started = time.monotonic()
    owned = OwnedProcess(command)
    expired = False
    try:
        while owned.process.poll() is None:
            owned.collect()
            if time.monotonic() - started >= seconds:
                expired = True
                break
            time.sleep(min(.1, max(0, seconds - (time.monotonic() - started))))
    finally:
        killed = owned.stop()
    code = 124 if expired else owned.process.returncode
    status = {'status': 'timed_out' if expired else 'completed' if code == 0 else 'failed',
              'seconds': time.monotonic() - started, 'exit_code': code, 'terminated_pids': killed}
    atomic_json(status_path, status)
    if code:
        if verdict_path and Path(verdict_path).exists():
            Path(verdict_path).unlink()
        failed_record(record_path, 'Verification watchdog expired before the platform deadline' if expired
                      else f'Verification subprocess exited {code}; see captured stderr and native evidence')
    return code


def main():
    return supervise([sys.executable, str(Path(__file__).with_name('verify.py'))],
                     os.environ.get('ALE_VERIFICATION_PATH', 'verification.json'),
                     os.environ.get('ALE_VERDICT_PATH'), 'stage-status.json')


if __name__ == '__main__':
    sys.exit(main())
