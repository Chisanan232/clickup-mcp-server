import hashlib
import hmac
from collections.abc import Callable, Iterator

import pytest

from clickup_mcp.config import get_settings

WEBHOOK_TEST_SECRET = "test-webhook-secret-not-real"


def sign_body(body: bytes, secret: str = WEBHOOK_TEST_SECRET) -> str:
    """Hex HMAC-SHA256 of the raw bytes, as ClickUp sends in X-Signature."""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


@pytest.fixture(autouse=True)
def webhook_secret(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setenv("CLICKUP_WEBHOOK_SECRET", WEBHOOK_TEST_SECRET)
    monkeypatch.delenv("CLICKUP_WEBHOOK_ALLOW_INSECURE_DEV", raising=False)
    get_settings.cache_clear()
    yield WEBHOOK_TEST_SECRET
    get_settings.cache_clear()


@pytest.fixture
def sign() -> Callable[[bytes], str]:
    return sign_body
