import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from shopai.api.app import app as shopai_app
from shopai.api.request_logging import RequestLoggingMiddleware, logger


class _Body(BaseModel):
    prompt: str
    userToken: str = ""


def _app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(RequestLoggingMiddleware)

    @app.post("/echo/{run_id}")
    async def echo(run_id: str, body: _Body) -> dict:
        return {"runId": run_id, "prompt": body.prompt, "token": body.userToken}

    @app.get("/boom")
    async def boom() -> dict:
        raise RuntimeError("nope")

    return app


class _Lines(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@pytest.fixture
def log():
    handler = _Lines()
    logger.addHandler(handler)
    yield handler
    logger.removeHandler(handler)


client = TestClient(_app())


def test_logs_the_method_path_params_body_status_and_time(log):
    client.post("/echo/run-7?lang=en", json={"prompt": "a navy suit"})

    arrived, done = log.lines
    assert "POST /echo/run-7" in arrived
    assert "run-7" in done
    assert '"lang": "en"' in done
    assert "a navy suit" in done
    assert "200" in done
    assert "ms" in done


def test_secrets_are_masked_in_the_log_but_reach_the_endpoint(log):
    response = client.post(
        "/echo/r?access_token=query-secret",
        json={"prompt": "hi", "userToken": "body-secret"},
    )

    assert response.json()["token"] == "body-secret"
    assert "body-secret" not in log.text
    assert "query-secret" not in log.text
    assert "***" in log.text


def test_a_body_that_is_not_json_is_not_echoed(log):
    client.post("/echo/r", content=b"userToken=leaky-secret")

    assert "leaky-secret" not in log.text
    assert "422" in log.text


def test_a_long_value_is_cut_short(log):
    client.post("/echo/r", json={"prompt": "x" * 10_000})

    assert len(log.lines[-1]) < 3_000


def test_a_crashing_endpoint_is_still_logged(log):
    with pytest.raises(RuntimeError):
        client.get("/boom")

    assert "500" in log.lines[-1]


def test_the_shopai_server_has_the_middleware(log):
    TestClient(shopai_app).get("/outfit/plan/missing/status")

    assert "GET /outfit/plan/missing/status" in log.text
    assert "404" in log.text
