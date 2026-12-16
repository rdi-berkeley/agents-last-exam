"""Isolated JSON-RPC child worker for executing untrusted LeaseRaftNode implementations.

Communicates exclusively via nonce-framed JSON lines on a dedicated file descriptor
so stdout prints or sys.exit() calls by untrusted code can NEVER spoof evaluator results.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from importlib.machinery import SourceFileLoader
from typing import Any


def main() -> int:
    if len(sys.argv) < 4:
        return 2
    node_py = sys.argv[1]
    nonce = sys.argv[2]
    reply_fd = int(sys.argv[3])

    # Redirect stdout of untrusted code to /dev/null so print() cannot corrupt anything
    with (
        open(os.devnull, "w", encoding="utf-8") as devnull,
        os.fdopen(reply_fd, "w", encoding="utf-8", buffering=1) as reply_pipe,
    ):
        sys.stdout = devnull
        return _serve_loop(node_py, nonce, reply_pipe)


def _extract_tracker_map(inst: Any, attr: str) -> dict[str, Any] | None:
    raw = getattr(inst, attr, None)
    if not isinstance(raw, dict):
        return None
    return {str(k): v for k, v in raw.items()}


def _extract_trackers(inst: Any) -> dict[str, Any]:
    return {
        "match_idx": _extract_tracker_map(inst, "match_idx"),
        "next_idx": _extract_tracker_map(inst, "next_idx"),
    }


class _CandidateLoader(SourceFileLoader):
    """Load the submitted source without consulting the candidate's __pycache__."""

    def get_code(self, fullname):
        source = self.get_data(self.path)
        return self.source_to_code(source, self.path)


def _serve_loop(node_py: str, nonce: str, reply_pipe: Any) -> int:

    def send(obj: dict[str, Any]) -> None:
        reply_pipe.write(nonce + " " + json.dumps(obj, allow_nan=False) + "\n")
        reply_pipe.flush()

    try:
        loader = _CandidateLoader("candidate_leaseraft_node", node_py)
        spec = importlib.util.spec_from_file_location(loader.name, node_py, loader=loader)
        if spec is None or spec.loader is None:
            send({"ok": False, "error": "cannot load spec"})
            return 1
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        node_cls = getattr(mod, "LeaseRaftNode", None)
        if node_cls is None:
            send({"ok": False, "error": "missing LeaseRaftNode"})
            return 1
    except BaseException as exc:  # noqa: BLE001
        send({"ok": False, "error": f"import error: {type(exc).__name__}: {exc}"})
        return 1

    instances: dict[str, Any] = {}
    send({"ok": True, "ready": True})

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            op = req["op"]
            if op == "quit":
                send({"ok": True})
                return 0
            if op == "create":
                cid = str(req["id"])
                instances[cid] = node_cls(
                    req["node_id"],
                    req["peers"],
                    max_drift=int(req["max_drift"]),
                    lease_dur=int(req["lease_dur"]),
                    fence_stride=int(req["fence_stride"]),
                )
                send(
                    {
                        "ok": True,
                        "state": instances[cid].snapshot_state(),
                        "trackers": _extract_trackers(instances[cid]),
                    }
                )
            elif op == "call":
                inst = instances[str(req["id"])]
                method = str(req["method"])
                args = req.get("args", [])
                res = getattr(inst, method)(*args)
                send(
                    {
                        "ok": True,
                        "result": res,
                        "state": inst.snapshot_state(),
                        "trackers": _extract_trackers(inst),
                    }
                )
            elif op == "set_next_idx":
                inst = instances[str(req["id"])]
                if hasattr(inst, "next_idx") and isinstance(inst.next_idx, dict):
                    inst.next_idx[str(req["peer"])] = int(req["val"])
                send(
                    {
                        "ok": True,
                        "state": inst.snapshot_state(),
                        "trackers": _extract_trackers(inst),
                    }
                )
            elif op == "reset_all":
                instances.clear()
                send({"ok": True})
            else:
                send({"ok": False, "error": f"unknown op {op}"})
        except BaseException as exc:  # noqa: BLE001
            send({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
