"""Meter and end a group of processes from /proc, without a cgroup of its own.

A container gives the verifier no writable cgroup, so the published memory caps are held by
sampling: a ProcessMeter finds its processes on every sample, adds up the memory the kernel
cannot reclaim (anonymous and shared pages, swapped ones included; not mapped files), and its
caller kills the group once the sum passes the cap. The kernel's own high-water mark of each
process (VmHWM) is read too, so a peak between two samples counts. Standard library only.
"""

import os
import signal
import time

SAMPLE_SECONDS = 0.05
_TICKS = os.sysconf("SC_CLK_TCK")


def process_table():
    """{pid: (session, start time, CPU seconds)} of every process that is still running."""
    table = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat") as stream:
                fields = stream.read().rsplit(")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        if fields[0] not in "ZXx":
            cpu = (int(fields[11]) + int(fields[12])) / _TICKS
            table[int(entry)] = (int(fields[3]), int(fields[19]), cpu)
    return table


def process_status(pid):
    """The fields of /proc/PID/status, or None once the process has ended."""
    try:
        with open(f"/proc/{pid}/status") as stream:
            return dict(line.rstrip("\n").split(":", 1) for line in stream if ":" in line)
    except (FileNotFoundError, ProcessLookupError):
        return None


def memory_of(status):
    """(unreclaimable bytes now, the same at the process's peak) from a /proc/PID/status."""
    size = {key: int(value.split()[0]) * 1024 for key, value in status.items()
            if key in ("RssAnon", "RssShmem", "RssFile", "VmSwap", "VmHWM")}
    if not size:  # the process is exiting and its memory is gone
        return 0, 0
    resident = size["RssAnon"] + size["RssShmem"]
    swapped = size.get("VmSwap", 0)
    return resident + swapped, max(resident, size["VmHWM"] - size["RssFile"]) + swapped


class ProcessMeter:
    """The processes of one session, or of one account (exactly one of the two is given)."""

    def __init__(self, *, session=None, uid=None):
        if (session is None) == (uid is None):
            raise ValueError("A meter follows one session or one account")
        self.session, self.uid = session, uid
        self.peak_bytes = 0
        self._cpu = {}
        self._high = {}

    @property
    def cpu_s(self):
        return sum(self._cpu.values())

    def members(self, table):
        for pid, (session, start, cpu) in table.items():
            if self.session is not None and session != self.session:
                continue
            status = process_status(pid)
            if status is None:
                continue
            if self.uid is not None and str(self.uid) not in status["Uid"].split():
                continue
            yield pid, start, cpu, status

    def sample(self, table=None):
        """Bytes the group holds now; updates peak_bytes and cpu_s."""
        total = spike = 0
        for pid, start, cpu, status in self.members(process_table() if table is None else table):
            now, high = memory_of(status)
            total += now
            if high > self._high.get((pid, start), 0):
                self._high[pid, start] = high
                spike = max(spike, high - now)
            self._cpu[pid, start] = cpu
        self.peak_bytes = max(self.peak_bytes, total + spike)
        return total

    def kill(self, timeout=60):
        """SIGKILL the group until none of its processes is left."""
        deadline = time.monotonic() + timeout
        while True:
            alive = [pid for pid, *_ in self.members(process_table())]
            if not alive:
                return
            if time.monotonic() > deadline:
                raise RuntimeError(f"Processes {alive} outlived SIGKILL")
            for pid in alive:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            time.sleep(0.02)
