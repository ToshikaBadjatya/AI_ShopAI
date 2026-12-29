"""The plan endpoints as an event stream, and the steps every response shares."""

import asyncio
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from shopai.api import app as api
from shopai.api.app import app
from shopai.memory import memory
from shopai.runs import runs

client = TestClient(app)
STREAM = {"Accept": "text/event-stream"}
ALLOWED = {"allowed": True, "rejection": "", "message": "", "findings": {}}
PLAN = {
    "recommendations": [{"outfit_name": "Look 1", "products": []}],
    "summary": "", "raw": "", "run_id": "run-s", "clarity": {"tier": "high"},
}
QUESTION = {
    "recommendations": [], "summary": "What's the occasion?", "raw": "",
    "run_id": "run-s", "clarity": {"tier": "low"},
}


@pytest.fixture(autouse=True)
def _inline_runs():
    runs.clear()
    memory.scenario.delete("run-s")
    with patch("shopai.api.app._spawn", side_effect=lambda job: job()), \
         patch("shopai.api.app.ensure_tool_catalog"):
        yield
    runs.clear()
    memory.scenario.delete("run-s")


def _events(response):
    """Parse an SSE body into [(id, event, data)]. Comment lines are skipped."""
    parsed = []
    for block in response.text.split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":")
        )
        if "event" in fields:
            parsed.append((int(fields["id"]), fields["event"], json.loads(fields["data"])))
    return parsed


def _post(prompt="a wedding dress", headers=None, **body):
    return client.post(
        "/outfit/plan/regular",
        json={"prompt": prompt, "runId": "run-s", "userToken": "", **body},
        headers=headers or {},
    )


def _run_with(result, register_steps=False, raises=None):
    """Patch Shopai so the job produces `result`, optionally with a designed ledger."""
    def fake(*args, **kwargs):
        if raises:
            raise raises
        if register_steps:
            memory.scenario.register("run-s", "plan", "planning_agent", ["suggest"])
            memory.scenario.register("run-s", "recommend", "recommendation_agent", ["find"],
                                     depends_on=["plan"])
            memory.scenario.complete("run-s", "plan", "ok")
            kwargs["on_step"]()
        return result

    shopai = patch("shopai.api.app.Shopai")
    mock = shopai.start()
    mock.return_value.run_validation.return_value = ALLOWED
    mock.return_value.run_master_recommendation.side_effect = fake
    return shopai


# ------------------------------------------------------------- the stream

def test_the_plan_post_answers_as_an_event_stream_when_asked():
    patcher = _run_with(PLAN)
    try:
        response = _post(headers=STREAM)
    finally:
        patcher.stop()
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _events(response)
    assert events[0][1] == "status" and events[0][2]["runId"] == "run-s"
    assert [e[1] for e in events][-2:] == ["plan", "done"]
    assert events[-2][2]["kind"] == "plan"
    assert events[-1][2] == {"state": "succeeded", "runId": "run-s"}


def test_the_occasional_endpoint_streams_too():
    patcher = _run_with(PLAN)
    try:
        response = client.post("/outfit/plan/occasional",
                               json={"prompt": "a wedding dress", "runId": "run-s"}, headers=STREAM)
    finally:
        patcher.stop()
    assert response.headers["content-type"].startswith("text/event-stream")


def test_without_the_accept_header_the_post_still_returns_json():
    patcher = _run_with(PLAN)
    try:
        response = _post()
    finally:
        patcher.stop()
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["kind"] == "status"
    assert client.get("/outfit/plan/run-s/status").json()["kind"] == "plan"


def test_a_guardrail_rejection_arrives_as_an_error_then_done():
    with patch("shopai.api.app.Shopai") as shopai:
        shopai.return_value.run_validation.return_value = {
            "allowed": False, "rejection": "out_of_scope", "message": "I only plan outfits.",
            "findings": {},
        }
        response = _post("what is the capital of France", headers=STREAM)
    events = _events(response)
    assert [e[1] for e in events] == ["error", "done"]
    assert events[0][2]["message"] == "I only plan outfits."


def test_a_clarifying_question_arrives_as_a_question_event():
    patcher = _run_with(QUESTION)
    try:
        events = _events(_post("help me with my style", headers=STREAM))
    finally:
        patcher.stop()
    assert "question" in [e[1] for e in events]
    assert [e for e in events if e[1] == "question"][0][2]["message"] == "What's the occasion?"


def test_a_failed_run_arrives_as_an_error_then_done_failed():
    patcher = _run_with(None, raises=RuntimeError("gateway down"))
    try:
        events = _events(_post(headers=STREAM))
    finally:
        patcher.stop()
    assert [e[1] for e in events][-2:] == ["error", "done"]
    assert events[-1][2]["state"] == "failed"


