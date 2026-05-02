import json

import pytest
import requests
import responses
from django.conf import settings

from core.ai_client import AIClientError, DeepSeekClient
from core.sentry_client import SentryClient
from core.telegram_client import TelegramClient, TelegramClientError


@pytest.fixture
def sentry_client(monkeypatch):
    monkeypatch.setattr(settings, "SENTRY_BASE_URL", "https://sentry.example.com")
    monkeypatch.setattr(settings, "SENTRY_ORG_SLUG", "my-org")
    monkeypatch.setattr(settings, "SENTRY_API_TOKEN", "token")
    return SentryClient()


@responses.activate
def test_sentry_client_list_issues_no_stat_period(sentry_client):
    """Ensure list_issues does not send empty statsPeriod."""
    url = "https://sentry.example.com/api/0/organizations/my-org/issues/"
    responses.add(responses.GET, url, json=[{"id": "1"}], status=200)

    result, next_cursor = sentry_client.list_issues(environment="PROD", limit=10)
    assert result == [{"id": "1"}]
    assert next_cursor is None

    # Verify no statsPeriod in request
    req = responses.calls[0].request
    assert "statsPeriod" not in req.url


@responses.activate
def test_sentry_client_list_issues_with_cursor(sentry_client):
    """Test cursor pagination handling."""
    url = "https://sentry.example.com/api/0/organizations/my-org/issues/"
    link_header = (
        "<https://sentry.example.com/api/0/organizations/my-org/issues/?cursor=abc>; "
        'rel="next"; results="true"; cursor="abc"'
    )
    responses.add(
        responses.GET,
        url,
        json=[{"id": "1"}],
        status=200,
        headers={"Link": link_header},
    )

    result, next_cursor = sentry_client.list_issues(cursor="start")
    assert result == [{"id": "1"}]
    assert next_cursor == "abc"

    req = responses.calls[0].request
    assert "cursor=start" in req.url


@responses.activate
def test_sentry_client_list_unresolved_issues(sentry_client):
    """Test list_unresolved_issues wrapper."""
    url = "https://sentry.example.com/api/0/organizations/my-org/issues/"
    responses.add(responses.GET, url, json=[{"id": "1"}, {"id": "2"}], status=200)

    result = sentry_client.list_unresolved_issues(environment="PROD", limit=50)
    assert len(result) == 2

    req = responses.calls[0].request
    assert "status=unresolved" in req.url
    assert "environment=PROD" in req.url
    assert "limit=50" in req.url


@responses.activate
def test_sentry_client_list_recent_issues(sentry_client):
    """Test list_recent_issues wrapper."""
    url = "https://sentry.example.com/api/0/organizations/my-org/issues/"
    responses.add(responses.GET, url, json=[{"id": "1"}], status=200)

    result = sentry_client.list_recent_issues(environment="PROD", days=14, limit=25)
    assert len(result) == 1

    req = responses.calls[0].request
    assert "query=age%3A-14d" in req.url  # URL-encoded age:-14d
    assert "environment=PROD" in req.url
    assert "limit=25" in req.url


@responses.activate
def test_sentry_client_get_issue_detail(sentry_client):
    url = "https://sentry.example.com/api/0/organizations/my-org/issues/123/"
    responses.add(responses.GET, url, json={"id": "123", "title": "Error"}, status=200)

    result = sentry_client.get_issue_detail("123")
    assert result == {"id": "123", "title": "Error"}


@responses.activate
def test_sentry_client_get_representative_event(sentry_client):
    url = "https://sentry.example.com/api/0/organizations/my-org/issues/123/events/recommended/"
    responses.add(responses.GET, url, json={"id": "evt-1", "message": "oops"}, status=200)

    result = sentry_client.get_representative_event("123")
    assert result == {"id": "evt-1", "message": "oops"}


@responses.activate
def test_sentry_client_get_representative_event_fallback(sentry_client):
    rec_url = "https://sentry.example.com/api/0/organizations/my-org/issues/123/events/recommended/"
    latest_url = "https://sentry.example.com/api/0/organizations/my-org/issues/123/events/latest/"
    responses.add(responses.GET, rec_url, status=404)
    responses.add(responses.GET, latest_url, json={"id": "evt-2", "message": "latest"}, status=200)

    result = sentry_client.get_representative_event("123")
    assert result == {"id": "evt-2", "message": "latest"}


@pytest.fixture
def deepseek_client(monkeypatch):
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.deepseek.com")
    monkeypatch.setattr(settings, "LLM_API_KEY", "key")
    monkeypatch.setattr(settings, "LLM_MODEL", "deepseek-chat")
    return DeepSeekClient()


