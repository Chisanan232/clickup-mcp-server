"""
ClickUp webhook ingress endpoints.

Design:
- Exposes FastAPI routes under prefix `/webhook` for receiving ClickUp webhooks.
- Validates payloads with Pydantic DTOs and normalizes to `ClickUpWebhookEvent`.
- Dispatches events to an `EventSink` abstraction selected by `QUEUE_BACKEND` env var:
  - `local` (default): direct in-process dispatch via handler registry
  - others: enqueues to MQ via `QueueEventSink` for async processing

Usage (curl):
    curl -X POST http://localhost:8000/webhook/clickup \
      -H 'Content-Type: application/json' \
      -H "X-Signature: <hex HMAC-SHA256 of the body>" \
      -d '{"event":"taskUpdated","task_id":"task_123","history_items":[]}'

Security:
- Every request must carry an `X-Signature` header: the hex HMAC-SHA256 digest of the raw
  request body keyed with `CLICKUP_WEBHOOK_SECRET`. Missing/invalid signature -> 401.
- With no secret configured the endpoint fails closed (503) unless the explicit development
  switch `CLICKUP_WEBHOOK_ALLOW_INSECURE_DEV=true` is set.

Environment:
- `QUEUE_BACKEND`: "local" (default) for direct dispatch, otherwise selects MQ backend
- `CLICKUP_WEBHOOK_SECRET`: webhook signing secret
- `CLICKUP_WEBHOOK_ALLOW_INSECURE_DEV`: development-only bypass when no secret is set
"""

import hashlib
import hmac
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from clickup_mcp.config import get_settings

from .models import ClickUpWebhookEvent
from .models.dto import ClickUpWebhookRequest
from .sink import get_event_sink

router = APIRouter(tags=["webhooks"], prefix="/webhook")


def _verify_signature(raw_body: bytes, signature: str | None) -> None:
    """Raise HTTPException unless the request is authentic (computed over the raw bytes)."""
    settings = get_settings()
    secret = settings.clickup_webhook_secret
    if secret is None or not secret.get_secret_value():
        if settings.clickup_webhook_allow_insecure_dev:
            return
        raise HTTPException(status_code=503, detail="Webhook secret is not configured; refusing events")
    expected = hmac.new(secret.get_secret_value().encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected.encode("utf-8"), signature.strip().lower().encode("utf-8")):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")


@router.post("/clickup")
async def clickup_webhook(request: Request):
    """
    Ingest a ClickUp webhook event and route it to the event sink.

    Flow:
    - Verify `X-Signature` (HMAC-SHA256 of the raw body) before parsing anything
    - Validate request body into `ClickUpWebhookRequest` (Pydantic)
    - Build normalized `ClickUpWebhookEvent` with headers and timestamp
    - Resolve sink via `get_event_sink()` and forward for handling

    Args:
        request: FastAPI request (raw body for signature check, headers)

    Returns:
        JSON object `{ "ok": true }` on acceptance

    Examples:
        # Python - unit test style
        from fastapi.testclient import TestClient
        from clickup_mcp.web_server.app import WebServerFactory

        app = WebServerFactory.create()
        client = TestClient(app)
        body = b'{"event":"taskUpdated","task_id":"t1"}'
        sig = hmac.new(b"<secret>", body, hashlib.sha256).hexdigest()
        resp = client.post('/webhook/clickup', content=body, headers={"X-Signature": sig})
        assert resp.status_code == 200 and resp.json()["ok"] is True
    """
    raw_body = await request.body()
    _verify_signature(raw_body, request.headers.get("X-Signature"))
    try:
        dto = ClickUpWebhookRequest.model_validate_json(raw_body)
    except ValidationError as exc:
        raise HTTPException(
            status_code=422, detail=exc.errors(include_url=False, include_context=False, include_input=False)
        ) from exc
    headers = dict(request.headers)

    # Construct domain event from validated DTO
    body = dto.model_dump(mode="python")
    event = ClickUpWebhookEvent(
        type=dto.event,
        body=body,
        raw=body,
        headers=headers,
        received_at=datetime.utcnow(),
        delivery_id=headers.get("X-Request-Id"),
    )

    sink = get_event_sink()
    await sink.handle(event)

    return {"ok": True}
