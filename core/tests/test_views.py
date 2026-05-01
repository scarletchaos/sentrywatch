import json
from unittest.mock import patch

import pytest

from core.models import WebhookReceipt
from core.services import compute_payload_hash


@pytest.fixture
def webhook_url():
    return "/webhook/sentry/"


def _signature(raw_body: bytes, secret: str) -> str:
    import hashlib
    import hmac

    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return f"sentry-hook-signature={expected}"


@pytest.mark.django_db
def test_webhook_invalid_signature(client, webhook_url, settings):
    settings.SENTRY_WEBHOOK_SECRET = "secret"
    raw_body = b'{"action":"created","data":{"issue":{"id":"1"}}}'
    response = client.post(
        webhook_url,
        data=raw_body,
        content_type="application/json",
        HTTP_X_SENTRY_HOOK_SIGNATURE="sentry-hook-signature=bad",
        HTTP_X_SENTRY_HOOK_RESOURCE="issue",
    )
    assert response.status_code == 403


@pytest.mark.django_db
def test_webhook_duplicate_payload(client, webhook_url, settings):
    settings.SENTRY_WEBHOOK_SECRET = "secret"
    raw_body = b'{"action":"created","data":{"issue":{"id":"1"}}}'
    payload_hash = compute_payload_hash(raw_body)
    sig = _signature(raw_body, "secret")
    WebhookReceipt.objects.create(payload_hash=payload_hash, event_type="issue")

    with patch("core.views.process_sentry_issue") as mock_task:
        response = client.post(
            webhook_url,
            data=raw_body,
            content_type="application/json",
            HTTP_X_SENTRY_HOOK_SIGNATURE=sig,
            HTTP_X_SENTRY_HOOK_RESOURCE="issue",
            HTTP_X_SENTRY_HOOK_REQUEST_ID="req-1",
        )
        assert response.status_code == 200
        mock_task.delay.assert_not_called()


@pytest.mark.django_db
def test_webhook_non_issue_resource(client, webhook_url, settings):
    settings.SENTRY_WEBHOOK_SECRET = "secret"
    raw_body = b"{}"
    sig = _signature(raw_body, "secret")

    with patch("core.views.process_sentry_issue") as mock_task:
        response = client.post(
            webhook_url,
            data=raw_body,
            content_type="application/json",
            HTTP_X_SENTRY_HOOK_SIGNATURE=sig,
            HTTP_X_SENTRY_HOOK_RESOURCE="event",
            HTTP_X_SENTRY_HOOK_REQUEST_ID="req-2",
        )
        assert response.status_code == 200
        mock_task.delay.assert_not_called()


@pytest.mark.django_db
def test_webhook_valid_issue_created(client, webhook_url, settings):
    settings.SENTRY_WEBHOOK_SECRET = "secret"
    raw_body = json.dumps({"action": "created", "data": {"issue": {"id": "99"}}}).encode()
    sig = _signature(raw_body, "secret")

    with patch("core.views.process_sentry_issue.delay") as mock_delay:
        response = client.post(
            webhook_url,
            data=raw_body,
            content_type="application/json",
            HTTP_X_SENTRY_HOOK_SIGNATURE=sig,
            HTTP_X_SENTRY_HOOK_RESOURCE="issue",
            HTTP_X_SENTRY_HOOK_REQUEST_ID="req-3",
        )
        assert response.status_code == 202
        mock_delay.assert_called_once()


@pytest.mark.django_db
def test_webhook_invalid_json(client, webhook_url, settings):
    settings.SENTRY_WEBHOOK_SECRET = "secret"
    raw_body = b"not json"
    sig = _signature(raw_body, "secret")

    with patch("core.views.process_sentry_issue") as mock_task:
        response = client.post(
            webhook_url,
            data=raw_body,
            content_type="application/json",
            HTTP_X_SENTRY_HOOK_SIGNATURE=sig,
            HTTP_X_SENTRY_HOOK_RESOURCE="issue",
            HTTP_X_SENTRY_HOOK_REQUEST_ID="req-4",
        )
        assert response.status_code == 400
        mock_task.delay.assert_not_called()
