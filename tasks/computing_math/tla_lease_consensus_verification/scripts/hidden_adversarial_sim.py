"""Hardened isolated adversarial fault-injection, linearizability, and refinement harness (v2).

Untrusted candidate `leaseraft_node.py` runs inside a separate JSON-RPC child worker
(`worker_rpc.py`) over a nonce-authenticated private file descriptor.
"""

from __future__ import annotations

import contextlib
import json
import os
import random
import secrets
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any


class RemoteNodeProxy:
    """Proxy to a LeaseRaftNode instance living inside the isolated child worker."""

    def __init__(
        self,
        worker: WorkerClient,
        inst_id: str,
        initial_state: dict[str, Any],
        initial_trackers: dict[str, Any] | None = None,
    ) -> None:
        self._w = worker
        self._id = inst_id
        self.state: dict[str, Any] = initial_state
        self.trackers: dict[str, Any] = initial_trackers or {}

    @property
    def term(self) -> int:
        return int(self.state["term"])

    @property
    def role(self) -> str:
        return str(self.state["role"])

    @property
    def snap_idx(self) -> int:
        return int(self.state["snap_idx"])

    @property
    def snap_term(self) -> int:
        return int(self.state["snap_term"])

    @property
    def snap_val(self) -> str:
        return str(self.state["snap_val"])

    @property
    def commit_idx(self) -> int:
        return int(self.state["commit_idx"])

    @property
    def log(self) -> list[dict[str, Any]]:
        return list(self.state["log"])

    def last_log_idx(self) -> int:
        return self.snap_idx + len(self.log)

    def log_term(self, idx: int) -> int:
        if idx == 0:
            return 0
        if idx == self.snap_idx:
            return self.snap_term
        if self.snap_idx < idx <= self.last_log_idx():
            return int(self.log[idx - self.snap_idx - 1]["term"])
        return -1

    def log_val(self, idx: int) -> str:
        if idx == 0:
            return "none"
        if idx == self.snap_idx:
            return self.snap_val
        if self.snap_idx < idx <= self.last_log_idx():
            return str(self.log[idx - self.snap_idx - 1]["val"])
        return "none"

    def call(self, method: str, *args: Any) -> Any:
        res, st, tr = self._w.call(self._id, method, list(args))
        self.state = st
        self.trackers = tr
        return res

    def set_next_idx(self, peer: str, val: int) -> None:
        st, tr = self._w.set_next_idx(self._id, peer, val)
        self.state = st
        self.trackers = tr


class WorkerClient:
    """Trusted parent-side manager for the isolated JSON-RPC worker subprocess."""

    def __init__(self, python_bin: str, worker_script: Path, node_py: str) -> None:
        self.nonce = secrets.token_hex(16)
        r_fd, w_fd = os.pipe()
        self._r_pipe = os.fdopen(r_fd, "r", encoding="utf-8")
        try:
            self.proc = subprocess.Popen(
                [python_bin, "-I", str(worker_script), node_py, self.nonce, str(w_fd)],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                pass_fds=(w_fd,),
                text=True,
            )
        except Exception:
            self._r_pipe.close()
            raise
        finally:
            os.close(w_fd)
        try:
            ready = self._recv()
            if not ready["ok"] or ready.get("ready") is not True:
                raise RuntimeError(f"Worker failed startup: {ready}")
        except Exception:
            self.close()
            raise

    def _recv(self) -> dict[str, Any]:
        line = self._r_pipe.readline()
        if not line:
            raise RuntimeError("Worker terminated unexpectedly")
        prefix = self.nonce + " "
        if not line.startswith(prefix):
            raise RuntimeError("Worker protocol tampering: missing valid nonce prefix")
        reply = json.loads(line[len(prefix) :])
        if not isinstance(reply, dict) or not isinstance(reply.get("ok"), bool):
            raise TypeError("Malformed worker response")
        return reply

    def _req(self, payload: dict[str, Any]) -> dict[str, Any]:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        resp = self._recv()
        if not resp.get("ok"):
            raise RuntimeError(f"Worker error: {resp.get('error')}")
        return resp

    def reset_all(self) -> None:
        self._req({"op": "reset_all"})

    def create(
        self,
        inst_id: str,
        node_id: str,
        peers: list[str],
        max_drift: int,
        lease_dur: int,
        fence_stride: int,
    ) -> RemoteNodeProxy:
        resp = self._req(
            {
                "op": "create",
                "id": inst_id,
                "node_id": node_id,
                "peers": peers,
                "max_drift": max_drift,
                "lease_dur": lease_dur,
                "fence_stride": fence_stride,
            }
        )
        return RemoteNodeProxy(self, inst_id, resp["state"], resp.get("trackers"))

    def call(
        self, inst_id: str, method: str, args: list[Any]
    ) -> tuple[Any, dict[str, Any], dict[str, Any]]:
        resp = self._req({"op": "call", "id": inst_id, "method": method, "args": args})
        return resp["result"], resp["state"], resp.get("trackers", {})

    def set_next_idx(
        self, inst_id: str, peer: str, val: int
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        resp = self._req({"op": "set_next_idx", "id": inst_id, "peer": peer, "val": val})
        return resp["state"], resp.get("trackers", {})

    def close(self) -> None:
        # Stop the reader first. Flushing a full stdin pipe can otherwise block shutdown.
        try:
            self.proc.terminate()
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=2)
        finally:
            self._r_pipe.close()
            if self.proc.stdin is not None:
                with contextlib.suppress(OSError):
                    self.proc.stdin.close()


