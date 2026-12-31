"""The replay's published resources, and the check that the machine provides them."""

import os
from pathlib import Path

REPLAY_SECONDS = 6600
WORKER_MEMORY_MIB = 4096
COORDINATOR_MEMORY_MIB = 4096
REPLAY_WORKERS = 5


# The replay's nonlinear iteration allowance per step: the most the public runner accepts.
REPLAY_MAX_ITERATIONS = 1000


class ReplayBudgetExceeded(RuntimeError):
    def __init__(self, resource, detail):
        self.resource = resource
        super().__init__(detail)


class ModelReplayFailure(RuntimeError):
    """The submitted family itself failed native replay (a nonconverged step, K0 drift, a failed
    native state audit or monitor extraction); it scores zero with this receipt."""


def replay_resources(workers=REPLAY_WORKERS, *, proc=Path("/proc"), cgroups=Path("/sys/fs/cgroup")):
    """Check that this machine can give every worker its CPU and memory; raises ValueError.

    /proc/meminfo is the host's in a container, so the limits of the container's own cgroup and
    of every group above it that is visible count as well. Page cache is reclaimable there.
    """
    cpus = float(len(os.sched_getaffinity(0)))
    memory = next(
        int(line.split()[1]) * 1024
        for line in (proc / "meminfo").read_text().splitlines()
        if line.startswith("MemAvailable:")
    )
    relative = next(
        (
            line.split("::", 1)[1]
            for line in (proc / "self/cgroup").read_text().splitlines()
            if line.startswith("0::")
        ),
        "/",
    )
    group = cgroups / relative.lstrip("/")
    while True:
        if (group / "cpu.max").exists():
            quota, period = (group / "cpu.max").read_text().split()
            if quota != "max":
                cpus = min(cpus, int(quota) / int(period))
        if (group / "memory.max").exists():
            limit = (group / "memory.max").read_text().strip()
            if limit != "max":
                stat = dict(line.split() for line in (group / "memory.stat").read_text().splitlines())
                cache = int(stat["active_file"]) + int(stat["inactive_file"])
                used = int((group / "memory.current").read_text()) - cache
                memory = min(memory, int(limit) - used)
        if group == cgroups:
            break
        group = group.parent
    needed = (workers * WORKER_MEMORY_MIB + COORDINATOR_MEMORY_MIB + 2048) * 1024**2
    if cpus < workers or memory < needed:
        raise ValueError(
            f"The replay needs {workers} CPUs and {needed} bytes of memory; "
            f"{cpus:g} CPUs and {memory} bytes are available"
        )
    return {"available_cpus": cpus, "available_memory_bytes": memory}
