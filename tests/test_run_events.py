"""A run's event log: what the stream reads, and how it waits for more."""

import threading
import time

from shopai.runs import EVENT_LIMIT, RunRegistry


def _registry():
    registry = RunRegistry()
    registry.start("r1", "Getting started...")
    return registry


def test_a_new_run_starts_its_log_with_a_status_event_carrying_the_run_id():
    events = _registry().events_since("r1")
    assert [e[1] for e in events] == ["status"]
    assert events[0][2]["runId"] == "r1"
    assert events[0][2]["message"] == "Getting started..."


def test_events_get_increasing_ids_and_events_since_returns_only_later_ones():
    registry = _registry()
    first = registry.emit("r1", "step", {"steps": []})
    second = registry.emit("r1", "step", {"steps": [{"step": "plan", "status": "running"}]})
    assert second > first
    assert [e[0] for e in registry.events_since("r1", first)] == [second]


def test_an_unknown_run_has_no_events():
    registry = RunRegistry()
    assert registry.events_since("ghost") is None
    assert registry.emit("ghost", "status", {}) is None


def test_the_log_keeps_only_the_latest_events():
    registry = _registry()
    for i in range(EVENT_LIMIT + 50):
        registry.emit("r1", "step", {"i": i})
    events = registry.events_since("r1")
    assert len(events) == EVENT_LIMIT
    assert events[-1][2]["i"] == EVENT_LIMIT + 49


def test_a_progress_line_is_a_status_event_with_the_step_number():
    registry = _registry()
    registry.progress("r1", "Planning your looks...")
    event = registry.events_since("r1")[-1]
    assert event[1] == "status"
    assert event[2]["message"] == "Planning your looks..." and event[2]["step"] == 1


def test_a_repeated_progress_line_is_not_a_new_event():
    registry = _registry()
    registry.progress("r1", "Planning your looks...")
    count = len(registry.events_since("r1"))
    registry.progress("r1", "Planning your looks...")
    assert len(registry.events_since("r1")) == count


def test_finishing_a_run_emits_done_once_with_how_it_ended():
    registry = _registry()
    registry.finish("r1", "succeeded", {"kind": "plan"})
    registry.finish("r1", "failed", {"kind": "error"})
    done = [e for e in registry.events_since("r1") if e[1] == "done"]
    assert len(done) == 1
    assert done[0][2] == {"state": "succeeded", "runId": "r1"}


def test_waiting_returns_as_soon_as_an_event_is_emitted():
    registry = _registry()
    last = registry.events_since("r1")[-1][0]
    threading.Timer(0.05, lambda: registry.emit("r1", "step", {"steps": []})).start()
    started = time.monotonic()
    events = registry.wait_for_events("r1", last, timeout=5)
    assert [e[1] for e in events] == ["step"]
    assert time.monotonic() - started < 2


def test_waiting_with_nothing_new_returns_empty_after_the_timeout():
    registry = _registry()
    last = registry.events_since("r1")[-1][0]
    assert registry.wait_for_events("r1", last, timeout=0.05) == []


def test_waiting_on_an_unknown_run_returns_none():
    assert RunRegistry().wait_for_events("ghost", 0, timeout=0.05) is None


def test_a_finished_run_returns_at_once_instead_of_waiting():
    registry = _registry()
    registry.finish("r1", "succeeded", None)
    last = registry.events_since("r1")[-1][0]
    started = time.monotonic()
    assert registry.wait_for_events("r1", last, timeout=5) == []
    assert time.monotonic() - started < 2
