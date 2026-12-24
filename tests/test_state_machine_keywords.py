"""The state-machine keywords the library's catalogue names exist and work."""
import time

import pytest

from rf_theia import TheiaTestLibrary as mod
from rf_theia.runtime.event_bus import EventBus
from rf_theia.runtime.flow_engine import Flow, FlowEngine, RuntimeContext, State, Transition


class Waits(Flow):
    initial = "Idle"

    def build(self):
        self.states["Idle"] = State(name="Idle", transitions=[
            Transition(target="Done", event_name="go")])
        self.states["Done"] = State(name="Done", final=True)


@pytest.fixture
def lib(monkeypatch):
    monkeypatch.setitem(mod.FLOW_REGISTRY, "Waits", Waits)
    one = mod.TheiaTestLibrary()
    one._ctx = RuntimeContext(EventBus(), rig=None)
    one._flow_engine = FlowEngine(one._ctx)
    monkeypatch.setattr(one, "_require_runtime", lambda: None)
    yield one
    one._flow_engine.stop_all()


def test_every_keyword_of_the_catalogue_exists():
    import re
    names = re.findall(r"^  - ``([^`]+)``", mod.__doc__, re.M)
    have = {getattr(getattr(mod.TheiaTestLibrary, a), "robot_name", None)
            for a in dir(mod.TheiaTestLibrary)}
    assert names and [n for n in names if n not in have] == []


def test_a_stopped_flow_reacts_no_more_and_can_start_again(lib):
    lib.start_state_machine("Waits")
    flow = lib._flow_engine.get("Waits")
    lib.stop_state_machine("Waits")
    lib.emit_event("go")
    time.sleep(0.1)
    assert flow.current != "Done"
    lib.start_state_machine("Waits")


def test_stopping_a_flow_that_does_not_run_says_so(lib):
    with pytest.raises(KeyError, match="Waits"):
        lib.stop_state_machine("Waits")