def test_a_busy_run_answers_with_an_error_event_not_a_second_run():
    runs.start("run-s", "working")
    patcher = _run_with(PLAN)
    try:
        events = _events(_post(headers=STREAM))
    finally:
        patcher.stop()
    assert [e[1] for e in events] == ["error", "done"]
    assert events[0][2]["errorKind"] == "busy"


# --------------------------------------------------------------- reconnect

def test_reconnecting_with_last_event_id_replays_only_later_events():
    patcher = _run_with(PLAN)
    try:
        first = _events(_post(headers=STREAM))
    finally:
        patcher.stop()
    cut = first[0][0]
    again = client.get("/outfit/plan/run-s/events", headers={"Last-Event-ID": str(cut)})
    replayed = _events(again)
    assert [e[0] for e in replayed] == [e[0] for e in first if e[0] > cut]


def test_events_for_an_unknown_run_are_404():
    assert client.get("/outfit/plan/ghost/events").status_code == 404


def test_a_client_disconnect_ends_the_stream_but_not_the_run():
    runs.start("run-d", "working")

    class Gone:
        async def is_disconnected(self):
            return True

    async def drain():
        return [chunk async for chunk in api._event_stream("run-d", 0, Gone(), heartbeat=0.05)]

    asyncio.run(drain())
    assert runs.is_running("run-d") and not runs.is_cancelled("run-d")


def test_an_idle_stream_sends_a_heartbeat_comment():
    runs.start("run-h", "working")

    class Watching:
        def __init__(self):
            self.calls = 0

        async def is_disconnected(self):
            self.calls += 1
            return self.calls > 3

    async def drain():
        return [chunk async for chunk in api._event_stream("run-h", 0, Watching(), heartbeat=0.05)]

    chunks = asyncio.run(drain())
    assert any(c.startswith(": keep-alive") for c in chunks)


def test_stop_ends_the_stream_with_done_cancelled():
    from shopai.runs import RunCancelled
    patcher = _run_with(None, raises=RunCancelled())
    try:
        events = _events(_post(headers=STREAM))
    finally:
        patcher.stop()
    assert events[-1][1] == "done" and events[-1][2]["state"] == "cancelled"


# --------------------------------------------------------------- the steps

def test_ledger_statuses_map_to_the_statuses_the_app_shows():
    for step_id, agent in (("a", "planning_agent"), ("b", "recommendation_agent"),
                           ("c", "review_recommendation_agent"), ("d", "marketplace_agent"),
                           ("e", "visualize_agent")):
        memory.scenario.register("run-s", step_id, agent, ["x"])
    memory.scenario.start("run-s", "a")
    memory.scenario.complete("run-s", "b", "ok")
    memory.scenario.reject("run-s", "c", "bad")
    memory.scenario.skip("run-s", "d", "dep failed")
    steps = {s["step"]: s["status"] for s in api._steps("run-s")}
    assert steps == {"a": "in_progress", "b": "completed", "c": "in_progress",
                     "d": "skipped", "e": "pending"}
    for _ in range(3):
        memory.scenario.reject("run-s", "c", "still bad")
    assert {s["step"]: s["status"] for s in api._steps("run-s")}["c"] == "failed"


def test_steps_keep_the_order_they_were_registered_in():
    memory.scenario.register("run-s", "plan", "planning_agent", ["x"])
    memory.scenario.register("run-s", "recommend", "recommendation_agent", ["x"])
    assert [s["step"] for s in api._steps("run-s")] == ["plan", "recommend"]


def test_there_are_no_steps_before_a_design_exists():
    assert api._steps("run-s") == []


def test_the_status_poll_carries_the_steps_and_the_old_ledger_counts():
    memory.scenario.register("run-s", "plan", "planning_agent", ["x"])
    runs.start("run-s", "Planning your looks...")
    body = client.get("/outfit/plan/run-s/status").json()
    assert body["steps"] == [{"step": "plan", "status": "pending"}]
    assert "ledger" in body


def test_the_final_plan_carries_the_steps():
    patcher = _run_with(PLAN, register_steps=True)
    try:
        _post()
    finally:
        patcher.stop()
    body = client.get("/outfit/plan/run-s/status").json()
    assert [s["step"] for s in body["steps"]] == ["plan", "recommend"]
    assert body["steps"][0]["status"] == "completed"


def test_a_step_event_carries_the_whole_list():
    patcher = _run_with(PLAN, register_steps=True)
    try:
        events = _events(_post(headers=STREAM))
    finally:
        patcher.stop()
    step_events = [e for e in events if e[1] == "step"]
    assert step_events and [s["step"] for s in step_events[-1][2]["steps"]] == ["plan", "recommend"]


def test_a_question_has_no_steps():
    patcher = _run_with(QUESTION)
    try:
        _post("help me with my style")
    finally:
        patcher.stop()
    assert client.get("/outfit/plan/run-s/status").json()["steps"] == []