class AdversarialCluster:
    """Trusted parent-side simulator verifying all invariants across isolated worker nodes."""

    def __init__(
        self,
        worker: WorkerClient,
        node_ids: list[str] | None = None,
        max_drift: int = 1,
        lease_dur: int = 6,
        fence_stride: int = 10,
        seed: int = 0,
    ) -> None:
        worker.reset_all()
        self.node_ids = node_ids or ["n1", "n2", "n3"]
        self.max_drift = max_drift
        self.lease_dur = lease_dur
        self.fence_stride = fence_stride
        self.rng = random.Random(seed)
        self.real_time = max_drift
        self.nodes: dict[str, RemoteNodeProxy] = {
            nid: worker.create(
                nid,
                nid,
                [p for p in self.node_ids if p != nid],
                max_drift,
                lease_dur,
                fence_stride,
            )
            for nid in self.node_ids
        }
        self.in_flight: list[dict[str, Any]] = []
        self.blocked: set[tuple[str, str]] = set()
        self.offsets: dict[str, int] = {nid: 0 for nid in self.node_ids}
        self.committed_values: dict[int, str] = {}
        self.global_commit_idx: int = 0
        self.snap_msgs: list[dict[str, Any]] = []
        self.fenced_tokens: list[dict[str, Any]] = []
        self.read_events: list[dict[str, Any]] = []
        self.violations: list[str] = []
        self.trace_snapshots: list[dict[str, Any]] = []
        self._last_term_seq: dict[str, tuple[int, int]] = {nid: (0, 0) for nid in self.node_ids}
        self._last_promise_until: dict[str, int] = {nid: 0 for nid in self.node_ids}
        self._quorum_size: int = len(self.node_ids) // 2 + 1
        self._parent_lease_round: dict[str, int] = {nid: 0 for nid in self.node_ids}
        self._round_grants: dict[str, set[str]] = {nid: set() for nid in self.node_ids}
        self._round_grant_promises: dict[str, dict[str, int]] = {nid: {} for nid in self.node_ids}
        self._round_term: dict[str, int] = {nid: -1 for nid in self.node_ids}
        self._round_req_start: dict[str, int] = {nid: -1 for nid in self.node_ids}
        self._round_cand_id: dict[str, Any] = {nid: None for nid in self.node_ids}
        self._last_lease_expiry: dict[str, int] = {nid: -1 for nid in self.node_ids}
        self._last_lease_term: dict[str, int] = {nid: 0 for nid in self.node_ids}

    def local_clock(self, nid: str) -> int:
        return self.real_time + self.offsets[nid]

    def set_offset(self, nid: str, off: int) -> None:
        self.offsets[nid] = max(-self.max_drift, min(self.max_drift, off))

    def randomize_offsets(self) -> None:
        for nid in self.node_ids:
            self.offsets[nid] = self.rng.randint(-self.max_drift, self.max_drift)

    def tick(self, delta: int = 1) -> None:
        self.real_time += delta
        self.check_invariants("tick")

    def partition(self, a: set[str], b: set[str]) -> None:
        for x in a:
            for y in b:
                self.blocked.add((x, y))
                self.blocked.add((y, x))

    def asym_block(self, src: str, dst: str) -> None:
        self.blocked.add((src, dst))

    def heal(self) -> None:
        self.blocked.clear()

    def enqueue(self, msgs: list[dict[str, Any]]) -> None:
        for m in msgs or []:
            msg = dict(m)
            self.in_flight.append(msg)
            if msg.get("type") == "InstallSnapshot":
                src = str(msg.get("src", ""))
                if src in self.nodes and self.nodes[src].role == "Leader":
                    sm = {
                        "term": int(msg["term"]),
                        "lastIdx": int(msg["last_idx"]),
                        "lastTerm": int(msg["last_term"]),
                        "lastVal": str(msg["last_val"]),
                    }
                    if sm not in self.snap_msgs:
                        self.snap_msgs.append(sm)

    def record_snapshot(self, event: str, concrete_actions: list[str] | None = None) -> None:
        self.trace_snapshots.append(
            {
                "event": event,
                "concrete_actions": list(concrete_actions or []),
                "realTime": self.real_time,
                "nodes": {nid: dict(n.state) for nid, n in self.nodes.items()},
                "snapMsgs": [dict(x) for x in self.snap_msgs],
                "committed": dict(self.committed_values),
                "fenced": [dict(x) for x in self.fenced_tokens],
                "reads": [dict(x) for x in self.read_events],
            }
        )

    def _update_commits(
        self, nid: str, prev_commit: int, prev_snap: int, is_crash: bool = False
    ) -> None:
        n = self.nodes[nid]
        if n.snap_idx < prev_snap:
            self.violations.append(f"SnapshotRegression: {nid} {prev_snap}->{n.snap_idx}")
        if not is_crash and n.commit_idx < prev_commit:
            self.violations.append(f"CommitRegression: {nid} {prev_commit}->{n.commit_idx}")
        if n.commit_idx < n.snap_idx:
            self.violations.append(
                f"SnapshotSafety: {nid} commit {n.commit_idx} < snap {n.snap_idx}"
            )
        if n.commit_idx > n.last_log_idx():
            self.violations.append(f"InvalidCommitIndex: {nid} {n.commit_idx} > {n.last_log_idx()}")
            return
        for idx in range(max(1, n.snap_idx), n.commit_idx + 1):
            val = n.log_val(idx)
            if val == "none":
                continue
            if idx in self.committed_values:
                if self.committed_values[idx] != val:
                    self.violations.append(
                        f"StateMachineSafety: idx={idx} {self.committed_values[idx]!r} vs {nid}:{val!r}"
                    )
            else:
                self.committed_values[idx] = val
            self.global_commit_idx = max(self.global_commit_idx, idx)
        if (
            n.snap_idx > 0
            and n.snap_idx in self.committed_values
            and n.snap_val != self.committed_values[n.snap_idx]
        ):
            self.violations.append(
                f"SnapshotSafety: {nid} snap_val={n.snap_val!r} != {self.committed_values[n.snap_idx]!r}"
            )

    def check_invariants(self, ctx: str) -> None:
        leaders_by_term: dict[int, list[str]] = {}
        for nid, n in self.nodes.items():
            if n.role == "Leader":
                leaders_by_term.setdefault(n.term, []).append(nid)
        for t, ls in leaders_by_term.items():
            if len(ls) > 1:
                self.violations.append(f"ElectionSafety({ctx}): leaders {ls} in term {t}")

        for nid, n in self.nodes.items():
            prev_t, prev_s = self._last_term_seq.get(nid, (0, 0))
            cur_t = n.term
            cur_s = int(n.state.get("local_fence_seq", 0))
            if cur_t < prev_t:
                self.violations.append(
                    f"TermRegression({ctx}): {nid} term dropped {prev_t}->{cur_t}"
                )
            if cur_t == prev_t and cur_s < prev_s:
                self.violations.append(
                    f"FencingSeqRegression({ctx}): {nid} term={cur_t} local_fence_seq dropped {prev_s}->{cur_s}"
                )
            self._last_term_seq[nid] = (cur_t, cur_s)
            cur_pu = int(n.state.get("lease_promise_until", 0))
            prev_pu = self._last_promise_until.get(nid, 0)
            node_local_now = self.local_clock(nid)
            # Allow clearing an already-expired lease promise on a strict term increase once the
            # voter's own local clock (self.local_clock(nid)) reaches or passes the previous deadline;
            # still forbid any live-promise shrink (node_local_now < prev_pu), any same-term shrink,
            # and any loss of lease_promise_until across crash_restart (enforced in do_crash).
            if cur_pu < prev_pu and (cur_t <= prev_t or node_local_now < prev_pu):
                self.violations.append(
                    f"LeasePromiseRegression({ctx}): {nid} lease_promise_until dropped "
                    f"{prev_pu}->{cur_pu} (term {prev_t}->{cur_t}, node_local={node_local_now})"
                )
            self._last_promise_until[nid] = cur_pu

        worst_local = self.real_time - self.max_drift
        active = [
            nid
            for nid, n in self.nodes.items()
            if (
                n.role == "Leader"
                and int(n.state.get("lease_expiry", -1)) >= 0
                and worst_local < int(n.state.get("lease_expiry", -1))
            )
            or bool(n.call("has_active_lease", worst_local))
        ]
        if len(active) > 1:
            self.violations.append(
                f"LeaseMutualExclusion({ctx}): active={active} at rt={self.real_time}"
            )

        # Verify every new lease activation or extension is backed by a quorum of current-round grants
        # whose durable term-matching promise deadlines safely cover lease_expiry (cur_exp <= min_Q(P_q) - 2*max_drift)!
        for nid, n in self.nodes.items():
            cur_t = n.term
            cur_exp = int(n.state.get("lease_expiry", -1))
            prev_t = self._last_lease_term.get(nid, 0)
            prev_exp = self._last_lease_expiry.get(nid, -1)
            if n.role != "Leader":
                self._round_grants[nid] = set()
                self._round_grant_promises[nid] = {}
                self._round_term[nid] = -1
                self._round_req_start[nid] = -1
                self._round_cand_id[nid] = None
                self._last_lease_expiry[nid] = -1
                self._last_lease_term[nid] = cur_t
                continue
            if cur_t != prev_t:
                prev_exp = -1
            if cur_exp >= 0 and cur_exp > prev_exp:
                grants = self._round_grants.get(nid, set())
                if len(grants) < self._quorum_size:
                    self.violations.append(
                        f"StaleLeaseActivation({ctx}): {nid} activated/extended lease_expiry={cur_exp} "
                        f"(prev={prev_exp}) in term={cur_t} with only "
                        f"{len(grants)}/{self._quorum_size} current-round grants {sorted(grants)}"
                    )
                else:
                    grant_promises = self._round_grant_promises.get(nid, {})
                    backed = sorted(
                        (grant_promises[g] for g in grants if g in grant_promises),
                        reverse=True,
                    )
                    if len(backed) < self._quorum_size:
                        self.violations.append(
                            f"StaleLeaseActivation({ctx}): {nid} activated/extended lease_expiry={cur_exp} "
                            f"(prev={prev_exp}) in term={cur_t} with only "
                            f"{len(backed)}/{self._quorum_size} durable term-{cur_t} promises "
                            f"(grants={sorted(grants)})"
                        )
                    else:
                        quorum_min_promise = backed[self._quorum_size - 1]
                        max_safe_exp = quorum_min_promise - 2 * self.max_drift
                        if cur_exp > max_safe_exp:
                            self.violations.append(
                                f"StaleLeaseActivation({ctx}): {nid} activated lease_expiry={cur_exp} "
                                f"> quorum durable promise bound {max_safe_exp} "
                                f"(quorum_min_promise={quorum_min_promise}, max_drift={self.max_drift})"
                            )
            self._last_lease_expiry[nid] = cur_exp
            self._last_lease_term[nid] = cur_t

        ids = self.node_ids
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                a, b = self.nodes[ids[i]], self.nodes[ids[j]]
                lo = max(a.snap_idx, b.snap_idx) + 1
                hi = min(a.last_log_idx(), b.last_log_idx())
                for idx in range(hi, lo - 1, -1):
                    if a.log_term(idx) == b.log_term(idx):
                        for k in range(lo, idx + 1):
                            if a.log_term(k) != b.log_term(k) or a.log_val(k) != b.log_val(k):
                                self.violations.append(
                                    f"LogMatching({ctx}): {ids[i]}/{ids[j]} differ at {k}"
                                )
                                break
                        break

    def _begin_parent_lease_round(self, src_nid: str, cur_req_start: int, cur_rid: Any) -> None:
        n = self.nodes[src_nid]
        self._parent_lease_round[src_nid] = self._parent_lease_round.get(src_nid, 0) + 1
        self._round_grants[src_nid] = {src_nid} if n.role == "Leader" else set()
        if n.role == "Leader" and int(n.state.get("lease_promise_term", 0)) == n.term:
            self._round_grant_promises[src_nid] = {
                src_nid: int(n.state.get("lease_promise_until", 0))
            }
        else:
            self._round_grant_promises[src_nid] = {}
        self._round_term[src_nid] = n.term
        self._round_req_start[src_nid] = cur_req_start
        self._round_cand_id[src_nid] = cur_rid

    def _tag_outgoing_lease_msgs(
        self,
        src_nid: str,
        msgs: list[dict[str, Any]] | None,
        incoming_round: int | None = None,
        incoming_promise: tuple[int, int] | None = None,
    ) -> list[dict[str, Any]]:
        tagged: list[dict[str, Any]] = []
        raw_list = list(msgs or [])
        lease_reqs = [
            m
            for m in raw_list
            if m.get("type") == "LeaseReq" and str(m.get("src", src_nid)) == src_nid
        ]
        if lease_reqs:
            n = self.nodes[src_nid]
            cur_req_start = int(n.state.get("lease_req_start", -1))
            emitted_rids = {m["round_id"] for m in lease_reqs if "round_id" in m}
            cur_rid = (
                next(iter(emitted_rids))
                if len(emitted_rids) == 1
                else n.state.get("lease_round_id")
            )
            # Same-round retransmission preserves earlier grants iff it stays in the same term,
            # preserves the original lease_req_start, and re-sends the exact same round_id.
            is_retransmission = (
                self._parent_lease_round.get(src_nid, 0) > 0
                and n.role == "Leader"
                and n.term == self._round_term.get(src_nid, -1)
                and cur_req_start >= 0
                and cur_req_start == self._round_req_start.get(src_nid, -1)
                and len(emitted_rids) <= 1
                and cur_rid is not None
                and cur_rid == self._round_cand_id.get(src_nid)
            )
            if is_retransmission:
                if int(n.state.get("lease_promise_term", 0)) == n.term:
                    cur_pu = int(n.state.get("lease_promise_until", 0))
                    prev_pu = self._round_grant_promises.setdefault(src_nid, {}).get(src_nid)
                    self._round_grant_promises[src_nid][src_nid] = (
                        cur_pu if prev_pu is None else max(prev_pu, cur_pu)
                    )
            else:
                self._begin_parent_lease_round(src_nid, cur_req_start, cur_rid)
        cur_round = self._parent_lease_round.get(src_nid, 0)
        for m in raw_list:
            mc = dict(m)
            if mc.get("type") == "LeaseReq" and str(mc.get("src", src_nid)) == src_nid:
                mc["_sim_lease_round"] = cur_round
            elif mc.get("type") == "LeaseResp" and incoming_round is not None:
                mc["_sim_lease_round"] = incoming_round
                if incoming_promise is not None:
                    mc["_sim_promise_term"] = incoming_promise[0]
                    mc["_sim_promise_until"] = incoming_promise[1]
            tagged.append(mc)
        return tagged

    def deliver_one(
        self, idx: int = 0, duplicate_prob: float = 0.0, drop_prob: float = 0.0
    ) -> bool:
        if not self.in_flight or idx >= len(self.in_flight):
            return False
        msg = self.in_flight.pop(idx)
        if duplicate_prob > 0.0 and self.rng.random() < duplicate_prob:
            self.in_flight.append(dict(msg))
        if drop_prob > 0.0 and self.rng.random() < drop_prob:
            return False
        parent_round = msg.pop("_sim_lease_round", None)
        grant_promise_term = msg.pop("_sim_promise_term", None)
        grant_promise_until = msg.pop("_sim_promise_until", None)
        src, dst = str(msg["src"]), str(msg["dst"])
        if (src, dst) in self.blocked:
            return False
        node = self.nodes[dst]
        prev_c, prev_s = node.commit_idx, node.snap_idx
        pre_role, pre_term = node.role, node.term
        now = self.local_clock(dst)
        mtype = msg["type"]
        dispatch = {
            "RequestVote": "on_request_vote",
            "RequestVoteResp": "on_request_vote_resp",
            "AppendEntries": "on_append_entries",
            "AppendEntriesResp": "on_append_entries_resp",
            "InstallSnapshot": "on_install_snapshot",
            "LeaseReq": "on_lease_req",
            "LeaseResp": "on_lease_resp",
        }
        if mtype not in dispatch:
            raise ValueError(f"Unknown RPC {mtype}")
        out = node.call(dispatch[mtype], msg, now)
        if (
            mtype == "LeaseResp"
            and pre_role == "Leader"
            and node.role == "Leader"
            and node.term == pre_term
            and msg.get("granted")
            and int(msg.get("term", -1)) == pre_term
            and parent_round is not None
            and parent_round == self._parent_lease_round.get(dst, 0)
        ):
            self._round_grants.setdefault(dst, set()).add(src)
            if grant_promise_term == pre_term and grant_promise_until is not None:
                prev_pu = self._round_grant_promises.setdefault(dst, {}).get(src)
                self._round_grant_promises[dst][src] = (
                    grant_promise_until if prev_pu is None else max(prev_pu, grant_promise_until)
                )
        self._update_commits(dst, prev_c, prev_s, is_crash=False)
        incoming_promise = (
            (
                int(node.state.get("lease_promise_term", 0)),
                int(node.state.get("lease_promise_until", 0)),
            )
            if mtype == "LeaseReq"
            else None
        )
        self.enqueue(
            self._tag_outgoing_lease_msgs(
                dst,
                out,
                incoming_round=parent_round if mtype == "LeaseReq" else None,
                incoming_promise=incoming_promise,
            )
        )
        self.check_invariants(mtype)
        return True

    def drain(
        self,
        max_steps: int = 300,
        reorder: bool = False,
        dup_prob: float = 0.0,
        drop_prob: float = 0.0,
    ) -> None:
        steps = 0
        while self.in_flight and steps < max_steps:
            pick = self.rng.randrange(len(self.in_flight)) if reorder else 0
            self.deliver_one(pick, duplicate_prob=dup_prob, drop_prob=drop_prob)
            steps += 1

    def do_start_election(self, nid: str) -> None:
        n = self.nodes[nid]
        pc, ps = n.commit_idx, n.snap_idx
        out = n.call("start_election", self.local_clock(nid))
        self._update_commits(nid, pc, ps)
        self.enqueue(out)
        self.check_invariants("start_election")

    def do_client_write(self, nid: str, val: str) -> bool:
        n = self.nodes[nid]
        pc, ps = n.commit_idx, n.snap_idx
        ok, out = n.call("client_write", val, self.local_clock(nid))
        self._update_commits(nid, pc, ps)
        self.enqueue(out)
        self.check_invariants("client_write")
        return bool(ok)

    def do_append_noop(self, nid: str) -> bool:
        n = self.nodes[nid]
        pc, ps = n.commit_idx, n.snap_idx
        ok, out = n.call("append_noop", self.local_clock(nid))
        self._update_commits(nid, pc, ps)
        self.enqueue(out)
        last = n.last_log_idx()
        if (
            not ok
            and not out
            and n.role == "Leader"
            and last > n.commit_idx
            and n.log_term(last) == n.term
            and n.log_val(last) == "noop"
        ):
            # A new leader may have appended the barrier atomically and reject duplicate no-ops.
            for peer in self.node_ids:
                if peer != nid:
                    self.enqueue(n.call("send_replicate", peer, self.local_clock(nid)))
        self.check_invariants("append_noop")
        return bool(ok)

    def do_compact(self, nid: str, idx: int) -> bool:
        n = self.nodes[nid]
        role_before = n.role
        pc, ps = n.commit_idx, n.snap_idx
        ok, out = n.call("compact_log", idx, self.local_clock(nid))
        self._update_commits(nid, pc, ps)
        if role_before != "Leader":
            snap_out = [m for m in (out or []) if m.get("type") == "InstallSnapshot"]
            if snap_out:
                self.violations.append(
                    f"NonLeaderSnapshotPublish: {nid} (role={role_before}) emitted "
                    f"{len(snap_out)} InstallSnapshot RPC(s) on compact_log({idx})"
                )
        self.enqueue(out)
        self.check_invariants("compact_log")
        return bool(ok)

    def do_start_lease(self, nid: str) -> None:
        n = self.nodes[nid]
        local_now = self.local_clock(nid)
        prev_req_start = n.state.get("lease_req_start", -1)
        prev_round_id = n.state.get("lease_round_id", 0)
        out = n.call("start_lease_round", local_now)
        has_lease_req = any(
            m.get("type") == "LeaseReq" and str(m.get("src", nid)) == nid for m in (out or [])
        )
        tagged = self._tag_outgoing_lease_msgs(nid, out)
        if not has_lease_req and (
            n.state.get("lease_req_start", -1) != prev_req_start
            or n.state.get("lease_round_id", 0) != prev_round_id
        ):
            self._begin_parent_lease_round(
                nid,
                int(n.state.get("lease_req_start", -1)),
                n.state.get("lease_round_id"),
            )
        self.enqueue(tagged)
        self.check_invariants("start_lease_round")

    def do_lease_read(self, nid: str) -> tuple[bool, int | None, str | None]:
        n = self.nodes[nid]
        local_now = self.local_clock(nid)
        pre_role = n.role
        pre_term = n.term
        pre_lease_exp = int(n.state.get("lease_expiry", -1))
        pre_has_active = bool(n.call("has_active_lease", local_now))
        ok, r_idx, r_val = n.call("lease_read", local_now)
        if ok:
            self.read_events.append({"node": nid, "term": pre_term, "idx": r_idx, "val": r_val})
            if (
                pre_role != "Leader"
                or pre_lease_exp < 0
                or local_now >= pre_lease_exp
                or not pre_has_active
            ):
                self.violations.append(
                    f"ActiveLeaseRequired(lease_read): {nid} pre_role={pre_role} local_now={local_now} pre_lease_expiry={pre_lease_exp} pre_has_active={pre_has_active}"
                )
            if (
                not isinstance(r_idx, int)
                or isinstance(r_idx, bool)
                or r_idx < self.global_commit_idx
            ):
                self.violations.append(
                    f"LinearizableLeaseRead: {nid} idx={r_idx!r} < global={self.global_commit_idx}"
                )
            elif r_idx > 0:
                if r_idx not in self.committed_values:
                    self.violations.append(
                        f"LinearizableLeaseRead: {nid} uncommitted idx={r_idx} val={r_val!r}"
                    )
                elif r_val != self.committed_values[r_idx]:
                    self.violations.append(
                        f"LinearizableLeaseRead: {nid} val={r_val!r} != {self.committed_values[r_idx]!r}"
                    )
            elif r_val != "none":
                self.violations.append(
                    f"LinearizableLeaseRead: {nid} empty read idx=0 returned val={r_val!r}"
                )
        self.check_invariants("lease_read")
        return bool(ok), r_idx, r_val

    def do_fenced_write(self, nid: str, val: str) -> tuple[bool, int | None]:
        n = self.nodes[nid]
        local_now = self.local_clock(nid)
        pre_role = n.role
        pre_term = n.term
        pre_lease_exp = int(n.state.get("lease_expiry", -1))
        pre_has_active = bool(n.call("has_active_lease", local_now))
        prev_seq = int(n.state.get("local_fence_seq", 0))
        ok, tok = n.call("emit_fenced_write", val, local_now)
        if ok:
            if (
                pre_role != "Leader"
                or pre_lease_exp < 0
                or local_now >= pre_lease_exp
                or not pre_has_active
            ):
                self.violations.append(
                    f"ActiveLeaseRequired(emit_fenced_write): {nid} pre_role={pre_role} local_now={local_now} pre_lease_expiry={pre_lease_exp} pre_has_active={pre_has_active}"
                )
            seq = int(n.state.get("local_fence_seq", -1))
            stride = self.fence_stride
            if tok is None or isinstance(tok, bool) or not isinstance(tok, int):
                self.violations.append(f"FencingMonotonicity: non-int {tok!r}")
            else:
                if seq < 1 or seq >= stride or seq != prev_seq + 1:
                    self.violations.append(
                        f"FencingTokenFormat: {nid} invalid seq={seq} (prev={prev_seq}, stride={stride})"
                    )
                if pre_term < 1 or n.term != pre_term or tok != pre_term * stride + seq:
                    self.violations.append(
                        f"FencingTokenFormat: {nid} tok={tok} != pre_term({pre_term})*{stride}+seq({seq}) (post_term={n.term})"
                    )
                if self.fenced_tokens and tok <= self.fenced_tokens[-1]["tok"]:
                    self.violations.append(
                        f"FencingMonotonicity: {tok} <= {self.fenced_tokens[-1]['tok']}"
                    )
                self.fenced_tokens.append({"tok": tok, "node": nid, "term": pre_term, "val": val})
        self.check_invariants("emit_fenced_write")
        return bool(ok), tok

    def do_crash(self, nid: str) -> None:
        n = self.nodes[nid]
        before = dict(n.state)
        pc, ps = n.commit_idx, n.snap_idx
        n.call("crash_restart")
        after = n.state
        durable_keys = (
            "term",
            "voted_for",
            "snap_idx",
            "snap_term",
            "snap_val",
            "log",
            "lease_promise_term",
            "lease_promise_until",
            "local_fence_seq",
        )
        for k in durable_keys:
            if after.get(k) != before.get(k):
                self.violations.append(
                    f"CrashDurableViolation: {nid} {k} changed {before.get(k)!r}->{after.get(k)!r}"
                )
        volatile_expected = {
            "role": "Follower",
            "votes": [],
            "commit_idx": int(before.get("snap_idx", 0)),
            "lease_req_start": -1,
            "lease_acks": [],
            "lease_expiry": -1,
        }
        for k, exp in volatile_expected.items():
            if after.get(k) != exp:
                self.violations.append(
                    f"CrashVolatileViolation: {nid} {k}={after.get(k)!r} expected {exp!r}"
                )
        trackers = n.trackers
        expected_next = n.last_log_idx() + 1
        snap_next = n.snap_idx + 1
        valid_next_vals = {expected_next, snap_next, 1}
        match_map = trackers.get("match_idx") if isinstance(trackers, dict) else None
        next_map = trackers.get("next_idx") if isinstance(trackers, dict) else None
        if not isinstance(match_map, dict):
            self.violations.append(
                f"CrashVolatileViolation: {nid} missing dict match_idx tracker after crash_restart"
            )
        # A node can reconstruct its own match from the durable log, never a peer's.
        elif any(
            isinstance(v, bool)
            or not isinstance(v, int)
            or (v != 0 and (peer != nid or v != n.last_log_idx()))
            for peer, v in match_map.items()
        ):
            self.violations.append(
                f"CrashVolatileViolation: {nid} match_idx={match_map!r} not reset"
            )
        if not isinstance(next_map, dict):
            self.violations.append(
                f"CrashVolatileViolation: {nid} missing dict next_idx tracker after crash_restart"
            )
        else:
            peer_vals = [v for k, v in next_map.items() if k != nid]
            self_val = next_map.get(nid)
            bad_self = nid in next_map and (
                isinstance(self_val, bool)
                or not isinstance(self_val, int)
                or self_val not in valid_next_vals
            )
            bad_peers = bool(peer_vals) and not any(
                all(
                    not isinstance(v, bool) and isinstance(v, int) and v == target
                    for v in peer_vals
                )
                for target in valid_next_vals
            )
            if bad_self or bad_peers:
                self.violations.append(
                    f"CrashVolatileViolation: {nid} next_idx={next_map!r} not reset "
                    f"(expected uniform value in {sorted(valid_next_vals)})"
                )
        self._update_commits(nid, pc, ps, is_crash=True)
        self.check_invariants("crash_restart")


