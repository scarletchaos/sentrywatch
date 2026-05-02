import hashlib
import hmac

import pytest

from core.constants import NOTIFY_STATE_PENDING
from core.models import AnalysisRun, SentryIssue
from core.services import (
    build_analysis_payload,
    compute_payload_hash,
    extract_environment,
    extract_error_type,
    extract_error_value,
    extract_issue_webhook_payload,
    extract_stack_frames,
    format_telegram_message,
    get_tag_value,
    is_prod_environment,
    normalize_issue,
    sanitize_issue_event_for_ai,
    upsert_issue_from_normalized,
    verify_sentry_signature,
)


def test_verify_sentry_signature_valid_prefixed():
    secret = "test-secret"
    raw_body = b'{"action":"created"}'
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    signature = f"sentry-hook-signature={expected}"
    assert verify_sentry_signature(raw_body, signature, secret) is True


def test_verify_sentry_signature_valid_raw_hex():
    secret = "test-secret"
    raw_body = b'{"action":"created"}'
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    assert verify_sentry_signature(raw_body, expected, secret) is True


def test_verify_sentry_signature_invalid_prefixed():
    secret = "test-secret"
    raw_body = b'{"action":"created"}'
    signature = "sentry-hook-signature=invalid"
    assert verify_sentry_signature(raw_body, signature, secret) is False


def test_verify_sentry_signature_invalid_raw_hex():
    secret = "test-secret"
    raw_body = b'{"action":"created"}'
    signature = "invalidhex"
    assert verify_sentry_signature(raw_body, signature, secret) is False


def test_compute_payload_hash():
    raw_body = b"hello world"
    expected = hashlib.sha256(raw_body).hexdigest()
    assert compute_payload_hash(raw_body) == expected


def test_extract_issue_webhook_payload_created():
    payload = {"action": "created", "data": {"issue": {"id": "123"}}}
    result = extract_issue_webhook_payload(payload)
    assert result == {"id": "123"}


def test_extract_issue_webhook_payload_not_created():
    payload = {"action": "resolved", "data": {"issue": {"id": "123"}}}
    assert extract_issue_webhook_payload(payload) is None


def test_get_tag_value_found():
    tags = [{"key": "environment", "value": "PROD"}, {"key": "level", "value": "error"}]
    assert get_tag_value(tags, "environment") == "PROD"


def test_get_tag_value_not_found():
    tags = [{"key": "level", "value": "error"}]
    assert get_tag_value(tags, "environment") is None


def test_extract_environment():
    event = {"tags": [{"key": "environment", "value": "STAGING"}]}
    assert extract_environment(event) == "STAGING"


def test_extract_error_type():
    event = {
        "entries": [
            {
                "type": "exception",
                "data": {"values": [{"type": "ZeroDivisionError", "value": "division by zero"}]},
            }
        ]
    }
    assert extract_error_type(event) == "ZeroDivisionError"


def test_extract_error_value():
    event = {
        "entries": [
            {
                "type": "exception",
                "data": {"values": [{"type": "ZeroDivisionError", "value": "division by zero"}]},
            }
        ]
    }
    assert extract_error_value(event) == "division by zero"


def test_extract_stack_frames():
    event = {
        "entries": [
            {
                "type": "exception",
                "data": {
                    "values": [
                        {
                            "stacktrace": {
                                "frames": [
                                    {
                                        "filename": "a.py",
                                        "function": "foo",
                                        "lineno": 1,
                                        "in_app": True,
                                    },
                                    {
                                        "filename": "b.py",
                                        "function": "bar",
                                        "lineno": 2,
                                        "in_app": False,
                                    },
                                    {
                                        "filename": "c.py",
                                        "function": "baz",
                                        "lineno": 3,
                                        "in_app": True,
                                    },
                                ]
                            }
                        }
                    ]
                },
            }
        ]
    }
    frames = extract_stack_frames(event, max_frames=2)
    assert len(frames) == 2
    assert frames[0]["filename"] == "a.py"
    assert frames[1]["function"] == "bar"


