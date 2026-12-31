"""Signature verification on POST /webhook/clickup, exercised over HTTP with real HMACs."""

import json
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from clickup_mcp.config import get_settings
from clickup_mcp.web_server.event.handler import get_registry
from clickup_mcp.web_server.event.models import (
    ClickUpWebhookEvent,
    ClickUpWebhookEventType,
)
from clickup_mcp.web_server.event.webhook import router

from .conftest import sign_body

BODY = b'{"event": "taskStatusUpdated", "task_id": "t1"}'


@pytest.fixture
def client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


@pytest.fixture
def calls() -> Iterator[list[ClickUpWebhookEvent]]:
    received: list[ClickUpWebhookEvent] = []

    async def handler(ev: ClickUpWebhookEvent) -> None:
        received.append(ev)

    reg = get_registry()
    reg.clear()
    reg.register(ClickUpWebhookEventType.TASK_STATUS_UPDATED, handler)
    yield received
    reg.clear()


def test_missing_signature_header_is_rejected(client: TestClient, calls: list) -> None:
    resp = client.post("/webhook/clickup", content=BODY)
    assert resp.status_code == 401
    assert calls == []


def test_wrong_signature_is_rejected(client: TestClient, calls: list) -> None:
    resp = client.post("/webhook/clickup", content=BODY, headers={"X-Signature": sign_body(BODY, "other-secret")})
    assert resp.status_code == 401
    assert calls == []


def test_tampered_body_is_rejected(client: TestClient, calls: list) -> None:
    sig = sign_body(BODY)
    tampered = BODY.replace(b"t1", b"t2")
    resp = client.post("/webhook/clickup", content=tampered, headers={"X-Signature": sig})
    assert resp.status_code == 401
    assert calls == []


def test_valid_signature_dispatches_exactly_once(client: TestClient, calls: list) -> None:
    resp = client.post("/webhook/clickup", content=BODY, headers={"X-Signature": sign_body(BODY)})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert len(calls) == 1
    assert calls[0].body["task_id"] == "t1"


def test_signature_is_over_raw_bytes_not_parsed_json(client: TestClient, calls: list) -> None:
    # Semantically identical JSON with different whitespace / key order must not reuse a signature.
    reformatted = json.dumps(json.loads(BODY), indent=2, sort_keys=True).encode()
    assert json.loads(reformatted) == json.loads(BODY) and reformatted != BODY
    resp = client.post("/webhook/clickup", content=reformatted, headers={"X-Signature": sign_body(BODY)})
    assert resp.status_code == 401
    assert calls == []
    # ...but a signature computed over those exact bytes is accepted.
    resp = client.post("/webhook/clickup", content=reformatted, headers={"X-Signature": sign_body(reformatted)})
    assert resp.status_code == 200
    assert len(calls) == 1


def test_unsigned_body_that_is_invalid_json_is_401_not_parsed(client: TestClient, calls: list) -> None:
    resp = client.post("/webhook/clickup", content=b"not json")
    assert resp.status_code == 401


def test_secret_unset_refuses_events(monkeypatch: pytest.MonkeyPatch, client: TestClient, calls: list) -> None:
    monkeypatch.delenv("CLICKUP_WEBHOOK_SECRET")
    get_settings.cache_clear()
    # Even a request "signed" with an empty key must not get through.
    resp = client.post("/webhook/clickup", content=BODY, headers={"X-Signature": sign_body(BODY, "")})
    assert resp.status_code == 503
    assert calls == []


def test_insecure_dev_switch_allows_unsigned_when_no_secret(
    monkeypatch: pytest.MonkeyPatch, client: TestClient, calls: list
) -> None:
    monkeypatch.delenv("CLICKUP_WEBHOOK_SECRET")
    monkeypatch.setenv("CLICKUP_WEBHOOK_ALLOW_INSECURE_DEV", "true")
    get_settings.cache_clear()
    resp = client.post("/webhook/clickup", content=BODY)
    assert resp.status_code == 200
    assert len(calls) == 1


def test_insecure_dev_switch_does_not_bypass_when_secret_set(
    monkeypatch: pytest.MonkeyPatch, client: TestClient, calls: list
) -> None:
    monkeypatch.setenv("CLICKUP_WEBHOOK_ALLOW_INSECURE_DEV", "true")
    get_settings.cache_clear()
    resp = client.post("/webhook/clickup", content=BODY)
    assert resp.status_code == 401
    assert calls == []