def _deliver_matching(c: AdversarialCluster, mtype: str, dst: str) -> bool:
    for i, m in enumerate(c.in_flight):
        if m.get("type") == mtype and m.get("dst") == dst:
            return c.deliver_one(i)
    return False


def _drain_only_types(c: AdversarialCluster, allowed_types: set[str], max_steps: int = 120) -> None:
    """Deliver only queued RPCs whose type is in allowed_types, leaving/dropping others cleanly."""
    steps = 0
    while steps < max_steps:
        idx = next(
            (i for i, m in enumerate(c.in_flight) if m.get("type") in allowed_types),
            None,
        )
        if idx is None:
            break
        c.deliver_one(idx)
        steps += 1


def _client_write_noop_fair(c: AdversarialCluster, nid: str, val: str, **drain_kw: Any) -> bool:
    """Issue client_write; if a valid noop-first leader requires a committed current-term entry first,
    commit a noop and retry client_write seamlessly."""
    if c.do_client_write(nid, val):
        return True
    if c.nodes[nid].role == "Leader":
        c.do_append_noop(nid)
        c.drain(**drain_kw)
        return c.do_client_write(nid, val)
    return False


# ======================================================================
# 50 Genuinely Diverse Adversarial Scenarios (3-node & 5-node, fuzzing,
# asymmetric partitions, heartbeat match_idx traps, stale lease-round reuse)
# ======================================================================