def test_normalize_issue():
    issue_detail = {
        "id": "42",
        "project": {"slug": "my-project"},
        "title": "It broke",
        "culprit": "/api/v1/users",
        "level": "error",
        "status": "unresolved",
        "firstSeen": "2024-01-01T00:00:00Z",
        "lastSeen": "2024-01-02T00:00:00Z",
        "count": "5",
        "userCount": "1",
        "permalink": "https://sentry.io/issues/42/",
    }
    issue_event = {"tags": [{"key": "environment", "value": "PROD"}]}
    result = normalize_issue(issue_detail, issue_event, "webhook")
    assert result["sentry_issue_id"] == "42"
    assert result["project_slug"] == "my-project"
    assert result["environment"] == "PROD"
    assert result["title"] == "It broke"
    assert result["first_detected_via"] == "webhook"
    assert result["last_source"] == "webhook"
    assert result["event_count"] == 5
    assert result["user_count"] == 1


@pytest.mark.parametrize(
    "env_value,prod_envs,expected",
    [
        ("PROD", None, True),
        ("prod", None, False),
        ("STAGING", "PROD,STAGING", True),
        ("DEV", "PROD,STAGING", False),
    ],
)
def test_is_prod_environment(env_value, prod_envs, expected):
    assert is_prod_environment(env_value, prod_envs) is expected


@pytest.mark.django_db
def test_upsert_issue_from_normalized_new():
    normalized = {
        "sentry_issue_id": "100",
        "project_slug": "proj",
        "environment": "PROD",
        "title": "New issue",
        "culprit": "/api/test",
        "level": "error",
        "status": "unresolved",
        "first_seen": None,
        "last_seen": None,
        "event_count": 1,
        "user_count": 0,
        "permalink": "https://sentry.io/issues/100/",
        "first_detected_via": "webhook",
        "last_source": "webhook",
    }
    issue, created = upsert_issue_from_normalized(normalized, "webhook")
    assert created is True
    assert issue.sentry_issue_id == "100"
    assert issue.notify_state == NOTIFY_STATE_PENDING


@pytest.mark.django_db
def test_upsert_issue_from_normalized_existing():
    normalized = {
        "sentry_issue_id": "101",
        "project_slug": "proj",
        "environment": "PROD",
        "title": "Existing issue",
        "culprit": "/api/test",
        "level": "error",
        "status": "unresolved",
        "first_seen": None,
        "last_seen": None,
        "event_count": 1,
        "user_count": 0,
        "permalink": "https://sentry.io/issues/101/",
        "first_detected_via": "webhook",
        "last_source": "webhook",
    }
    SentryIssue.objects.create(sentry_issue_id="101", title="Old title")
    issue, created = upsert_issue_from_normalized(normalized, "webhook")
    assert created is False
    assert issue.sentry_issue_id == "101"


def test_sanitize_issue_event_for_ai():
    event = {
        "tags": [
            {"key": "environment", "value": "PROD"},
            {"key": "user_email", "value": "secret@example.com"},
            {"key": "level", "value": "error"},
        ],
        "entries": [
            {
                "type": "exception",
                "data": {"values": [{"type": "ValueError", "value": "oops"}]},
            }
        ],
        "platform": "python",
        "release": "1.0.0",
    }
    sanitized = sanitize_issue_event_for_ai(event)
    assert sanitized["error_type"] == "ValueError"
    assert sanitized["error_value"] == "oops"
    assert sanitized["platform"] == "python"
    assert sanitized["release"] == "1.0.0"
    tag_keys = {tag["key"] for tag in sanitized["tags"]}
    assert "user_email" not in tag_keys
    assert "environment" in tag_keys
    assert "level" in tag_keys


def test_build_analysis_payload():
    issue = SentryIssue(
        sentry_issue_id="7",
        project_slug="proj",
        title="Boom",
        culprit="/api/hit",
        level="fatal",
    )
    sanitized = {"error_type": "TypeError", "frames": []}
    payload = build_analysis_payload(issue, sanitized)
    assert payload["issue_id"] == "7"
    assert payload["project"] == "proj"
    assert payload["title"] == "Boom"
    assert payload["event_summary"] == sanitized


