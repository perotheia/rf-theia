"""HybridAutomata — drive + observe ANY gen_statem FC standalone.

A gen_statem FC (MyFsm, SmDaemon, …) is a hybrid automaton: discrete states
with event- and timeout-driven transitions, each carrying FSM `data` (OTP
`{State, Data}`). This adapter tests one such FC end-to-end, parameterized by
the FC's node names + `.art`, so the SAME machinery drives my_fsm AND sm:

  - INJECT events at the gate via artheia.probe (ordered casts over one
    connection) — the statem node takes no wire messages; its gate (a receiver)
    post_event()s each event into the FSM in-process.
  - OBSERVE the STATEM trace via artheia.observer (TIPC firehose) — each
    committed transition lands on an EventBus as a `statem_transition` event
    carrying from/to state + the decoded FSM data.

The TheiaTestLibrary's `* Statem *` keywords are thin wrappers over this; the
adapter holds all the logic + state so the keyword surface stays declarative.

Boundary: this is the SINGLE rf-theia module that imports artheia (probe +
observer, both stable contracts) for statem testing — it composes the already-
quarantined runtime/probe_adapter + runtime/statem_observer. artheia.model /
.generators stay banned.
"""
from __future__ import annotations

import socket
import sys
import time
from pathlib import Path
from typing import Optional