@pytest.mark.django_db
@responses.activate
def test_deepseek_client_analyze_issue(deepseek_client):
    url = "https://api.deepseek.com/chat/completions"
    raw_content = json.dumps(
        {
            "generated_title": "Test AI Title",
            "summary": "s",
            "likely_cause": "c",
            "impact": "i",
            "next_step": "n",
            "confidence": "high",
            "executive_summary": "exec",
            "technical_root_cause": "tech",
            "evidence": ["e1"],
            "affected_scope": "scope",
            "recommended_fix": "fix",
            "verification_steps": ["v1"],
            "monitoring_checks": ["m1"],
        }
    )
    responses.add(
        responses.POST,
        url,
        json={"choices": [{"message": {"content": raw_content}}]},
        status=200,
    )

    result, version = deepseek_client.analyze_issue({"issue_id": "1"})
    assert result["confidence"] == "high"
    assert version == "builtin-v3"


@pytest.mark.django_db
@responses.activate
def test_deepseek_client_invalid_json_repair(deepseek_client):
    url = "https://api.deepseek.com/chat/completions"
    bad_content = "not json"
    good_content = json.dumps(
        {
            "generated_title": "Test AI Title",
            "summary": "s",
            "likely_cause": "c",
            "impact": "i",
            "next_step": "n",
            "confidence": "medium",
            "executive_summary": "exec",
            "technical_root_cause": "tech",
            "evidence": ["e1"],
            "affected_scope": "scope",
            "recommended_fix": "fix",
            "verification_steps": ["v1"],
            "monitoring_checks": ["m1"],
        }
    )

    responses.add(
        responses.POST,
        url,
        json={"choices": [{"message": {"content": bad_content}}]},
        status=200,
    )
    responses.add(
        responses.POST,
        url,
        json={"choices": [{"message": {"content": good_content}}]},
        status=200,
    )

    result, version = deepseek_client.analyze_issue({"issue_id": "1"})
    assert result["confidence"] == "medium"
    assert version == "builtin-v3"


@pytest.mark.django_db
@responses.activate
def test_deepseek_client_repair_fails(deepseek_client):
    url = "https://api.deepseek.com/chat/completions"
    responses.add(
        responses.POST,
        url,
        json={"choices": [{"message": {"content": "bad"}}]},
        status=200,
    )
    responses.add(
        responses.POST,
        url,
        json={"choices": [{"message": {"content": "still bad"}}]},
        status=200,
    )

    with pytest.raises(AIClientError):
        deepseek_client.analyze_issue({"issue_id": "1"})


@pytest.mark.django_db
@responses.activate
def test_deepseek_client_truncated_json_repair(deepseek_client):
    """Truncated response (finish_reason=length) should trigger repair."""
    url = "https://api.deepseek.com/chat/completions"
    truncated = '{"summary": "s", "likely_cause": "c"'  # Missing closing brace
    good_content = json.dumps(
        {
            "generated_title": "Test AI Title",
            "summary": "s",
            "likely_cause": "c",
            "impact": "i",
            "next_step": "n",
            "confidence": "medium",
            "executive_summary": "exec",
            "technical_root_cause": "tech",
            "evidence": ["e1"],
            "affected_scope": "scope",
            "recommended_fix": "fix",
            "verification_steps": ["v1"],
            "monitoring_checks": ["m1"],
        }
    )

    responses.add(
        responses.POST,
        url,
        json={"choices": [{"message": {"content": truncated}, "finish_reason": "length"}]},
        status=200,
    )
    responses.add(
        responses.POST,
        url,
        json={"choices": [{"message": {"content": good_content}}]},
        status=200,
    )

    result, version = deepseek_client.analyze_issue({"issue_id": "1"})
    assert result["confidence"] == "medium"
    assert version == "builtin-v3"


@pytest.mark.django_db
@responses.activate
def test_deepseek_client_repair_timeout_is_transient(deepseek_client):
    """Repair request timeout should be classified as transient."""
    url = "https://api.deepseek.com/chat/completions"
    bad_content = "not json"

    responses.add(
        responses.POST,
        url,
        json={"choices": [{"message": {"content": bad_content}}]},
        status=200,
    )
    responses.add(
        responses.POST,
        url,
        body=requests.exceptions.Timeout(),
        status=200,
    )

    with pytest.raises(AIClientError) as exc_info:
        deepseek_client.analyze_issue({"issue_id": "1"})
    assert exc_info.value.is_transient is True
    assert "timeout" in str(exc_info.value).lower() or "repair" in str(exc_info.value).lower()


@pytest.fixture
def telegram_client(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "bot-token")
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", "12345")
    return TelegramClient()


@responses.activate
def test_telegram_client_send_message(telegram_client):
    url = "https://api.telegram.org/botbot-token/sendMessage"
    responses.add(
        responses.POST,
        url,
        json={"ok": True, "result": {"message_id": 42}},
        status=200,
    )

    result = telegram_client.send_message("Hello")
    assert result["ok"] is True
    assert result["result"]["message_id"] == 42


@responses.activate
def test_telegram_client_http_error(telegram_client):
    url = "https://api.telegram.org/botbot-token/sendMessage"
    responses.add(responses.POST, url, json={"error": "Forbidden"}, status=403)

    with pytest.raises(TelegramClientError):
        telegram_client.send_message("Hello")