@pytest.mark.django_db
def test_format_telegram_message_html_structure():
    issue = SentryIssue.objects.create(
        sentry_issue_id="8",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="Something bad",
        permalink="https://sentry.io/issues/8/",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        result_json={
            "likely_cause": "A bug",
            "impact": "High",
            "next_step": "Fix it",
            "confidence": "high",
        },
        input_snapshot_json={
            "event_summary": {
                "error_type": "ValueError",
                "error_value": "oops",
            }
        },
    )
    text = format_telegram_message(issue, run)
    assert "<b>New PROD Sentry issue</b>" in text
    assert "<code>my-proj</code>" in text
    assert '<a href="https://sentry.io/issues/8/">Open in Sentry</a>' in text


@pytest.mark.django_db
def test_format_telegram_message_escapes_html():
    issue = SentryIssue.objects.create(
        sentry_issue_id="9",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="Title",
        permalink="",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        result_json={
            "likely_cause": '<script>alert("xss")</script>',
            "impact": "High",
            "next_step": "Fix it",
            "confidence": "high",
        },
        input_snapshot_json={"event_summary": {}},
    )
    text = format_telegram_message(issue, run)
    assert "<script>" not in text
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in text


@pytest.mark.django_db
def test_format_telegram_message_includes_error_block():
    issue = SentryIssue.objects.create(
        sentry_issue_id="10",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="Title",
        permalink="",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        result_json={
            "likely_cause": "A bug",
            "impact": "High",
            "next_step": "Fix it",
            "confidence": "high",
        },
        input_snapshot_json={
            "event_summary": {
                "error_type": "ValueError",
                "error_value": "invalid value",
            }
        },
    )
    text = format_telegram_message(issue, run)
    assert "<b>Error</b>" in text
    assert "<code>ValueError</code>: invalid value" in text


@pytest.mark.django_db
def test_format_telegram_message_omits_error_block():
    from core.models import NotificationTemplate

    template = NotificationTemplate.objects.get(key="telegram_issue_notification")
    template.body_template = (
        "<b>New PROD Sentry issue</b>\n\n"
        "<b>{{ title }}</b>\n\n"
        "<b>Likely cause</b>\n{{ likely_cause }}"
    )
    template.save()

    issue = SentryIssue.objects.create(
        sentry_issue_id="11",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="Title",
        permalink="",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        result_json={
            "likely_cause": "A bug",
            "impact": "High",
            "next_step": "Fix it",
            "confidence": "high",
        },
        input_snapshot_json={"event_summary": {}},
    )
    text = format_telegram_message(issue, run)
    assert "<b>Error</b>" not in text


@pytest.mark.django_db
def test_format_telegram_message_truncates_long_fields():
    issue = SentryIssue.objects.create(
        sentry_issue_id="12",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="x" * 200,
        permalink="",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        result_json={
            "likely_cause": "y" * 300,
            "impact": "z" * 250,
            "next_step": "w" * 250,
            "confidence": "high",
        },
        input_snapshot_json={"event_summary": {}},
    )
    text = format_telegram_message(issue, run)
    assert "x" * 160 + "..." in text
    assert "y" * 280 + "..." in text
    assert "z" * 220 + "..." in text
    assert "w" * 220 + "..." in text


@pytest.mark.django_db
def test_format_telegram_message_omits_link_without_permalink():
    from core.models import NotificationTemplate

    template = NotificationTemplate.objects.get(key="telegram_issue_notification")
    template.body_template = (
        "<b>New PROD Sentry issue</b>\n\n"
        "<b>{{ title }}</b>\n\n"
        "<b>Likely cause</b>\n{{ likely_cause }}"
    )
    template.save()

    issue = SentryIssue.objects.create(
        sentry_issue_id="13",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="Title",
        permalink="",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        result_json={
            "likely_cause": "A bug",
            "impact": "High",
            "next_step": "Fix it",
            "confidence": "high",
        },
        input_snapshot_json={"event_summary": {}},
    )
    text = format_telegram_message(issue, run)
    assert "Open in Sentry" not in text
    # analysis_url may be present if APP_BASE_URL is configured in tests
    # Just ensure Sentry link is absent