# adapters[0] rf_theia[1] testing[2] theia[3].
_WS = Path(__file__).resolve().parents[3]
for _p in (str(_WS / "testing"), str(_WS / "artheia"), str(_WS / "tools" / "tdb")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rf_theia.runtime.event_bus import EventBus              # noqa: E402
from rf_theia.runtime.statem_observer import StatemObserver  # noqa: E402
from rf_theia.runtime.probe_adapter import ProbeAdapter      # noqa: E402

TK_STATEM = 5


def _seconds(spec) -> float:
    s = str(spec).strip().lower()
    if s.endswith("ms"):
        return float(s[:-2]) / 1000.0
    if s.endswith("s"):
        return float(s[:-1])
    return float(s)


class HybridAutomata:
    """Drives + observes one gen_statem FC. One instance per FC under test.

    Construction parameters identify the FC; nothing is hardcoded so the same
    adapter serves my_fsm, sm, and any future statem FC:

      node    — the statem node's kNodeName (trace src + push target), e.g.
                "my_fsm" / "sm_daemon".
      gate    — the receiver node events are cast at, e.g. "MyFsmGate" /
                "SmGate".
      tester  — a sender node (in the FC's .art, not deployed) the probe binds
                as the cast SOURCE, e.g. "MyFsmTester" / "SmTester".
      art     — the FC `.art` (canonical system/ path) carrying gate + tester +
                the event messages.
    ATTACH model: the adapter drives an FC on a RUNNING rig — it never owns
    the supervisor. Start the rig first (`theia start`; one rig per host
    serves every tester — see docs/runtime.md §10). The pre-2026-07 version
    staged + spawned its own supervisor via the retired apps/stage_local.sh;
    that path died with the demo/ retirement and was removed.
    """

    def __init__(self, *, node: str, gate: str, tester: str,
                 art: str | Path) -> None:
        self.node = node
        self.gate = gate
        self.tester = tester
        self.art = str(_WS / art) if not str(art).startswith("/") else str(art)
        self._bus = EventBus()
        self._obs: Optional[StatemObserver] = None
        self._probe: Optional[ProbeAdapter] = None
        self._wait_anchor = 0.0
        self._last: Optional[dict] = None

    # ----- lifecycle --------------------------------------------------

    def start(self, timeout: float = 12.0) -> None:
        """Attach to the running rig: verify the supervisor + the FC's gate
        are up (TIPC), enable STATEM trace on the node, then attach the
        observer + probe. After this the FSM is observable + drivable."""
        try:
            socket.socket(socket.AF_TIPC, socket.SOCK_SEQPACKET).close()
        except OSError as e:
            raise AssertionError(f"AF_TIPC unavailable ({e}); modprobe tipc")

        # pg/trace/probe all need the supervisor — same doctrine as pg_join:
        # one live rig per host serves every tester. Fail with the fix.
        if not self._tipc_connectable(0x80020001, 0, total_timeout_ms=1500):
            raise AssertionError(
                "no supervisor bound at TIPC 0x80020001:0 — the statem stack "
                "ATTACHES to a running rig; `theia start` one first")

        self._wait_gate_bound(timeout)
        self._enable_statem_trace(timeout=4.0)

        self._obs = StatemObserver(self._bus, node=self.node).start(timeout=4.0)
        self._probe = ProbeAdapter(
            art=Path(self.art), tester=self.tester, gate=self.gate).start()
        time.sleep(0.5)   # let the observer settle its subscribe

    def stop(self) -> None:
        """Detach probe + observer. The rig is NOT ours to stop."""
        if self._probe is not None:
            self._probe.stop(); self._probe = None
        if self._obs is not None:
            self._obs.stop(); self._obs = None

    # ----- drive / observe / assert -----------------------------------

    def emit(self, event: str, **fields) -> None:
        """Cast an event (a gate-interface data element name) at the gate.
        Anchors the wait-window so a following wait only matches transitions
        caused by THIS event."""
        if self._probe is None:
            raise AssertionError(f"emit before start() for {self.node}")
        self._wait_anchor = time.monotonic()
        self._probe.emit(event, **fields)

    def wait_for_state(self, state: str, within: str = "2s") -> dict:
        """Block until the FSM enters ``state`` (reactive, via the STATEM
        trace). Returns the transition payload (incl. decoded ``data``)."""
        timeout = _seconds(within)
        ev = self._bus.wait_for(
            "statem_transition",
            match=lambda e: e.payload.get("to_state") == state,
            timeout=timeout, since=self._wait_anchor or None)
        if ev is None:
            raise AssertionError(
                f"{self.node} did not enter {state!r} within {within} "
                f"(is STATEM trace on? is the rig's log FC up?)")
        self._last = ev.payload
        return ev.payload

    def assert_data(self, **expected) -> None:
        """Assert fields of the LAST observed transition's FSM data (OTP Data
        term). Values compared as strings (Robot args are strings)."""
        if self._last is None:
            raise AssertionError(
                f"assert_data before any wait_for_state for {self.node}")
        data = self._last.get("data") or {}
        for key, want in expected.items():
            got = data.get(key)
            if str(got) != str(want):
                raise AssertionError(
                    f"{self.node} data[{key!r}]={got!r}, expected {want!r} "
                    f"(full data: {data!r})")

    # ----- internals --------------------------------------------------

    def _wait_gate_bound(self, timeout: float) -> None:
        """Poll until the gate's TIPC name is connectable, or fail. Proves the
        FC process is up + the gate node bound — independent of how the FC
        logs. Resolves the gate address from the .art via the probe context."""
        from artheia.gen_server.probe import ArtheiaContext
        from artheia.gen_server.probe.transport import TipcClient
        ctx = ArtheiaContext(self.art, proto_root=str(_WS / "platform" / "proto"))
        g = ctx.ref(self.gate)
        deadline = time.time() + timeout
        last_err = ""
        while time.time() < deadline:
            c = TipcClient(g.tipc_type, g.tipc_instance)
            try:
                if c.connect(total_timeout_ms=300):
                    c.close()
                    return
            except Exception as e:  # noqa: BLE001
                last_err = str(e)
            finally:
                try:
                    c.close()
                except Exception:
                    pass
            time.sleep(0.2)
        raise AssertionError(
            f"gate {self.gate} (0x{g.tipc_type:08x}) not bound within "
            f"{timeout}s — is the {self.node} FC part of the running rig? "
            f"{last_err}")

    @staticmethod
    def _tipc_connectable(tipc_type: int, instance: int,
                          total_timeout_ms: int = 1000) -> bool:
        from artheia.gen_server.probe.transport import TipcClient
        c = TipcClient(tipc_type, instance)
        try:
            return bool(c.connect(total_timeout_ms=total_timeout_ms))
        except Exception:  # noqa: BLE001
            return False
        finally:
            try:
                c.close()
            except Exception:
                pass

    def _enable_statem_trace(self, timeout: float) -> None:
        from tdb_client import SupervisorClient
        sup = SupervisorClient.from_workspace(_WS)
        try:
            sup.configure_trace(target_node=self.node, enabled=True,
                                kind=TK_STATEM)
        finally:
            try:
                sup.probe.stop()
            except Exception:
                pass
        del timeout   # ack-confirmed: configure_trace round-trips the call
