from unittest.mock import patch

import pytest
from django.conf import settings

from core.constants import (
    ANALYSIS_STATUS_COMPLETED,
    DELIVERY_MODE_LIVE,
    DELIVERY_MODE_SHADOW,
    NOTIFY_STATE_SUPPRESSED,
)
from core.models import AnalysisRun, SentryIssue
from core.tasks import process_sentry_issue


@pytest.fixture
def mock_sentry_client():
    with patch("core.tasks.SentryClient") as MockClient:
        instance = MockClient.return_value
        yield instance


@pytest.fixture
def mock_deepseek_client():
    with patch("core.tasks.DeepSeekClient") as MockClient:
        instance = MockClient.return_value
        instance.build_prompt_context.return_value = {
            "system_prompt": "sys",
            "user_prompt": "user",
            "prompt_version": "builtin-v3",
        }
        yield instance


@pytest.fixture
def mock_send_telegram():
    with patch("core.tasks.send_telegram_notification") as mock:
        yield mock


@pytest.mark.django_db
def test_process_sentry_issue_non_prod_ignored(mock_sentry_client):
    mock_sentry_client.get_issue_detail.return_value = {"id": "1", "title": "T"}
    mock_sentry_client.get_representative_event.return_value = {
        "tags": [{"key": "environment", "value": "dev"}]
    }

    process_sentry_issue("1", source="webhook", seeded=False, trigger="new_issue")

    assert SentryIssue.objects.filter(sentry_issue_id="1").count() == 0


@pytest.mark.django_db
def test_process_sentry_issue_existing_not_analyzed(mock_sentry_client):
    SentryIssue.objects.create(sentry_issue_id="2", title="Old")
    mock_sentry_client.get_issue_detail.return_value = {"id": "2", "title": "T"}
    mock_sentry_client.get_representative_event.return_value = {
        "tags": [{"key": "environment", "value": "PROD"}]
    }

    process_sentry_issue("2", source="webhook", seeded=False, trigger="new_issue")

    assert AnalysisRun.objects.filter(issue__sentry_issue_id="2").count() == 0


@pytest.mark.django_db
def test_process_sentry_issue_new_triggers_analysis(mock_sentry_client, mock_deepseek_client):
    mock_sentry_client.get_issue_detail.return_value = {
        "id": "3",
        "title": "T",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "unresolved",
        "count": 1,
        "userCount": 0,
    }
    mock_sentry_client.get_representative_event.return_value = {
        "tags": [{"key": "environment", "value": "PROD"}],
        "entries": [],
    }
    mock_deepseek_client.analyze_issue.return_value = (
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
        },
        "builtin-v3",
    )

    process_sentry_issue("3", source="webhook", seeded=False, trigger="new_issue")

    issue = SentryIssue.objects.get(sentry_issue_id="3")
    assert issue is not None
    run = AnalysisRun.objects.get(issue=issue)
    assert run.status == ANALYSIS_STATUS_COMPLETED
    assert run.result_json["confidence"] == "high"


@pytest.mark.django_db
def test_process_sentry_issue_seeded_suppressed(mock_sentry_client):
    mock_sentry_client.get_issue_detail.return_value = {
        "id": "4",
        "title": "T",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "unresolved",
        "count": 1,
        "userCount": 0,
    }
    mock_sentry_client.get_representative_event.return_value = {
        "tags": [{"key": "environment", "value": "PROD"}],
        "entries": [],
    }

    process_sentry_issue("4", source="webhook", seeded=True, trigger="new_issue")

    issue = SentryIssue.objects.get(sentry_issue_id="4")
    assert issue.notify_state == NOTIFY_STATE_SUPPRESSED
    assert AnalysisRun.objects.filter(issue=issue).count() == 0


@pytest.mark.django_db
def test_process_sentry_issue_live_mode_sends_telegram(
    mock_sentry_client, mock_deepseek_client, mock_send_telegram
):
    settings.SENTRY_DELIVERY_MODE = DELIVERY_MODE_LIVE
    mock_sentry_client.get_issue_detail.return_value = {
        "id": "5",
        "title": "T",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "unresolved",
        "count": 1,
        "userCount": 0,
    }
    mock_sentry_client.get_representative_event.return_value = {
        "tags": [{"key": "environment", "value": "PROD"}],
        "entries": [],
    }
    mock_deepseek_client.analyze_issue.return_value = (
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
        },
        "builtin-v3",
    )

    process_sentry_issue("5", source="webhook", seeded=False, trigger="new_issue")

    issue = SentryIssue.objects.get(sentry_issue_id="5")
    run = AnalysisRun.objects.get(issue=issue)
    mock_send_telegram.delay.assert_called_once_with(run.id)


@pytest.mark.django_db
def test_process_sentry_issue_shadow_mode_no_telegram(
    mock_sentry_client, mock_deepseek_client, mock_send_telegram
):
    settings.SENTRY_DELIVERY_MODE = DELIVERY_MODE_SHADOW
    mock_sentry_client.get_issue_detail.return_value = {
        "id": "6",
        "title": "T",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "unresolved",
        "count": 1,
        "userCount": 0,
    }
    mock_sentry_client.get_representative_event.return_value = {
        "tags": [{"key": "environment", "value": "PROD"}],
        "entries": [],
    }
    mock_deepseek_client.analyze_issue.return_value = (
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
        },
        "builtin-v3",
    )

    process_sentry_issue("6", source="webhook", seeded=False, trigger="new_issue")

    mock_send_telegram.delay.assert_not_called()