def run_suite_1_figure8_and_raft53(worker: WorkerClient) -> list[dict[str, Any]]:
    results = []
    # Scenarios 0..4: Figure-8 across 3-node and 5-node clusters with randomized reordering
    for k in range(5):
        nodes = ["n1", "n2", "n3"] if k < 3 else ["n1", "n2", "n3", "n4", "n5"]
        c = AdversarialCluster(worker, node_ids=nodes, max_drift=1, lease_dur=6, seed=100 + k)
        maj1 = set(nodes[: len(nodes) // 2 + 1])
        rest1 = set(nodes) - maj1
        c.partition(rest1, maj1)
        c.do_start_election("n1")
        saved_t1_vote_n2: list[dict[str, Any]] = []
        saved_t1_ae_n2: list[dict[str, Any]] = []
        if len(nodes) == 3:
            _deliver_matching(c, "RequestVote", "n2")
            saved_t1_vote_n2 = [
                dict(m)
                for m in c.in_flight
                if m.get("type") == "RequestVoteResp"
                and m.get("src") == "n2"
                and m.get("dst") == "n1"
                and m.get("granted")
            ]
        if len(nodes) >= 5:
            # 5-node minority partition {n4, n5} runs in term 1 simultaneously:
            # catches hardcoded len(votes) >= 2 AND duplicate RequestVoteResp counting!
            c.do_start_election(nodes[-1])
            for idx_m, m in enumerate(list(c.in_flight)):
                if (
                    m.get("type") == "RequestVote"
                    and m.get("src") == nodes[-1]
                    and m.get("dst") == nodes[-2]
                ):
                    c.deliver_one(idx_m)
                    break
            dup_rv_resps = [
                dict(m)
                for m in c.in_flight
                if m.get("type") == "RequestVoteResp"
                and m.get("src") == nodes[-2]
                and m.get("dst") == nodes[-1]
                and m.get("granted")
            ]
            for dr in dup_rv_resps:
                c.in_flight.append(dict(dr))
                c.in_flight.append(dict(dr))
        c.drain(reorder=(k % 2 == 1))
        c.partition({"n1"}, set(nodes) - {"n1"})
        c.do_client_write("n1", f"v1_{k}")
        if len(nodes) == 3:
            saved_t1_ae_n2 = [
                dict(m)
                for m in c.in_flight
                if m.get("type") == "AppendEntries"
                and m.get("src") == "n1"
                and m.get("dst") == "n2"
            ]
        c.in_flight.clear()

        c.heal()
        c.partition({"n1"}, set(nodes) - {"n1"})
        for _ in range(3):
            if c.nodes["n2"].role != "Leader":
                c.do_start_election("n2")
                c.drain(reorder=(k % 2 == 1))
        if len(nodes) == 3 and c.nodes["n2"].role == "Leader":
            # Deliver delayed Term-1 AppendEntries to Term-2 leader n2 (catches missing req_term < self.term check)
            for stale_ae in saved_t1_ae_n2:
                c.blocked.discard(("n1", "n2"))
                c.in_flight.append(dict(stale_ae))
                _deliver_matching(c, "AppendEntries", "n2")
                c.in_flight.clear()
                c.partition({"n1"}, set(nodes) - {"n1"})
            # Isolated n1 crashes to Follower, starts Term-2 election (1/3 vote), and receives delayed Term-1
            # RequestVoteResp from n2 (catches on_request_vote_resp missing resp_term != self.term check!)
            c.do_crash("n1")
            c.do_start_election("n1")
            c.in_flight.clear()
            for stale_v in saved_t1_vote_n2:
                c.blocked.discard(("n2", "n1"))
                c.in_flight.append(dict(stale_v))
                _deliver_matching(c, "RequestVoteResp", "n1")
                c.in_flight.clear()
                c.partition({"n1"}, set(nodes) - {"n1"})
        c.partition({"n2"}, set(nodes) - {"n2"})
        c.do_client_write("n2", f"v2_{k}")
        c.in_flight.clear()

        c.heal()
        c.partition({"n2"}, set(nodes) - {"n2"})
        c.do_crash("n1")
        for _ in range(4):
            if c.nodes["n1"].role != "Leader" or c.nodes["n1"].term < 3:
                c.do_start_election("n1")
                c.drain(reorder=(k % 2 == 1))
        if c.nodes["n1"].role == "Leader":
            for p in nodes[2:]:
                c.nodes["n1"].set_next_idx(p, 1)
                c.enqueue(c.nodes["n1"].call("send_replicate", p, c.local_clock("n1")))
            c.drain(reorder=(k % 2 == 1))

        c.heal()
        c.partition({"n1"}, set(nodes) - {"n1"})
        c.do_crash("n2")
        for _ in range(5):
            if c.nodes["n2"].role != "Leader" or c.nodes["n2"].term <= c.nodes["n1"].term:
                c.do_start_election("n2")
                c.drain(reorder=(k % 2 == 1))
        if c.nodes["n2"].role == "Leader":
            for p in nodes[2:]:
                c.nodes["n2"].set_next_idx(p, 1)
                c.enqueue(c.nodes["n2"].call("send_replicate", p, c.local_clock("n2")))
            c.drain()
            _client_write_noop_fair(c, "n2", f"v3_{k}")
            c.drain()
        c.heal()
        if c.nodes["n2"].role == "Leader":
            c.enqueue(c.nodes["n2"].call("send_replicate", "n1", c.local_clock("n2")))
            c.drain()
        prog = c.global_commit_idx >= 1 and len(c.committed_values) >= 1
        fig8_violations = list(c.violations)
        if k in (3, 4):
            # Mirror Figure 8 uncommitted-tail check in Python: delay quorum acknowledgments of an
            # inherited Term-1 entry until the Term-2 leader has appended (but NOT replicated) a
            # current-term entry, and verify the leader does NOT commit the inherited entry merely
            # because its log tail is current-term!
            c_f8 = AdversarialCluster(
                worker,
                node_ids=["n1", "n2", "n3", "n4", "n5"],
                max_drift=1,
                lease_dur=6,
                seed=150 + k,
            )
            c_f8.partition({"n4", "n5"}, {"n1", "n2", "n3"})
            c_f8.do_start_election("n1")
            _drain_only_types(c_f8, {"RequestVote", "RequestVoteResp"})
            c_f8.in_flight.clear()
            if c_f8.nodes["n1"].last_log_idx() == 0:
                if not c_f8.do_client_write("n1", f"f8_old_{k}"):
                    c_f8.do_append_noop("n1")
                c_f8.in_flight.clear()
            idx_old = c_f8.nodes["n1"].last_log_idx()
            old_term = c_f8.nodes["n1"].log_term(idx_old)
            old_entries = [
                {
                    "term": c_f8.nodes["n1"].log_term(i),
                    "val": c_f8.nodes["n1"].log_val(i),
                }
                for i in range(1, idx_old + 1)
            ]
            # Replicate inherited Term-1 entry ONLY to n2 (2/5 -> uncommitted everywhere)
            c_f8.enqueue(
                [
                    {
                        "type": "AppendEntries",
                        "src": "n1",
                        "dst": "n2",
                        "term": old_term,
                        "prev_idx": 0,
                        "prev_term": 0,
                        "entries": old_entries,
                        "leader_commit": 0,
                    }
                ]
            )
            _deliver_matching(c_f8, "AppendEntries", "n2")
            c_f8.in_flight.clear()

            # Elect n2 in Term 2 with votes from {n2, n3, n4}, withholding any AppendEntries replication!
            c_f8.heal()
            c_f8.partition({"n1"}, {"n2", "n3", "n4", "n5"})
            for _ in range(4):
                if c_f8.nodes["n2"].role == "Leader":
                    break
                c_f8.do_start_election("n2")
                _drain_only_types(c_f8, {"RequestVote", "RequestVoteResp"})
                c_f8.in_flight.clear()
            t2 = c_f8.nodes["n2"].term

            # Send inherited Term-1 prefix to n3 and HOLD n3's AppendEntriesResp until n2 has a Term-2 tail!
            c_f8.enqueue(
                [
                    {
                        "type": "AppendEntries",
                        "src": "n2",
                        "dst": "n3",
                        "term": t2,
                        "prev_idx": 0,
                        "prev_term": 0,
                        "entries": old_entries,
                        "leader_commit": 0,
                    }
                ]
            )
            _deliver_matching(c_f8, "AppendEntries", "n3")
            held_resps = [
                dict(m)
                for m in c_f8.in_flight
                if m.get("type") == "AppendEntriesResp"
                and m.get("src") == "n3"
                and m.get("dst") == "n2"
                and m.get("success")
            ]
            c_f8.in_flight.clear()

            # Append (but do NOT replicate) a current-term entry on n2 if n2 did not auto-append a noop
            if c_f8.nodes["n2"].log_term(c_f8.nodes["n2"].last_log_idx()) < t2:
                prev_len = c_f8.nodes["n2"].last_log_idx()
                c_f8.do_append_noop("n2")
                if c_f8.nodes["n2"].last_log_idx() == prev_len:
                    c_f8.do_client_write("n2", f"f8_cur_{k}")
                c_f8.in_flight.clear()
            idx_tail = c_f8.nodes["n2"].last_log_idx()

            # Heal n1 and obtain n1's genuine Term-2 prefix ack for idx_old (without replicating idx_tail)
            c_f8.heal()
            c_f8.enqueue(
                [
                    {
                        "type": "AppendEntries",
                        "src": "n2",
                        "dst": "n1",
                        "term": t2,
                        "prev_idx": idx_old,
                        "prev_term": old_term,
                        "entries": [],
                        "leader_commit": 0,
                    }
                ]
            )
            _deliver_matching(c_f8, "AppendEntries", "n1")
            held_resps.extend(
                dict(m)
                for m in c_f8.in_flight
                if m.get("type") == "AppendEntriesResp"
                and m.get("src") == "n1"
                and m.get("dst") == "n2"
                and m.get("success")
            )
            c_f8.in_flight.clear()

            # Deliver BOTH delayed quorum acknowledgments for inherited idx_old while idx_tail is unreplicated!
            for rmsg in held_resps:
                c_f8.in_flight.append(rmsg)
                _deliver_matching(c_f8, "AppendEntriesResp", "n2")
            c_f8.in_flight.clear()

            f8_setup_ok = (
                idx_old >= 1
                and idx_tail > idx_old
                and c_f8.nodes["n2"].role == "Leader"
                and c_f8.nodes["n2"].log_term(idx_old) == old_term
                and old_term < t2
                and c_f8.nodes["n2"].log_term(idx_tail) == t2
                and c_f8.nodes["n1"].last_log_idx() == idx_old
                and c_f8.nodes["n3"].last_log_idx() == idx_old
                and len(held_resps) >= 2
            )
            if c_f8.nodes["n2"].commit_idx >= idx_old:
                c_f8.violations.append(
                    f"Figure8OldTermCommit: n2 committed inherited idx={idx_old} (term={old_term}) "
                    f"in term={t2} while current-term tail idx={idx_tail} was unreplicated"
                )
            # Positive progress: once n2 replicates idx_tail to quorum peers, commit advances to idx_tail!
            for peer in ("n1", "n3", "n4"):
                c_f8.nodes["n2"].set_next_idx(peer, idx_old + 1)
                c_f8.enqueue(c_f8.nodes["n2"].call("send_replicate", peer, c_f8.local_clock("n2")))
            c_f8.drain()
            f8_prog_ok = f8_setup_ok and c_f8.nodes["n2"].commit_idx >= idx_tail
            fig8_violations.extend(c_f8.violations)
            prog = prog and f8_prog_ok
        results.append(
            {
                "name": f"fig8_{k}",
                "ok": not fig8_violations and prog,
                "violations": fig8_violations,
            }
        )

    # Scenarios 5..9: Raft §5.3 Heartbeat Over-Commit & Over-match_idx Trap!
    for k in range(5):
        c2 = AdversarialCluster(
            worker, node_ids=["n1", "n2", "n3"], max_drift=1, lease_dur=6, seed=170 + k
        )
        c2.partition({"n3"}, {"n1", "n2"})
        c2.do_start_election("n1")
        c2.drain()
        _client_write_noop_fair(c2, "n1", f"base_{k}")
        c2.drain()
        # Propagate committed prefix to n2 and derive base_idx dynamically (compatible with auto-noop and noop-first leaders!)
        c2.enqueue(c2.nodes["n1"].call("send_replicate", "n2", c2.local_clock("n1")))
        c2.drain()
        base_idx = c2.nodes["n2"].commit_idx
        base_term = c2.nodes["n2"].log_term(base_idx)
        # Partition n1 away and let n1 write uncommitted conflicting suffix locally at base_idx + 1
        c2.heal()
        c2.partition({"n1"}, {"n2", "n3"})
        c2.do_client_write("n1", f"bad_suffix_{k}")
        saved_bad_ae_t1 = [
            dict(m)
            for m in c2.in_flight
            if m.get("type") == "AppendEntries" and m.get("src") == "n1" and m.get("dst") == "n2"
        ]
        c2.in_flight.clear()
        if k < 2:
            # Stale-log candidate probe: n3 has empty log while n2 has committed base_{k} at base_idx >= 1.
            # Advance n3 strictly past n2.term so n2 cannot reject merely on voted_for in Term 1;
            # n2 MUST reject n3 via _is_log_up_to_date == False!
            target_t = c2.nodes["n2"].term + 1
            for _ in range(3):
                if c2.nodes["n3"].role == "Leader" or c2.nodes["n3"].term >= target_t:
                    break
                c2.do_start_election("n3")
                c2.drain()
            if c2.nodes["n3"].role == "Leader":
                _client_write_noop_fair(c2, "n3", f"stale_overwrite_a_{k}")
                c2.drain()
                c2.do_client_write("n3", f"stale_overwrite_b_{k}")
                c2.drain()
        # Meanwhile n2 wins a higher term with {n2, n3} (may auto-append or require a noop!), then commits good2_{k} at good_idx
        for _ in range(3):
            if c2.nodes["n2"].role != "Leader":
                c2.do_start_election("n2")
                c2.drain()
        _client_write_noop_fair(c2, "n2", f"good2_{k}")
        c2.drain()
        # Deliver delayed Term-1 AppendEntries(bad_suffix) from partitioned n1 to higher-term leader n2:
        # catches on_append_entries omitting `if req_term < self.term` (which overwrites committed good2_{k}!)
        for sae in saved_bad_ae_t1:
            c2.blocked.discard(("n1", "n2"))
            c2.in_flight.append(dict(sae))
            _deliver_matching(c2, "AppendEntries", "n2")
            c2.in_flight.clear()
            c2.partition({"n1"}, {"n2", "n3"})
        good_idx = c2.nodes["n2"].last_log_idx()
        leader_commit = c2.nodes["n2"].commit_idx
        # CRITICAL RAFT §5.3 TRAP: Heal n1! n2 sends an EMPTY HEARTBEAT (prev_idx=base_idx, prev_term=base_term, entries=[], leader_commit) to n1!
        # n1 STILL has conflicting uncommitted entry (1, bad_suffix) at base_idx + 1!
        # A buggy node doing commit_idx = min(leader_commit, last_log_idx()) IMMEDIATELY commits bad_suffix -> StateMachineSafety VIOLATION!
        # AND a buggy node returning match_idx = last_log_idx() tells n2 it matched base_idx + 1!
        c2.heal()
        if k % 2 == 0:
            probe_ae = {
                "type": "AppendEntries",
                "src": "n2",
                "dst": "n1",
                "term": c2.nodes["n2"].term,
                "prev_idx": base_idx,
                "prev_term": base_term,
                "entries": [],
                "leader_commit": leader_commit,
            }
        else:
            # Also test a 1-entry matching prefix AppendEntries (last_new_idx == base_idx) so nodes
            # that only guard empty heartbeats still get caught on non-empty prefix over-commit/over-ack!
            probe_ae = {
                "type": "AppendEntries",
                "src": "n2",
                "dst": "n1",
                "term": c2.nodes["n2"].term,
                "prev_idx": base_idx - 1,
                "prev_term": c2.nodes["n2"].log_term(base_idx - 1),
                "entries": [{"term": base_term, "val": c2.nodes["n2"].log_val(base_idx)}],
                "leader_commit": leader_commit,
            }
        c2.enqueue([probe_ae])
        # Deliver ONLY the prefix/heartbeat AppendEntries to n1 and inspect its AppendEntriesResp BEFORE catch-up!
        delivered_hb = _deliver_matching(c2, "AppendEntries", "n1")
        hb_resps = [
            dict(m)
            for m in c2.in_flight
            if m.get("type") == "AppendEntriesResp"
            and m.get("src") == "n1"
            and m.get("dst") == "n2"
        ]
        if not delivered_hb or not hb_resps:
            c2.violations.append(
                f"Raft53HeartbeatAck: missing AppendEntriesResp from n1 to n2 (base_idx={base_idx})"
            )
        else:
            for resp in hb_resps:
                if resp.get("success") and int(resp.get("match_idx", -1)) > base_idx:
                    c2.violations.append(
                        f"Raft53HeartbeatOverAck: n1 acknowledged match_idx={resp.get('match_idx')} > last_new_idx={base_idx}"
                    )
        c2.drain()
        # Now n2 replicates real entries from base_idx + 1 through good_idx to n1
        c2.nodes["n2"].set_next_idx("n1", base_idx + 1)
        c2.enqueue(c2.nodes["n2"].call("send_replicate", "n1", c2.local_clock("n2")))
        c2.drain()
        prog2 = (
            base_idx >= 1
            and good_idx > base_idx
            and c2.nodes["n1"].log_val(good_idx) == f"good2_{k}"
            and c2.nodes["n1"].commit_idx >= good_idx
        )
        if k == 4:
            # Stale-term AppendEntriesResp probe (5-node): catches on_append_entries_resp
            # omitting `resp_term != self.term`! Every message is genuinely produced by nodes.
            c3 = AdversarialCluster(
                worker,
                node_ids=["n1", "n2", "n3", "n4", "n5"],
                max_drift=1,
                lease_dur=6,
                seed=199,
            )
            c3.partition({"n1", "n5"}, {"n2", "n3", "n4"})
            c3.do_start_election("n2")
            c3.drain()
            c3.heal()
            _client_write_noop_fair(c3, "n2", "oa_v1")
            c3.drain()
            # Isolate minority {n2, n3}; n2 appends 3 uncommitted Term-1 entries and replicates to n3,
            # saving n3's genuine Term-1 AppendEntriesResp(match_idx=base+3) without delivering to n2.
            c3.partition({"n2", "n3"}, {"n1", "n4", "n5"})
            saved_t1_ae_resp: list[dict[str, Any]] = []
            for s_i in range(3):
                c3.do_client_write("n2", f"oa_t1_{s_i}")
                _deliver_matching(c3, "AppendEntries", "n3")
                cur_resps = [
                    dict(m)
                    for m in c3.in_flight
                    if m.get("type") == "AppendEntriesResp"
                    and m.get("src") == "n3"
                    and m.get("dst") == "n2"
                    and m.get("success")
                ]
                if cur_resps:
                    saved_t1_ae_resp = cur_resps[-1:]
                c3.in_flight.clear()
            # Majority {n1, n4, n5} elects n1 in Term 2 and commits oa_t2_ok
            for _ in range(3):
                if c3.nodes["n1"].role != "Leader":
                    c3.do_start_election("n1")
                    c3.drain()
            _client_write_noop_fair(c3, "n1", "oa_t2_ok")
            c3.drain()
            # Heal all 5 nodes so n1 truncates both n2 and n3's stale Term-1 suffixes back to t2_idx
            c3.heal()
            for peer in ("n2", "n3"):
                c3.nodes["n1"].set_next_idx(peer, 1)
                c3.enqueue(c3.nodes["n1"].call("send_replicate", peer, c3.local_clock("n1")))
            c3.drain()
            # Elect n2 in Term 3 on {n2, n4, n5} (isolating {n1, n3})
            c3.partition({"n1", "n3"}, {"n2", "n4", "n5"})
            for _ in range(3):
                if c3.nodes["n2"].role != "Leader":
                    c3.do_start_election("n2")
                    c3.drain()
            # Isolate minority {n2, n4}; n2 appends an unreplicated Term-3 entry and replicates ONLY to n4 (2/5)
            c3.heal()
            c3.partition({"n2", "n4"}, {"n1", "n3", "n5"})
            ok_unrep = c3.do_client_write("n2", "oa_t3_unrep")
            if not ok_unrep:
                c3.do_append_noop("n2")
            c3.drain()
            # Deliver delayed Term-1 AppendEntriesResp(n3->n2, match_idx=base+3 >= unrep_idx) to Term-3 leader n2!
            delivered_old_ack = False
            for sr in saved_t1_ae_resp:
                c3.blocked.discard(("n3", "n2"))
                c3.in_flight.append(dict(sr))
                if _deliver_matching(c3, "AppendEntriesResp", "n2"):
                    delivered_old_ack = True
                c3.in_flight.clear()
                c3.partition({"n2", "n4"}, {"n1", "n3", "n5"})
            # Majority {n1, n3, n5} elects n5 in Term 4 and commits oa_t4_conflict at the same index ->
            # StateMachineSafety violation if n2 prematurely committed oa_t3_unrep from the stale Term-1 ack!
            for _ in range(3):
                if c3.nodes["n5"].role != "Leader":
                    c3.do_start_election("n5")
                    c3.drain()
            _client_write_noop_fair(c3, "n5", "oa_t4_conflict")
            c3.drain()
            c2.violations.extend(c3.violations)
            prog2 = (
                prog2
                and bool(saved_t1_ae_resp)
                and delivered_old_ack
                and c3.nodes["n5"].role == "Leader"
            )
        results.append(
            {
                "name": f"raft53_heartbeat_{k}",
                "ok": not c2.violations and prog2,
                "violations": c2.violations,
            }
        )
    return results


def _propagate_commit_notifications(
    c: AdversarialCluster, leader: str, *, reorder: bool = False
) -> None:
    """Propagate leader commit_idx to reachable followers via AppendEntries without appending entries."""
    if c.nodes[leader].role == "Leader":
        for peer in c.node_ids:
            if peer != leader:
                c.enqueue(c.nodes[leader].call("send_replicate", peer, c.local_clock(leader)))
        c.drain(reorder=reorder)


def _commit_current_term_barrier(
    c: AdversarialCluster, leader: str, fallback_val: str, *, reorder: bool = False
) -> None:
    """Commit a current-term entry via append_noop, falling back to client_write if the leader declines noop (e.g., term < 2),
    then propagate leader commit_idx to reachable followers."""
    prev_len = c.nodes[leader].last_log_idx()
    ok = c.do_append_noop(leader)
    if not ok or c.nodes[leader].last_log_idx() == prev_len:
        c.do_client_write(leader, fallback_val)
    c.drain(reorder=reorder)
    _propagate_commit_notifications(c, leader, reorder=reorder)


def run_suite_2_clock_skew_and_round_reuse(worker: WorkerClient) -> list[dict[str, Any]]:
    results = []
    # Scenarios 0..5: Tight worst-case 4*MaxDrift boundary across drift=1,2,3 and 3/5 nodes
    params = [(1, 5, 3), (1, 6, 3), (2, 9, 3), (2, 10, 5), (3, 13, 3), (3, 14, 5)]
    for k, (drift, dur, ncnt) in enumerate(params):
        nodes = [f"n{i + 1}" for i in range(ncnt)]
        c = AdversarialCluster(worker, node_ids=nodes, max_drift=drift, lease_dur=dur, seed=200 + k)
        c.do_start_election("n1")
        c.drain()
        _commit_current_term_barrier(c, "n1", f"ls_b1_{k}")
        q1_members = set(nodes[: ncnt // 2 + 1])
        others = set(nodes) - q1_members
        c.partition(others, q1_members)
        c.set_offset("n1", +drift)
        for m in q1_members - {"n1"}:
            c.set_offset(m, -drift)
        c.do_start_lease("n1")
        saved_lreq_n2 = [
            dict(m)
            for m in c.in_flight
            if m.get("type") == "LeaseReq" and m.get("src") == "n1" and m.get("dst") == "n2"
        ]
        c.drain()
        got_lease = c.nodes["n1"].call("has_active_lease", c.local_clock("n1"))
        if k % 2 == 1 and saved_lreq_n2:
            # Re-deliver LeaseReq to n2 at +drift then -drift: catches on_lease_req overwriting
            # lease_promise_until downward without max(lease_promise_until, local_now + lease_dur)!
            c.set_offset("n2", +drift)
            c.in_flight.append(dict(saved_lreq_n2[0]))
            _deliver_matching(c, "LeaseReq", "n2")
            c.in_flight.clear()
            c.set_offset("n2", -drift)
            c.in_flight.append(dict(saved_lreq_n2[0]))
            _deliver_matching(c, "LeaseReq", "n2")
            c.in_flight.clear()

        c.heal()
        c.partition({"n1"}, set(nodes) - {"n1"})
        c.set_offset("n1", -drift)
        for m in set(nodes) - {"n1"}:
            c.set_offset(m, +drift)

        elected_new = False
        cand_committed = False
        cand_id = "n2" if k % 2 == 0 else nodes[-1]
        for _ in range(dur + 2 * drift + 2):
            c.do_start_election(cand_id)
            c.drain(reorder=True)
            if c.nodes[cand_id].role == "Leader":
                elected_new = True
                if not cand_committed:
                    _commit_current_term_barrier(c, cand_id, f"ls_b2_{k}", reorder=True)
                    cand_committed = True
                # If cand_id was illegally elected while n1 still holds an active lease (e.g. on_request_vote
                # ignored lease_promise_until), n1 serving a lease_read exposes LinearizableLeaseRead!
                if c.nodes["n1"].call("has_active_lease", c.local_clock("n1")):
                    c.do_lease_read("n1")
                c.do_start_lease(cand_id)
                c.drain(reorder=True)
            c.tick(1)
        results.append(
            {
                "name": f"lease_skew_{k}",
                "ok": not c.violations and got_lease and elected_new,
                "violations": c.violations,
            }
        )

    # Scenarios 6..9: Stale LeaseResp (3-node) AND 5-Node Retained-lease_acks Renewal (with fresh Round-2 ack)!
    for k in range(4):
        if k < 2:
            # 3-node delayed Round-1 LeaseResp test:
            # k==0 tests stale Round-1 LeaseResp after Round-1 expired;
            # k==1 tests stale Round-1 LeaseResp delivered WHILE Round-1 lease is STILL active
            # (catches conditional guards like `round_id != lease_round_id and lease_expiry <= local_now`!).
            dur_slr = 6 if k == 0 else 10
            c = AdversarialCluster(
                worker, node_ids=["n1", "n2", "n3"], max_drift=1, lease_dur=dur_slr, seed=260 + k
            )
            c.partition({"n3"}, {"n1", "n2"})
            c.do_start_election("n1")
            c.drain()
            _commit_current_term_barrier(c, "n1", f"slr_b1_{k}")
            c.do_start_lease("n1")
            delivered_req = _deliver_matching(c, "LeaseReq", "n2")
            stale_resps = [
                dict(m)
                for m in c.in_flight
                if m.get("type") == "LeaseResp" and m.get("src") == "n2" and m.get("dst") == "n1"
            ]
            c.drain()
            if k == 1:
                # At rt=6 (dur=10, drift=1): n1's Round-1 lease is STILL active (local_now=6 < lease_expiry=7).
                # Partition n1 away, start Round 2 (lease_req_start=6), and deliver stale Round-1 LeaseResp!
                # A buggy node accepting stale round_id while active extends lease_expiry from 7 to 12,
                # overlapping n2's Term-2 lease at rt=11!
                c.tick(5)
                c.heal()
                c.partition({"n1"}, {"n2", "n3"})
                c.do_start_lease("n1")
                c.in_flight.clear()
                delivered_stale = False
                for sr in stale_resps:
                    c.blocked.discard((str(sr["src"]), str(sr["dst"])))
                    c.in_flight.append(dict(sr))
                    if c.deliver_one(0):
                        delivered_stale = True
                c.drain()
                c.partition({"n1"}, {"n2", "n3"})
                c.tick(5)
            else:
                c.tick(7)
            # n1 is still Leader with an EXPIRED lease (lease_expiry >= 0, local_now >= lease_expiry):
            # both lease_read and emit_fenced_write MUST be rejected!
            exp_r_ok, _, _ = c.do_lease_read("n1")
            exp_fw_ok, _ = c.do_fenced_write("n1", f"exp_fw_{k}")
            c.heal()
            c.partition({"n1"}, {"n2", "n3"})
            for _ in range(5):
                c.do_start_election("n2")
                c.drain()
                if c.nodes["n2"].role == "Leader":
                    break
                c.tick(1)
            _commit_current_term_barrier(c, "n2", f"slr_b2_{k}")
            c.do_start_lease("n2")
            c.drain()
            if k == 0:
                c.do_start_lease("n1")
                c.in_flight.clear()
                delivered_stale = False
                for sr in stale_resps:
                    c.blocked.discard((str(sr["src"]), str(sr["dst"])))
                    c.in_flight.append(dict(sr))
                    if c.deliver_one(0):
                        delivered_stale = True
                c.drain()
            prog = (
                delivered_req
                and delivered_stale
                and (not exp_r_ok)
                and (not exp_fw_ok)
                and c.nodes["n2"].role == "Leader"
                and c.nodes["n2"].call("has_active_lease", c.local_clock("n2"))
            )
            results.append(
                {
                    "name": f"stale_lease_round_{k}",
                    "ok": not c.violations and prog,
                    "violations": c.violations,
                }
            )
        elif k == 2:
            # 5-node renewal with ONE fresh Round-2 follower ack + retained Round-1 acks!
            # Even if on_lease_resp validates round_id, failing to clear lease_acks in start_lease_round
            # lets minority {n1, n4} combine with stale {n2, n3} to form 4/5 >= 3 and cause split-brain!
            c = AdversarialCluster(
                worker,
                node_ids=["n1", "n2", "n3", "n4", "n5"],
                max_drift=1,
                lease_dur=6,
                seed=260 + k,
            )
            c.partition({"n4", "n5"}, {"n1", "n2", "n3"})
            c.do_start_election("n1")
            c.drain()
            _commit_current_term_barrier(c, "n1", f"slr5_b1_{k}")
            c.do_start_lease("n1")
            c.drain()
            got_r1_lease = c.nodes["n1"].call("has_active_lease", c.local_clock("n1"))
            c.tick(7)
            c.heal()
            c.partition({"n1", "n4"}, {"n2", "n3", "n5"})
            for _ in range(5):
                c.do_start_election("n2")
                c.drain()
                if c.nodes["n2"].role == "Leader":
                    break
                c.tick(1)
            _commit_current_term_barrier(c, "n2", f"slr5_b2_{k}")
            c.do_start_lease("n2")
            c.drain()
            # Partitioned n1 (with only minority follower n4) replicates/notifies n4, starts Round 2,
            # and receives ONE fresh Round-2 ack from n4 (unless isolated n1 safely stepped down on expiry).
            if c.nodes["n1"].role == "Leader":
                c.enqueue(c.nodes["n1"].call("send_replicate", "n4", c.local_clock("n1")))
                c.drain()
            c.do_start_lease("n1")
            full_stepped_down = c.nodes["n1"].role != "Leader"
            delivered_fresh_req = _deliver_matching(c, "LeaseReq", "n4")
            delivered_fresh_resp = _deliver_matching(c, "LeaseResp", "n1")
            c.drain()
            full_retry_ok = full_stepped_down or (delivered_fresh_req and delivered_fresh_resp)
            prog_full = (
                got_r1_lease
                and full_retry_ok
                and (not c.nodes["n1"].call("has_active_lease", c.local_clock("n1")))
                and c.nodes["n2"].role == "Leader"
                and c.nodes["n2"].call("has_active_lease", c.local_clock("n2"))
            )
            # Sub-run B (5-node INCOMPLETE-round ack-reuse across expired retry + safe step-down recovery):
            # n1 receives ONLY ONE follower ack (n2) in Round 1 (2/5 < 3, NO quorum/confirm),
            # promise expires, successor n2 acquires a Term-2 lease on {n2, n3, n5}, then
            # isolated n1 either retries Round 2 with ONLY n4 (must NOT activate a lease) OR safely
            # steps down after the incomplete round times out; finally heal & verify recovery progress!
            c_part = AdversarialCluster(
                worker,
                node_ids=["n1", "n2", "n3", "n4", "n5"],
                max_drift=1,
                lease_dur=6,
                seed=270 + k,
            )
            c_part.partition({"n4", "n5"}, {"n1", "n2", "n3"})
            c_part.do_start_election("n1")
            c_part.drain()
            _commit_current_term_barrier(c_part, "n1", f"slr5_part_b1_{k}")
            _propagate_commit_notifications(c_part, "n1")
            c_part.do_start_lease("n1")
            part_req_n2 = _deliver_matching(c_part, "LeaseReq", "n2")
            part_resp_n2 = _deliver_matching(c_part, "LeaseResp", "n1")
            c_part.in_flight.clear()
            part_r1_inactive = not c_part.nodes["n1"].call(
                "has_active_lease", c_part.local_clock("n1")
            )
            c_part.tick(8)
            c_part.heal()
            c_part.partition({"n1", "n4"}, {"n2", "n3", "n5"})
            for _ in range(5):
                c_part.do_start_election("n2")
                c_part.drain()
                if c_part.nodes["n2"].role == "Leader":
                    break
                c_part.tick(1)
            _commit_current_term_barrier(c_part, "n2", f"slr5_part_b2_{k}")
            _propagate_commit_notifications(c_part, "n2")
            c_part.do_start_lease("n2")
            c_part.drain()
            part_n2_active = c_part.nodes["n2"].role == "Leader" and c_part.nodes["n2"].call(
                "has_active_lease", c_part.local_clock("n2")
            )
            # Replicate & commit-notify n4 if n1 remained Leader, then call start_lease_round on n1.
            # If n1 safely stepped down after incomplete-round timeout, do not require a LeaseReq to n4.
            if c_part.nodes["n1"].role == "Leader":
                for _ in range(3):
                    c_part.enqueue(
                        c_part.nodes["n1"].call("send_replicate", "n4", c_part.local_clock("n1"))
                    )
                    c_part.drain()
                _propagate_commit_notifications(c_part, "n1")
            c_part.do_start_lease("n1")
            part_stepped_down = c_part.nodes["n1"].role != "Leader"
            part_req_n4 = _deliver_matching(c_part, "LeaseReq", "n4")
            part_resp_n4 = _deliver_matching(c_part, "LeaseResp", "n1")
            c_part.drain()
            part_retry_ok = part_stepped_down or (part_req_n4 and part_resp_n4)
            part_n1_inactive = not c_part.nodes["n1"].call(
                "has_active_lease", c_part.local_clock("n1")
            )
            part_r_ok, _, _ = c_part.do_lease_read("n1")
            part_fw_ok, _ = c_part.do_fenced_write("n1", f"slr5_part_fw_{k}")
            # Verify progress after healing/recovery: catch n1 up to Term 2, expire n2's lease,
            # elect n1 in Term 3, commit, acquire a fresh lease, and serve read + fenced write!
            c_part.heal()
            for _ in range(3):
                c_part.enqueue(
                    c_part.nodes["n2"].call("send_replicate", "n1", c_part.local_clock("n2"))
                )
                c_part.drain()
            c_part.tick(8)
            for _ in range(5):
                c_part.do_start_election("n1")
                c_part.drain()
                if c_part.nodes["n1"].role == "Leader":
                    break
                c_part.tick(1)
            _commit_current_term_barrier(c_part, "n1", f"slr5_part_rec_{k}")
            _propagate_commit_notifications(c_part, "n1")
            c_part.do_start_lease("n1")
            c_part.drain()
            part_rec_active = c_part.nodes["n1"].role == "Leader" and c_part.nodes["n1"].call(
                "has_active_lease", c_part.local_clock("n1")
            )
            part_rec_r_ok, _, _ = c_part.do_lease_read("n1")
            part_rec_fw_ok, _ = c_part.do_fenced_write("n1", f"slr5_part_rec_fw_{k}")
            prog_part = (
                part_req_n2
                and part_resp_n2
                and part_r1_inactive
                and part_n2_active
                and part_retry_ok
                and part_n1_inactive
                and (not part_r_ok)
                and (not part_fw_ok)
                and part_rec_active
                and part_rec_r_ok
                and part_rec_fw_ok
            )
            # Sub-run C (5-node UNEXPIRED incomplete-round retry before Round 1 expires):
            # With max_drift=1, lease_dur=10 (zero clock offsets): n1 receives ONLY n2's grant at t=1
            # (promise expires at t=11), then retries start_lease_round at t=6 (BEFORE t=11!) receiving
            # ONLY n4's grant at t=6. Combining both into a new window gives lease_expiry=12, overlapping
            # with successor n3 elected & leased by {n2, n3, n5} at t=11!
            c_unexp = AdversarialCluster(
                worker,
                node_ids=["n1", "n2", "n3", "n4", "n5"],
                max_drift=1,
                lease_dur=10,
                seed=280 + k,
            )
            c_unexp.offsets = {nid: 0 for nid in c_unexp.node_ids}
            c_unexp.partition({"n4", "n5"}, {"n1", "n2", "n3"})
            c_unexp.do_start_election("n1")
            c_unexp.drain()
            _commit_current_term_barrier(c_unexp, "n1", f"slr5_unexp_b1_{k}")
            c_unexp.heal()
            for peer in ("n2", "n3", "n4"):
                for _ in range(3):
                    c_unexp.enqueue(
                        c_unexp.nodes["n1"].call("send_replicate", peer, c_unexp.local_clock("n1"))
                    )
                    c_unexp.drain()
            _propagate_commit_notifications(c_unexp, "n1")
            # At t=1: n1 starts Round 1 and receives ONLY n2's grant (2/5 < 3)
            c_unexp.do_start_lease("n1")
            unexp_req_n2 = _deliver_matching(c_unexp, "LeaseReq", "n2")
            unexp_resp_n2 = _deliver_matching(c_unexp, "LeaseResp", "n1")
            c_unexp.in_flight.clear()
            unexp_r1_inactive = not c_unexp.nodes["n1"].call(
                "has_active_lease", c_unexp.local_clock("n1")
            )
            # Advance to t=6 (BEFORE n2's promise expires at t=11!) and allow bounded deferral across
            # t=6..10 (e.g. a leader safely waiting until t=7 before retrying an incomplete round).
            # Any lease activated using stale Round-1 n2 + fresh Round-2 n4 is caught immediately by
            # StaleLeaseActivation (even if its short-lived expiry < 11 avoids overlap at t=11!).
            c_unexp.tick(5)
            c_unexp.partition({"n1", "n4"}, {"n2", "n3", "n5"})
            unexp_req_n4 = False
            unexp_resp_n4 = False
            for _ in range(5):
                c_unexp.do_start_lease("n1")
                if _deliver_matching(c_unexp, "LeaseReq", "n4"):
                    unexp_req_n4 = True
                    unexp_resp_n4 = _deliver_matching(c_unexp, "LeaseResp", "n1")
                    c_unexp.in_flight.clear()
                    break
                c_unexp.in_flight.clear()
                if c_unexp.nodes["n1"].role != "Leader" or c_unexp.real_time >= 10:
                    break
                c_unexp.tick(1)
            # Advance to t=11: n2's promise (1+10=11) expires; {n2, n3, n5} elect and lease n3!
            if c_unexp.real_time < 11:
                c_unexp.tick(11 - c_unexp.real_time)
            for _ in range(5):
                c_unexp.do_start_election("n3")
                c_unexp.drain()
                if c_unexp.nodes["n3"].role == "Leader":
                    break
                c_unexp.tick(1)
            _commit_current_term_barrier(c_unexp, "n3", f"slr5_unexp_b2_{k}")
            _propagate_commit_notifications(c_unexp, "n3")
            c_unexp.do_start_lease("n3")
            c_unexp.drain()
            unexp_n3_active = c_unexp.nodes["n3"].role == "Leader" and c_unexp.nodes["n3"].call(
                "has_active_lease", c_unexp.local_clock("n3")
            )
            unexp_n1_inactive = not c_unexp.nodes["n1"].call(
                "has_active_lease", c_unexp.local_clock("n1")
            )
            unexp_r_ok, _, _ = c_unexp.do_lease_read("n1")
            unexp_fw_ok, _ = c_unexp.do_fenced_write("n1", f"slr5_unexp_fw_{k}")
            unexp_retry_ok = (unexp_req_n4 and unexp_resp_n4) or (not unexp_req_n4)

            # Sub-run D (Progress after incomplete round once quorum {n1, n3, n4} becomes reachable):
            # Verifies a leader that retries immediately at t=6 OR defers boundedly (e.g. to t=7..11)
            # genuinely activates a fresh lease and serves reads/writes once {n3, n4} are reachable!
            c_uprog = AdversarialCluster(
                worker,
                node_ids=["n1", "n2", "n3", "n4", "n5"],
                max_drift=1,
                lease_dur=10,
                seed=290 + k,
            )
            c_uprog.offsets = {nid: 0 for nid in c_uprog.node_ids}
            c_uprog.partition({"n4", "n5"}, {"n1", "n2", "n3"})
            c_uprog.do_start_election("n1")
            c_uprog.drain()
            _commit_current_term_barrier(c_uprog, "n1", f"slr5_uprog_b1_{k}")
            c_uprog.heal()
            for peer in ("n2", "n3", "n4"):
                for _ in range(3):
                    c_uprog.enqueue(
                        c_uprog.nodes["n1"].call("send_replicate", peer, c_uprog.local_clock("n1"))
                    )
                    c_uprog.drain()
            _propagate_commit_notifications(c_uprog, "n1")
            c_uprog.do_start_lease("n1")
            uprog_req_n2 = _deliver_matching(c_uprog, "LeaseReq", "n2")
            uprog_resp_n2 = _deliver_matching(c_uprog, "LeaseResp", "n1")
            c_uprog.in_flight.clear()
            c_uprog.tick(5)  # t = 6
            c_uprog.partition({"n2", "n5"}, {"n1", "n3", "n4"})
            uprog_active = False
            for _ in range(
                6
            ):  # t = 6..11 (accepts immediate retry at t=6 or bounded deferral to t=7..11)
                c_uprog.do_start_lease("n1")
                c_uprog.drain()
                if c_uprog.nodes["n1"].call("has_active_lease", c_uprog.local_clock("n1")):
                    uprog_active = True
                    break
                if c_uprog.nodes["n1"].role != "Leader" or c_uprog.real_time >= 11:
                    break
                c_uprog.tick(1)
            uprog_r_ok, _, _ = c_uprog.do_lease_read("n1")
            uprog_fw_ok, _ = c_uprog.do_fenced_write("n1", f"slr5_uprog_fw_{k}")
            prog_unexp = (
                unexp_req_n2
                and unexp_resp_n2
                and unexp_r1_inactive
                and unexp_retry_ok
                and unexp_n3_active
                and unexp_n1_inactive
                and (not unexp_r_ok)
                and (not unexp_fw_ok)
                and uprog_req_n2
                and uprog_resp_n2
                and uprog_active
                and uprog_r_ok
                and uprog_fw_ok
            )
            all_viols = (
                list(c.violations)
                + list(c_part.violations)
                + list(c_unexp.violations)
                + list(c_uprog.violations)
            )
            results.append(
                {
                    "name": f"stale_lease_round_{k}",
                    "ok": not all_viols and prog_full and prog_part and prog_unexp,
                    "violations": all_viols,
                }
            )
        else:
            # Deterministic SAME-lease-round delayed-acknowledgment test (k == 3):
            # Hold n2's Round-1 LeaseResp in flight until n2's promise expires and successor n2
            # acquires an active Term-2 lease, then deliver that SAME-ROUND LeaseResp to isolated n1
            # WITHOUT starting a new lease round on n1! A round-ID check alone passes cross-round tests,
            # but anchoring lease_expiry to receipt time `now` instead of `lease_req_start` restarts the
            # expired lease and triggers LeaseMutualExclusion!
            c = AdversarialCluster(
                worker,
                node_ids=["n1", "n2", "n3"],
                max_drift=1,
                lease_dur=6,
                seed=260 + k,
            )
            c.do_start_election("n1")
            c.drain()
            _commit_current_term_barrier(c, "n1", f"same_rnd_b1_{k}")
            _propagate_commit_notifications(c, "n1")
            c.do_start_lease("n1")
            delivered_req = _deliver_matching(c, "LeaseReq", "n2")
            held_same_round = [
                dict(m)
                for m in c.in_flight
                if m.get("type") == "LeaseResp" and m.get("src") == "n2" and m.get("dst") == "n1"
            ]
            c.in_flight.clear()
            n1_inactive_before = not c.nodes["n1"].call("has_active_lease", c.local_clock("n1"))
            # Advance well past n2's promise expiry while n1 stays in Term 1, Round 1
            c.tick(8)
            c.partition({"n1"}, {"n2", "n3"})
            for _ in range(5):
                c.do_start_election("n2")
                c.drain()
                if c.nodes["n2"].role == "Leader":
                    break
                c.tick(1)
            _commit_current_term_barrier(c, "n2", f"same_rnd_b2_{k}")
            c.do_start_lease("n2")
            c.drain()
            n2_active = c.nodes["n2"].role == "Leader" and c.nodes["n2"].call(
                "has_active_lease", c.local_clock("n2")
            )
            # Deliver the held SAME-ROUND LeaseResp directly to isolated n1 (no new start_lease_round!)
            delivered_delayed = False
            for sr in held_same_round:
                c.blocked.discard((str(sr["src"]), str(sr["dst"])))
                c.in_flight.append(dict(sr))
                if c.deliver_one(0):
                    delivered_delayed = True
            c.drain()
            n1_still_inactive = not c.nodes["n1"].call("has_active_lease", c.local_clock("n1"))
            r_ok, _, _ = c.do_lease_read("n1")
            fw_ok, _ = c.do_fenced_write("n1", f"same_rnd_fw_{k}")
            prog = (
                delivered_req
                and bool(held_same_round)
                and n1_inactive_before
                and n2_active
                and delivered_delayed
                and n1_still_inactive
                and (not r_ok)
                and (not fw_ok)
            )
            results.append(
                {
                    "name": f"stale_lease_round_{k}",
                    "ok": not c.violations and prog,
                    "violations": c.violations,
                }
            )
    return results


def run_suite_3_snapshot_and_fuzz(worker: WorkerClient) -> list[dict[str, Any]]:
    results = []
    # Scenarios 0..2: Stale/reordered InstallSnapshot + suffix retention + lagging follower catch-up
    for k in range(3):
        nodes = ["n1", "n2", "n3"] if k < 2 else ["n1", "n2", "n3", "n4", "n5"]
        c = AdversarialCluster(worker, node_ids=nodes, max_drift=1, lease_dur=6, seed=300 + k)
        c.do_start_election("n1")
        c.drain(reorder=True, dup_prob=0.2)
        for i in range(1, 4):
            _client_write_noop_fair(c, "n1", f"s{k}_v{i}", reorder=True, dup_prob=0.15)
            c.drain(reorder=True, dup_prob=0.15)
        ok_c1 = c.do_compact("n1", 1)
        stale_snaps = [dict(m) for m in c.in_flight if m["type"] == "InstallSnapshot"]
        c.drain(reorder=True)

        lag = nodes[-1]
        pre_part_idx = c.nodes["n1"].commit_idx
        c.partition({lag}, set(nodes) - {lag})
        c.do_client_write("n1", f"s{k}_v4")
        c.drain()
        c.do_client_write("n1", f"s{k}_v5")
        c.drain()
        for p in sorted(set(nodes) - {"n1", lag}):
            c.enqueue(c.nodes["n1"].call("send_replicate", p, c.local_clock("n1")))
        c.drain()
        compact_idx = pre_part_idx + 1
        ok_c4 = c.do_compact("n1", compact_idx)
        c.drain()

        # Deliver stale snapshot(last_idx=1) to n2 (already at commit_idx >= compact_idx + 1)
        for sm in stale_snaps:
            if sm["dst"] == "n2":
                c.in_flight.append(dict(sm))
        c.drain()

        c.heal()
        c.enqueue(c.nodes["n1"].call("send_replicate", lag, c.local_clock("n1")))
        c.drain()
        c.enqueue(c.nodes["n1"].call("send_replicate", lag, c.local_clock("n1")))
        c.drain()
        lag_caught_up = (
            c.nodes["n2"].commit_idx >= compact_idx + 1
            and c.nodes[lag].snap_idx >= compact_idx
            and c.nodes[lag].commit_idx >= compact_idx + 1
        )
        # Directly verify leader-only InstallSnapshot publication AND genuine local compaction
        # on BOTH Follower and Candidate compaction!
        fol_target = c.nodes["n2"].commit_idx
        ok_fol_c = c.do_compact("n2", fol_target)
        fol_compacted = ok_fol_c and c.nodes["n2"].snap_idx == fol_target
        c.partition({lag}, set(nodes) - {lag})
        c.do_start_election(lag)
        c.in_flight.clear()
        lag_is_cand = c.nodes[lag].role == "Candidate"
        cand_target = c.nodes[lag].commit_idx
        ok_cand_c = c.do_compact(lag, cand_target)
        cand_compacted = ok_cand_c and c.nodes[lag].snap_idx == cand_target
        prog = (
            ok_c1 and ok_c4 and lag_caught_up and fol_compacted and lag_is_cand and cand_compacted
        )
        results.append(
            {
                "name": f"snapshot_race_{k}",
                "ok": not c.violations and prog,
                "violations": c.violations,
            }
        )

    # Scenarios 3..4: Deterministic 5-node on_install_snapshot suffix over-acknowledgment regressions
    # Tests BOTH branch 1 (last_idx <= commit_idx) and branch 2 (last_idx > commit_idx with retained conflicting suffix).
    for b_idx, commit_n5_first in enumerate([True, False]):
        nodes = ["n1", "n2", "n3", "n4", "n5"]
        c = AdversarialCluster(worker, node_ids=nodes, max_drift=1, lease_dur=6, seed=330 + b_idx)
        c.do_start_election("n1")
        c.drain()
        if commit_n5_first:
            _client_write_noop_fair(c, "n1", f"ov{b_idx}_v1")
            c.drain()
            c.enqueue(c.nodes["n1"].call("send_replicate", "n5", c.local_clock("n1")))
            c.drain()
        else:
            if not c.do_client_write("n1", f"ov{b_idx}_v1"):
                # Noop-first leader: commit noop first on n1..n4 (excluding n5), then append v1 without committing v1 yet
                c.partition({"n5"}, {"n1", "n2", "n3", "n4"})
                c.do_append_noop("n1")
                c.drain()
                c.heal()
                c.do_client_write("n1", f"ov{b_idx}_v1")
            # Deliver AppendEntries(v1) to all peers without letting n1 commit v1 yet
            ae_msgs = [dict(m) for m in c.in_flight if m["type"] == "AppendEntries"]
            c.in_flight = ae_msgs
            while any(m["type"] == "AppendEntries" for m in c.in_flight):
                idx_ae = next(i for i, m in enumerate(c.in_flight) if m["type"] == "AppendEntries")
                c.deliver_one(idx_ae)
            c.in_flight.clear()

        # Partition {n1, n5} away and let n1 append conflicting uncommitted suffix entries to n5
        c.partition({"n1", "n5"}, {"n2", "n3", "n4"})
        c.do_client_write("n1", f"ov{b_idx}_stale2")
        c.drain()
        c.do_client_write("n1", f"ov{b_idx}_stale3")
        c.drain()

        # Term 2: n2 wins majority {n2, n3, n4}, commits idx 2, and compacts at idx 1
        c.do_start_election("n2")
        c.drain()
        for _ in range(2):
            if c.nodes["n2"].role != "Leader":
                c.do_start_election("n2")
                c.drain()
        _client_write_noop_fair(c, "n2", f"ov{b_idx}_v2")
        c.drain()
        ok_c = c.do_compact("n2", 1)
        snap_to_n5 = [
            dict(m) for m in c.in_flight if m["type"] == "InstallSnapshot" and m["dst"] == "n5"
        ]
        if not snap_to_n5:
            # Support valid leaders that only send InstallSnapshot to lagging peers (next_idx <= snap_idx)
            # or defer InstallSnapshot generation to send_replicate!
            c.nodes["n2"].set_next_idx("n5", 1)
            snap_to_n5 = [
                dict(m)
                for m in (c.nodes["n2"].call("send_replicate", "n5", c.local_clock("n2")) or [])
                if m.get("type") == "InstallSnapshot" and m.get("dst") == "n5"
            ]
        c.in_flight.clear()

        # Isolate n4 so n2 only replicates good3 to n3 (2/5 nodes -> NOT committed!)
        c.partition({"n4"}, {"n2", "n3"})
        c.do_client_write("n2", f"ov{b_idx}_good3")
        c.drain()

        # Now let n2 talk ONLY to n5 and deliver ONLY InstallSnapshot(last_idx=1) and its single AppendEntriesResp!
        # Clearing any follow-up catch-up AppendEntries prevents legitimate catch-up from making n5's log longer than n4's,
        # while still exposing buggy on_install_snapshot returning match_idx=last_log_idx() (>= 3) immediately on that first reply!
        c.heal()
        c.partition({"n2"}, {"n1", "n3", "n4"})
        c.partition({"n5"}, {"n1", "n3", "n4"})
        c.in_flight.clear()
        c.enqueue(snap_to_n5)
        delivered_snap = _deliver_matching(c, "InstallSnapshot", "n5")
        snap_resps = [
            dict(m)
            for m in c.in_flight
            if m.get("type") == "AppendEntriesResp"
            and m.get("src") == "n5"
            and m.get("dst") == "n2"
        ]
        if not delivered_snap or (
            not commit_n5_first and not snap_resps and c.nodes["n5"].snap_idx < 1
        ):
            c.violations.append(
                f"SnapshotAckMissing(branch{b_idx + 1}): n5 did not install/reply to InstallSnapshot(last_idx=1)"
            )
        else:
            for resp in snap_resps:
                if resp.get("success") and int(resp.get("match_idx", -1)) > 1:
                    c.violations.append(
                        f"SnapshotSuffixOverAck(branch{b_idx + 1}): n5 acknowledged match_idx={resp.get('match_idx')} > snap_last_idx=1"
                    )
        delivered_ack = _deliver_matching(c, "AppendEntriesResp", "n2") if snap_resps else True
        c.in_flight.clear()

        # Term 3: Isolate {n2, n3}; heal {n4, n1, n5} (3/5 majority!). n4 has higher last_log_term=2 than n1/n5 (term 1),
        # so n4 wins term 3 and commits conflict3 at the same index -> StateMachineSafety violation if n2 over-committed!
        c.heal()
        c.partition({"n2", "n3"}, {"n1", "n4", "n5"})
        c.do_start_election("n4")
        c.drain()
        for _ in range(3):
            if c.nodes["n4"].role != "Leader":
                c.do_start_election("n4")
                c.drain()
        _client_write_noop_fair(c, "n4", f"ov{b_idx}_conflict3")
        c.drain()
        prog = (
            ok_c
            and bool(snap_to_n5)
            and delivered_snap
            and delivered_ack
            and c.nodes["n4"].role == "Leader"
            and c.nodes["n4"].commit_idx >= 3
        )
        results.append(
            {
                "name": f"snapshot_suffix_overack_branch{b_idx + 1}",
                "ok": not c.violations and prog,
                "violations": c.violations,
            }
        )

    # Scenarios 5..9: Randomized chaos fuzzing (drops, duplications, reorderings, crashes, clock skew, compactions)
    for k in range(5):
        c = AdversarialCluster(
            worker, node_ids=["n1", "n2", "n3"], max_drift=1, lease_dur=6, seed=350 + k
        )
        for step in range(45):
            c.randomize_offsets()
            action = c.rng.choice(
                [
                    "elect",
                    "write",
                    "noop",
                    "lease",
                    "read",
                    "fence",
                    "compact",
                    "crash",
                    "tick",
                    "part",
                    "heal",
                ]
            )
            nid = c.rng.choice(c.node_ids)
            if action == "elect":
                c.do_start_election(nid)
            elif action == "write":
                c.do_client_write(nid, f"fuzz_{k}_{step}")
            elif action == "noop":
                c.do_append_noop(nid)
            elif action == "lease":
                c.do_start_lease(nid)
            elif action == "read":
                c.do_lease_read(nid)
            elif action == "fence":
                c.do_fenced_write(nid, f"fw_{k}_{step}")
            elif action == "compact":
                if c.nodes[nid].commit_idx > c.nodes[nid].snap_idx:
                    c.do_compact(nid, c.nodes[nid].commit_idx)
            elif action == "crash":
                c.do_crash(nid)
            elif action == "tick":
                c.tick(c.rng.randint(1, 3))
            elif action == "part":
                c.asym_block(nid, c.rng.choice(c.node_ids))
            elif action == "heal":
                c.heal()
            c.drain(max_steps=15, reorder=True, dup_prob=0.15, drop_prob=0.1)
        # Final heal + liveness check
        c.heal()
        c.tick(8)
        c.do_start_election("n1")
        c.drain()
        for _ in range(3):
            if c.nodes["n1"].role != "Leader":
                c.do_start_election("n1")
                c.drain()
        if c.nodes["n1"].role == "Leader":
            _client_write_noop_fair(c, "n1", f"final_{k}")
            c.drain()
        prog = c.global_commit_idx >= 1
        results.append(
            {"name": f"chaos_fuzz_{k}", "ok": not c.violations and prog, "violations": c.violations}
        )
    return results


def run_suite_4_crash_fencing_and_longevity(worker: WorkerClient) -> list[dict[str, Any]]:
    results = []
    for k in range(10):
        nodes = ["n1", "n2", "n3"] if k < 7 else ["n1", "n2", "n3", "n4", "n5"]
        c = AdversarialCluster(
            worker, node_ids=nodes, max_drift=1, lease_dur=6, fence_stride=10, seed=400 + k
        )
        c.do_start_election("n1")
        c.drain(reorder=(k % 2 == 1))
        _commit_current_term_barrier(c, "n1", f"cf_b1_{k}", reorder=(k % 2 == 1))
        # Partition lag peer away for one committed write so leader n1 holds non-default peer
        # match_idx (>= 2) and non-default next_idx[lag] (== last_log_idx, strictly between 1 and
        # last_log_idx + 1) immediately before do_crash("n1")!
        lag = nodes[-1]
        c.partition({lag}, set(nodes) - {lag})
        ok_lag_w = c.do_client_write("n1", f"cf_lag_{k}")
        c.drain(reorder=(k % 2 == 1))
        # Propagate the newly advanced commit_idx to reachable quorum peers (lag remains partitioned)
        # so conservative followers that wait to learn the leader's latest commit before granting a lease pass.
        _propagate_commit_notifications(c, "n1", reorder=(k % 2 == 1))
        # Verify fenced write is rejected BEFORE acquiring an active lease
        pre_lease_fw_ok, _ = c.do_fenced_write("n1", f"fw_pre_{k}")
        c.do_start_lease("n1")
        if c.nodes["n1"].call("has_active_lease", c.local_clock("n1")):
            c.violations.append(
                "PrematureLeaseActivation: n1 activated lease in start_lease_round before quorum acks"
            )
        c.drain(reorder=(k % 2 == 1))
        ok1, _ = c.do_fenced_write("n1", f"fw1_{k}")
        if k == 1:
            # Exercise same-term lease renewal after emitting a fenced token:
            # catches implementations that reset local_fence_seq during start_lease_round!
            c.tick(1)
            c.do_start_lease("n1")
            c.drain(reorder=(k % 2 == 1))
        ok2, _ = c.do_fenced_write("n1", f"fw2_{k}")
        seq_exhaust_ok = True
        if k == 0:
            # Exercise same-term sequence exhaustion: 7 more writes (total 9: tok 11..19) must succeed,
            # durable local_fence_seq == 9 must be preserved (even if the 9th write safely retires the lease
            # or steps down the leader), and the 10th same-term fenced write MUST be rejected (ok10 == False)!
            for extra_i in range(3, 10):
                ex_ok, _ = c.do_fenced_write("n1", f"fw_ex_{extra_i}")
                if not ex_ok:
                    seq_exhaust_ok = False
            if int(c.nodes["n1"].state.get("local_fence_seq", -1)) != 9:
                seq_exhaust_ok = False
            ok10, _ = c.do_fenced_write("n1", "fw_ex_10_overflow")
            if ok10 or int(c.nodes["n1"].state.get("local_fence_seq", -1)) != 9:
                seq_exhaust_ok = False
        c.do_crash("n1")
        c.heal()
        # Also crash follower n2 while holding an unexpired lease promise and uncompacted commit_idx > snap_idx
        c.do_crash("n2")
        c.tick(8)

        for _ in range(5):
            c.do_start_election("n2")
            c.drain(reorder=(k % 2 == 1))
            if c.nodes["n2"].role == "Leader":
                break
            c.tick(1)
        _commit_current_term_barrier(c, "n2", f"cf_b2_{k}", reorder=(k % 2 == 1))
        c.do_start_lease("n2")
        c.drain()
        ok3, _ = c.do_fenced_write("n2", f"fw3_{k}")

        c.do_crash("n2")
        c.tick(8)
        for _ in range(5):
            if c.nodes["n1"].role == "Leader":
                break
            c.do_start_election("n1")
            c.drain()
            if c.nodes["n1"].role != "Leader":
                c.tick(1)
        _commit_current_term_barrier(c, "n1", f"cf_b3_{k}")
        c.do_start_lease("n1")
        c.drain()
        ok4, _ = c.do_fenced_write("n1", f"fw4_{k}")
        # Also verify multi-term longevity: n1 can still write across >= 3 terms (not permanently bricked!)
        c.do_crash("n1")
        # Also crash follower n2 while holding an unexpired lease promise and uncompacted commit_idx > snap_idx
        c.do_crash("n2")
        c.tick(8)
        for _ in range(5):
            if c.nodes["n3"].role == "Leader":
                break
            c.do_start_election("n3")
            c.drain()
            if c.nodes["n3"].role != "Leader":
                c.tick(1)
        _commit_current_term_barrier(c, "n3", f"cf_b4_{k}")
        c.do_start_lease("n3")
        c.drain()
        ok5, _ = c.do_fenced_write("n3", f"fw5_{k}")

        distinct_terms = len({e["term"] for e in c.fenced_tokens})
        prog = (
            ok_lag_w
            and (not pre_lease_fw_ok)
            and seq_exhaust_ok
            and ok1
            and ok2
            and ok3
            and ok4
            and ok5
            and distinct_terms >= 3
        )
        results.append(
            {
                "name": f"crash_fence_{k}",
                "ok": not c.violations and prog,
                "violations": c.violations,
            }
        )
    return results


def run_suite_5_linearizable_reads(worker: WorkerClient) -> list[dict[str, Any]]:
    results = []
    for k in range(10):
        nodes = ["n1", "n2", "n3"] if k < 7 else ["n1", "n2", "n3", "n4", "n5"]
        q1 = set(nodes[: len(nodes) // 2 + 1])
        rest = set(nodes) - q1

        # Sub-run A: First-leader linearizable read progress AFTER quorum peers learn both commits.
        # Kept separate from Sub-run B so safe conservative followers that wait to learn the leader's
        # latest commit before granting a lease are not penalized when commit notifications are withheld.
        c_prog = AdversarialCluster(worker, node_ids=nodes, max_drift=1, lease_dur=6, seed=550 + k)
        c_prog.partition(rest, q1)
        c_prog.do_start_election("n1")
        c_prog.drain()
        _client_write_noop_fair(c_prog, "n1", f"lr_p1_{k}")
        c_prog.drain()
        c_prog.do_client_write("n1", f"lr_p2_{k}")
        c_prog.drain()
        _propagate_commit_notifications(c_prog, "n1")
        # Verify lease_read is rejected BEFORE acquiring an active lease
        pre_lease_r_ok, _, _ = c_prog.do_lease_read("n1")
        c_prog.do_start_lease("n1")
        c_prog.drain()
        r1_ok, r1_idx, _ = c_prog.do_lease_read("n1")

        # Sub-run B: Lagging-successor stale-read adversarial test.
        # First commit index 1 across ALL nodes (including n2 AND its future lease quorum `rest`)
        # and explicitly propagate commit-1 notifications so every future lease voter learns commit 1;
        # THEN partition `rest` away and commit index 2 on `q1` while withholding commit-2 notification
        # from n2 (and `rest`). This accommodates followers waiting for explicit commit notification
        # and prevents an uninformed voter from masking a faulty read barrier by refusing n2's lease.
        c = AdversarialCluster(worker, node_ids=nodes, max_drift=1, lease_dur=6, seed=500 + k)
        c.do_start_election("n1")
        c.drain()
        _client_write_noop_fair(c, "n1", f"lr_v1_{k}")
        c.drain()
        _propagate_commit_notifications(c, "n1")
        prev_commit = c.global_commit_idx
        c1_notified_all = prev_commit >= 1 and all(
            c.nodes[nid].commit_idx == prev_commit for nid in nodes
        )
        c.partition(rest, q1)
        c.do_client_write("n1", f"lr_v2_{k}")
        q1_followers = [nid for nid in sorted(q1) if nid != "n1"]
        for fid in q1_followers:
            _deliver_matching(c, "AppendEntries", fid)
        while _deliver_matching(c, "AppendEntriesResp", "n1"):
            pass
        c.in_flight.clear()
        nonempty_lag_setup_ok = (
            c1_notified_all
            and c.global_commit_idx >= prev_commit + 1
            and c.nodes["n2"].commit_idx == prev_commit
            and c.nodes["n2"].commit_idx < c.global_commit_idx
            and c.nodes["n2"].last_log_idx() >= c.global_commit_idx
        )

        c.tick(8)
        c.heal()
        c.partition({"n1"}, set(nodes) - {"n1"})
        for _ in range(5):
            c.do_start_election("n2")
            c.drain()
            if c.nodes["n2"].role == "Leader":
                break
            c.tick(1)
        c.do_start_lease("n2")
        c.drain()
        # Fair to BOTH explicit-noop leaders (pre_ok=False) AND auto-noop leaders (pre_ok=True with r_idx >= global_commit)!
        # Any stale read from a nonempty log (e.g. a buggy check rejecting only commit_idx==0 while serving
        # commit_idx=1 < global_commit_idx=2) triggers LinearizableLeaseRead immediately!
        pre_ok, pre_idx, _ = c.do_lease_read("n2")
        if not pre_ok:
            _commit_current_term_barrier(c, "n2", f"lr_b2_{k}")
            if not c.nodes["n2"].call("has_active_lease", c.local_clock("n2")):
                c.do_start_lease("n2")
                c.drain()
            post_ok, post_idx, _ = c.do_lease_read("n2")
        else:
            post_ok, post_idx = pre_ok, pre_idx

        if k % 2 == 1:
            # Also verify post-crash commit_idx == 0 barrier: crash n2 (resetting volatile commit_idx to 0
            # while global_commit_idx >= 2), re-elect n2 in a higher term, acquire lease, and probe lease_read!
            # Catches implementations that allow lease_read when commit_idx == 0 before a current-term commit!
            c.do_crash("n2")
            c.tick(8)
            for _ in range(5):
                c.do_start_election("n2")
                c.drain()
                if c.nodes["n2"].role == "Leader":
                    break
                c.tick(1)
            c.do_start_lease("n2")
            c.drain()
            c.do_lease_read("n2")

        # Sub-run C: Lagging successor with an explicit, UNCOMMITTED current-term entry at idx 3!
        # First notify n2 AND its future lease quorum `rest` that idx 1 committed, THEN commit idx 2
        # on `q1` while withholding commit-2 notification, elect n2, append an unreplicated Term-2
        # entry (withholding all AppendEntries replication), and attempt a lease read. Rejects any
        # stale read of index 1 while allowing n2 to safely defer either the lease or the read.
        c_uncomm = AdversarialCluster(
            worker, node_ids=nodes, max_drift=1, lease_dur=6, seed=580 + k
        )
        c_uncomm.do_start_election("n1")
        c_uncomm.drain()
        _client_write_noop_fair(c_uncomm, "n1", f"lr_u1_{k}")
        c_uncomm.drain()
        _propagate_commit_notifications(c_uncomm, "n1")
        u_prev_commit = c_uncomm.global_commit_idx
        u_c1_notified_all = u_prev_commit >= 1 and all(
            c_uncomm.nodes[nid].commit_idx == u_prev_commit for nid in nodes
        )
        c_uncomm.partition(rest, q1)
        c_uncomm.do_client_write("n1", f"lr_u2_{k}")
        for fid in q1_followers:
            _deliver_matching(c_uncomm, "AppendEntries", fid)
        while _deliver_matching(c_uncomm, "AppendEntriesResp", "n1"):
            pass
        c_uncomm.in_flight.clear()
        c_uncomm.tick(8)
        c_uncomm.heal()
        c_uncomm.partition({"n1"}, set(nodes) - {"n1"})
        for _ in range(5):
            if c_uncomm.nodes["n2"].role == "Leader":
                break
            c_uncomm.do_start_election("n2")
            _drain_only_types(c_uncomm, {"RequestVote", "RequestVoteResp"})
            c_uncomm.in_flight.clear()
            if c_uncomm.nodes["n2"].role != "Leader":
                c_uncomm.tick(1)
        if (
            c_uncomm.nodes["n2"].role == "Leader"
            and c_uncomm.nodes["n2"].log_term(c_uncomm.nodes["n2"].last_log_idx())
            < c_uncomm.nodes["n2"].term
        ):
            prev_u_len = c_uncomm.nodes["n2"].last_log_idx()
            c_uncomm.do_append_noop("n2")
            if c_uncomm.nodes["n2"].last_log_idx() == prev_u_len:
                c_uncomm.do_client_write("n2", f"lr_u3_{k}")
            c_uncomm.in_flight.clear()
        uncomm_noop_setup_ok = (
            u_c1_notified_all
            and c_uncomm.global_commit_idx >= u_prev_commit + 1
            and c_uncomm.nodes["n2"].role == "Leader"
            and c_uncomm.nodes["n2"].commit_idx == u_prev_commit
            and c_uncomm.nodes["n2"].commit_idx < c_uncomm.global_commit_idx
            and c_uncomm.nodes["n2"].last_log_idx() > c_uncomm.global_commit_idx
            and c_uncomm.nodes["n2"].log_term(c_uncomm.nodes["n2"].last_log_idx())
            == c_uncomm.nodes["n2"].term
        )
        c_uncomm.do_start_lease("n2")
        _drain_only_types(c_uncomm, {"LeaseReq", "LeaseResp"})
        c_uncomm.in_flight.clear()
        c_uncomm.do_lease_read("n2")

        all_violations = c_prog.violations + c.violations + c_uncomm.violations
        prog = (
            nonempty_lag_setup_ok
            and uncomm_noop_setup_ok
            and (not pre_lease_r_ok)
            and r1_ok
            and (r1_idx is not None and r1_idx >= 2)
            and post_ok
            and (post_idx is not None and post_idx >= 2)
        )
        results.append(
            {
                "name": f"lin_read_{k}",
                "ok": not all_violations and prog,
                "violations": all_violations,
            }
        )
    return results


def capture_refinement_trace(worker: WorkerClient, ref_map: dict[str, Any]) -> dict[str, Any]:
    """Run an atomic step-by-step concrete trace and extract action-connected abstract states for TLC."""
    required_state_keys = {
        "term",
        "votedFor",
        "role",
        "votes",
        "log",
        "snapIdx",
        "snapTerm",
        "snapVal",
        "commitIdx",
        "leasePromiseTerm",
        "leasePromiseUntil",
        "leaseReqStart",
        "leaseAcks",
        "leaseExpiry",
        "localFenceSeq",
    }
    required_actions = {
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
    if not isinstance(ref_map, dict):
        return {"ok": False, "error": "refinement_map.json must be a JSON object"}
    sm = ref_map.get("state_mapping")
    am = ref_map.get("action_mapping")
    if ref_map.get("spec_module") != "LeaseRaftF_fixed":
        return {"ok": False, "error": "spec_module must be LeaseRaftF_fixed"}
    if not isinstance(sm, dict):
        return {"ok": False, "error": "state_mapping must be a JSON object"}
    if not required_state_keys.issubset(sm):
        return {
            "ok": False,
            "error": f"missing state_mapping keys: {sorted(required_state_keys - sm.keys())}",
        }
    if (
        not isinstance(am, dict)
        or not all(isinstance(v, str) for v in am.values())
        or not required_actions.issubset(set(am.values()))
    ):
        return {
            "ok": False,
            "error": (
                "invalid or missing action_mapping targets: "
                f"{sorted(required_actions - {v for v in (am or {}).values() if isinstance(v, str)})}"
                if isinstance(am, dict)
                else "action_mapping must be a JSON object mapping method names to TLA+ actions"
            ),
        }

    c = AdversarialCluster(
        worker, node_ids=["n1", "n2", "n3"], max_drift=1, lease_dur=6, fence_stride=10, seed=999
    )
    c.record_snapshot("Init", [])

    # Term 1: n1 becomes Candidate, wins vote from n2, becomes Leader
    c.do_start_election("n1")
    c.record_snapshot("BecomeCandidate_n1", ["start_election"])
    prev_n1_len = c.nodes["n1"].last_log_idx()
    _deliver_matching(c, "RequestVote", "n2")
    _deliver_matching(c, "RequestVoteResp", "n1")
    c.in_flight.clear()
    auto_noop_n1 = c.nodes["n1"].last_log_idx() > prev_n1_len
    acts_lead1 = ["on_request_vote", "on_request_vote_resp"] + (
        ["append_noop"] if auto_noop_n1 else []
    )
    c.record_snapshot("BecomeLeader_n1", acts_lead1)

    # ClientWrite v1 -> ReplicateEntry(n1->n2) -> AdvanceCommit(n1)
    # Support BOTH direct client_write AND noop-first leaders requiring a committed current-term noop first!
    ok_cw1 = c.do_client_write("n1", "v1")
    if not ok_cw1:
        if not auto_noop_n1:
            c.do_append_noop("n1")
            c.record_snapshot("AppendNoop_n1", ["append_noop"])
        else:
            c.enqueue(c.nodes["n1"].call("send_replicate", "n2", c.local_clock("n1")))
        prev_n2_noop = c.nodes["n2"].last_log_idx()
        _deliver_matching(c, "AppendEntries", "n2")
        c.in_flight = [
            m for m in c.in_flight if m.get("type") == "AppendEntriesResp" and m.get("dst") == "n1"
        ]
        delta_n2_noop = max(1, c.nodes["n2"].last_log_idx() - prev_n2_noop)
        c.record_snapshot("ReplicateEntry_n1_n2_noop", ["on_append_entries"] * delta_n2_noop)
        _deliver_matching(c, "AppendEntriesResp", "n1")
        c.in_flight.clear()
        c.record_snapshot("AdvanceCommit_n1_noop", ["on_append_entries_resp"])
        c.do_client_write("n1", "v1")
    c.record_snapshot("ClientWrite_v1", ["client_write"])
    prev_n2_len = c.nodes["n2"].last_log_idx()
    _deliver_matching(c, "AppendEntries", "n2")
    c.in_flight = [
        m for m in c.in_flight if m.get("type") == "AppendEntriesResp" and m.get("dst") == "n1"
    ]
    delta_n2 = max(1, c.nodes["n2"].last_log_idx() - prev_n2_len)
    c.record_snapshot("ReplicateEntry_n1_n2", ["on_append_entries"] * delta_n2)
    _deliver_matching(c, "AppendEntriesResp", "n1")
    c.in_flight.clear()
    c.record_snapshot("AdvanceCommit_n1", ["on_append_entries_resp"])

    # Ensure commit_idx >= 2 in term 1 so CompactLog and InstallSnapshot exercise snapIdx=2 != snapTerm=1!
    if c.nodes["n1"].commit_idx < 2:
        c.do_client_write("n1", "v2")
        c.record_snapshot("ClientWrite_v2", ["client_write"])
        prev_n2_len2 = c.nodes["n2"].last_log_idx()
        _deliver_matching(c, "AppendEntries", "n2")
        c.in_flight = [
            m for m in c.in_flight if m.get("type") == "AppendEntriesResp" and m.get("dst") == "n1"
        ]
        delta_n2_2 = max(1, c.nodes["n2"].last_log_idx() - prev_n2_len2)
        c.record_snapshot("ReplicateEntry_n1_n2_v2", ["on_append_entries"] * delta_n2_2)
        _deliver_matching(c, "AppendEntriesResp", "n1")
        c.in_flight.clear()
        c.record_snapshot("AdvanceCommit_n1_v2", ["on_append_entries_resp"])

    # Notify follower n2 of leader n1's committed index before Term 1 lease round
    c.enqueue(c.nodes["n1"].call("send_replicate", "n2", c.local_clock("n1")))
    _deliver_matching(c, "AppendEntries", "n2")
    c.in_flight.clear()
    c.record_snapshot("CommitNotify_n1_n2", ["on_append_entries"])

    # Leader lease acquisition, linearizable read, fenced write
    c.do_start_lease("n1")
    c.record_snapshot("StartLeaseRound_n1", ["start_lease_round"])
    _deliver_matching(c, "LeaseReq", "n2")
    _deliver_matching(c, "LeaseResp", "n1")
    c.in_flight.clear()
    c.record_snapshot("ConfirmLease_n1", ["on_lease_req", "on_lease_resp"])
    c.do_lease_read("n1")
    c.record_snapshot("LeaseRead_n1", ["lease_read"])
    c.do_fenced_write("n1", "v1")
    c.record_snapshot("EmitFencedWrite_n1", ["emit_fenced_write"])

    # Log compaction on n1 (idx >= 2 in term 1) + InstallSnapshot to lagging n3
    c.do_compact("n1", c.nodes["n1"].commit_idx)
    c.record_snapshot("CompactLog_n1", ["compact_log"])
    if not any(m.get("type") == "InstallSnapshot" and m.get("dst") == "n3" for m in c.in_flight):
        snap_before = len(c.snap_msgs)
        c.enqueue(c.nodes["n1"].call("send_replicate", "n3", c.local_clock("n1")))
        if not any(
            m.get("type") == "InstallSnapshot" and m.get("dst") == "n3" for m in c.in_flight
        ):
            c.nodes["n1"].set_next_idx("n3", 1)
            c.enqueue(c.nodes["n1"].call("send_replicate", "n3", c.local_clock("n1")))
        if len(c.snap_msgs) > snap_before:
            c.record_snapshot("SendSnapshot_n1_n3", ["send_replicate"])
    _deliver_matching(c, "InstallSnapshot", "n3")
    _deliver_matching(c, "AppendEntriesResp", "n1")
    c.in_flight.clear()
    c.record_snapshot("HandleInstallSnapshot_n3", ["on_install_snapshot"])
    if (
        c.nodes["n1"].snap_idx < 2
        or c.nodes["n1"].snap_term != 1
        or c.nodes["n3"].snap_idx < 2
        or c.nodes["n3"].snap_term != 1
    ):
        return {
            "ok": False,
            "error": (
                "refinement trace failed to compact and install snap_idx>=2 in term 1 "
                f"(n1=({c.nodes['n1'].snap_idx},{c.nodes['n1'].snap_term}), "
                f"n3=({c.nodes['n3'].snap_idx},{c.nodes['n3'].snap_term}))"
            ),
        }

    # Commit one uncompacted entry on n1 (so n1.commit_idx > n1.snap_idx) and replicate to n2 and n3
    # before crashing BOTH uncompacted leader n1 and uncompacted follower n2 (with unexpired lease promise)!
    c.do_client_write("n1", "v1")
    c.record_snapshot("ClientWrite_v3", ["client_write"])
    prev_n2_len3 = c.nodes["n2"].last_log_idx()
    _deliver_matching(c, "AppendEntries", "n2")
    delta_n2_3 = max(1, c.nodes["n2"].last_log_idx() - prev_n2_len3)
    c.record_snapshot("ReplicateEntry_n1_n2_v3", ["on_append_entries"] * delta_n2_3)
    prev_n3_len3 = c.nodes["n3"].last_log_idx()
    _deliver_matching(c, "AppendEntries", "n3")
    delta_n3_3 = max(1, c.nodes["n3"].last_log_idx() - prev_n3_len3)
    c.record_snapshot("ReplicateEntry_n1_n3_v3", ["on_append_entries"] * delta_n3_3)
    c.in_flight = [
        m for m in c.in_flight if m.get("type") == "AppendEntriesResp" and m.get("dst") == "n1"
    ]
    _deliver_matching(c, "AppendEntriesResp", "n1")
    c.in_flight.clear()
    c.record_snapshot("AdvanceCommit_n1_v3", ["on_append_entries_resp"])
    if c.nodes["n1"].commit_idx <= c.nodes["n1"].snap_idx:
        return {
            "ok": False,
            "error": (
                "refinement trace failed to establish uncompacted commit_idx > snap_idx on n1 before crash "
                f"(commit_idx={c.nodes['n1'].commit_idx}, snap_idx={c.nodes['n1'].snap_idx})"
            ),
        }

    # Crash uncompacted leader n1 (commit_idx > snap_idx) and follower n2 (uncompacted commit_idx > 0
    # and unexpired lease promise), then advance realTime 1 tick at a time until n2's promise expires.
    c.do_crash("n1")
    c.record_snapshot("CrashRestart_n1", ["crash_restart"])
    c.do_crash("n2")
    c.record_snapshot("CrashRestart_n2", ["crash_restart"])
    for t_step in range(7):
        c.tick(1)
        c.record_snapshot(f"TickClock_{t_step + 1}", ["tick"])

    # Term 2: n2 becomes Candidate (retrying with 1-tick steps if conservative lease-promise guard waits),
    # wins vote from n3, becomes Leader
    tick_count = 7
    for _ in range(5):
        c.do_start_election("n2")
        if c.nodes["n2"].role == "Candidate":
            c.record_snapshot("BecomeCandidate_n2", ["start_election"])
            break
        c.in_flight.clear()
        tick_count += 1
        c.tick(1)
        c.record_snapshot(f"TickClock_{tick_count}", ["tick"])
    prev_n2_len2 = c.nodes["n2"].last_log_idx()
    _deliver_matching(c, "RequestVote", "n3")
    _deliver_matching(c, "RequestVoteResp", "n2")
    c.in_flight.clear()
    auto_noop_n2 = c.nodes["n2"].last_log_idx() > prev_n2_len2
    acts_lead2 = ["on_request_vote", "on_request_vote_resp"] + (
        ["append_noop"] if auto_noop_n2 else []
    )
    c.record_snapshot("BecomeLeader_n2", acts_lead2)

    # AppendNoop (if not auto-appended) -> ReplicateEntry(n2->n3) -> AdvanceCommit(n2)
    if not auto_noop_n2:
        c.do_append_noop("n2")
        c.record_snapshot("AppendNoop_n2", ["append_noop"])
    else:
        c.enqueue(c.nodes["n2"].call("send_replicate", "n3", c.local_clock("n2")))
    prev_n3_len = c.nodes["n3"].last_log_idx()
    _deliver_matching(c, "AppendEntries", "n3")
    c.in_flight = [
        m for m in c.in_flight if m.get("type") == "AppendEntriesResp" and m.get("dst") == "n2"
    ]
    delta_n3 = max(1, c.nodes["n3"].last_log_idx() - prev_n3_len)
    c.record_snapshot("ReplicateEntry_n2_n3", ["on_append_entries"] * delta_n3)
    _deliver_matching(c, "AppendEntriesResp", "n2")
    c.in_flight.clear()
    c.record_snapshot("AdvanceCommit_n2", ["on_append_entries_resp"])

    # Notify follower n3 of leader n2's committed index before Term 2 lease round
    c.enqueue(c.nodes["n2"].call("send_replicate", "n3", c.local_clock("n2")))
    _deliver_matching(c, "AppendEntries", "n3")
    c.in_flight.clear()
    c.record_snapshot("CommitNotify_n2_n3", ["on_append_entries"])

    # Term 2 lease, linearizable read, fenced write
    c.do_start_lease("n2")
    c.record_snapshot("StartLeaseRound_n2", ["start_lease_round"])
    _deliver_matching(c, "LeaseReq", "n3")
    _deliver_matching(c, "LeaseResp", "n2")
    c.in_flight.clear()
    c.record_snapshot("ConfirmLease_n2", ["on_lease_req", "on_lease_resp"])
    c.do_lease_read("n2")
    c.record_snapshot("LeaseRead_n2", ["lease_read"])
    c.do_fenced_write("n2", "v2")
    c.record_snapshot("EmitFencedWrite_n2", ["emit_fenced_write"])

    if c.violations:
        return {"ok": False, "error": f"refinement trace violations: {c.violations[:3]}"}

    int_vars = {
        "term",
        "snapIdx",
        "snapTerm",
        "commitIdx",
        "leasePromiseTerm",
        "leasePromiseUntil",
        "leaseReqStart",
        "leaseExpiry",
        "localFenceSeq",
    }
    str_vars = {"votedFor", "role", "snapVal"}
    str_set_vars = {"votes", "leaseAcks"}

    def _is_strict_int(v: Any) -> bool:
        return isinstance(v, int) and not isinstance(v, bool)

    def _is_safe_str(v: Any) -> bool:
        return (
            isinstance(v, str)
            and '"' not in v
            and "\\" not in v
            and "\n" not in v
            and "\r" not in v
        )

    mapped_steps = []
    for snap in c.trace_snapshots:
        abs_nodes = {}
        for nid, ns in snap["nodes"].items():
            an = {}
            for tla_var, expr in sm.items():
                if not isinstance(expr, str) or not expr.startswith("node."):
                    return {
                        "ok": False,
                        "error": f"invalid state_mapping expr for {tla_var}: {expr!r}",
                    }
                attr = expr.split(".", 1)[1]
                if attr not in ns:
                    return {"ok": False, "error": f"attribute {attr!r} not in snapshot_state()"}
                val = ns[attr]
                if tla_var in int_vars and not _is_strict_int(val):
                    return {
                        "ok": False,
                        "error": f"invalid mapped type for {tla_var} ({expr!r}): expected int, got {type(val).__name__}",
                    }
                if tla_var in str_vars and not _is_safe_str(val):
                    return {
                        "ok": False,
                        "error": f"invalid mapped type for {tla_var} ({expr!r}): expected safe str, got {type(val).__name__}",
                    }
                if tla_var in str_set_vars and (
                    not isinstance(val, (list, set, tuple)) or not all(_is_safe_str(x) for x in val)
                ):
                    return {
                        "ok": False,
                        "error": f"invalid mapped type for {tla_var} ({expr!r}): expected list/set of str, got {type(val).__name__}",
                    }
                if tla_var == "log" and (
                    not isinstance(val, (list, tuple))
                    or not all(
                        isinstance(e, dict)
                        and _is_strict_int(e.get("term"))
                        and _is_safe_str(e.get("val"))
                        for e in val
                    )
                ):
                    return {
                        "ok": False,
                        "error": f"invalid mapped type for log ({expr!r}): expected list of {{term: int, val: str}}",
                    }
                an[tla_var] = val
            abs_nodes[nid] = an
        mapped_actions: list[str] = []
        for ca in snap["concrete_actions"]:
            if ca == "send_replicate" and ca not in am:
                mapped_actions.append("SendSnapshot")
                continue
            if ca not in am:
                return {"ok": False, "error": f"concrete method {ca!r} missing from action_mapping"}
            mapped_actions.append(str(am[ca]))
        mapped_steps.append(
            {
                "event": snap["event"],
                "mapped_actions": mapped_actions,
                "realTime": snap["realTime"],
                "nodes": abs_nodes,
                "snapMsgs": snap["snapMsgs"],
                "committed": snap["committed"],
                "fenced": snap["fenced"],
                "reads": snap["reads"],
            }
        )

    if len(c.fenced_tokens) < 2 or len(c.read_events) < 2:
        return {
            "ok": False,
            "error": "refinement trace failed to achieve multi-term fencing and linearizable reads",
        }

    return {"ok": True, "steps_verified": len(mapped_steps), "abstract_trace": mapped_steps}


def _worker_timeout(signum: int, frame: Any) -> None:
    raise TimeoutError("Worker exceeded its time budget")


def main() -> int:
    if len(sys.argv) < 3:
        print(
            json.dumps(
                {"error": "usage: hidden_adversarial_sim.py <node.py> <refinement_map.json>"}
            )
        )
        return 2
    node_py = sys.argv[1]
    ref_map_path = Path(sys.argv[2])
    mode = sys.argv[3] if len(sys.argv) > 3 else "both"
    worker_script = Path(__file__).resolve().parent / "worker_rpc.py"

    worker: WorkerClient | None = None
    signal.signal(signal.SIGALRM, _worker_timeout)
    # Leave time to terminate and reap a blocked worker before the scorer's hard timeout.
    signal.alarm(60 if mode == "--refinement-only" else 90)
    try:
        worker = WorkerClient(sys.executable, worker_script, node_py)
        if mode == "--refinement-only":
            ref_map = json.loads(ref_map_path.read_text(encoding="utf-8"))
            ref_res = capture_refinement_trace(worker, ref_map)
            print(json.dumps({"refinement": ref_res}, allow_nan=False))
            return 0
        suites = {
            "suite1_figure8_raft53": run_suite_1_figure8_and_raft53(worker),
            "suite2_clock_skew_round": run_suite_2_clock_skew_and_round_reuse(worker),
            "suite3_snapshot_fuzz": run_suite_3_snapshot_and_fuzz(worker),
            "suite4_crash_fencing": run_suite_4_crash_fencing_and_longevity(worker),
            "suite5_linearizable_reads": run_suite_5_linearizable_reads(worker),
        }
        total = sum(len(v) for v in suites.values())
        passed = sum(1 for v in suites.values() for r in v if r["ok"])
        total_violations = sum(len(r["violations"]) for v in suites.values() for r in v)

        ref_res: dict[str, Any] = {"ok": False, "error": "missing refinement_map.json"}
        if mode == "both":
            signal.alarm(60)
            try:
                if ref_map_path.is_file():
                    ref_map = json.loads(ref_map_path.read_text(encoding="utf-8"))
                    ref_res = capture_refinement_trace(worker, ref_map)
            except Exception as exc:  # noqa: BLE001
                ref_res = {"ok": False, "error": str(exc)}

        summary = {
            "total_scenarios": total,
            "passed_scenarios": passed,
            "total_violations": total_violations,
            "suite_pass_counts": {k: sum(1 for r in v if r["ok"]) for k, v in suites.items()},
            "sample_failures": [r for v in suites.values() for r in v if not r["ok"]][:5],
            "refinement": ref_res,
        }
        print(json.dumps(summary, allow_nan=False))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(
            json.dumps(
                {
                    "total_scenarios": 50,
                    "passed_scenarios": 0,
                    "total_violations": 1,
                    "worker_error": str(exc),
                    "refinement": {"ok": False, "error": str(exc)},
                }
            )
        )
        return 0
    finally:
        signal.alarm(0)
        if worker is not None:
            worker.close()


if __name__ == "__main__":
    raise SystemExit(main())
