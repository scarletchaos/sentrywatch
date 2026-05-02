from unittest.mock import patch

import pytest
from django.conf import settings

from core.constants import (
    ANALYSIS_STATUS_COMPLETED,
    ANALYSIS_STATUS_FAILED,
    DELIVERY_MODE_LIVE,
    DELIVERY_MODE_SHADOW,
)
from core.models import AnalysisRun, SentryIssue
from core.tasks import reanalyze_sentry_issue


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
def test_reanalyze_sentry_issue_existing(mock_sentry_client, mock_deepseek_client):
    SentryIssue.objects.create(
        sentry_issue_id="200",
        title="Old title",
        project_slug="proj",
        environment="PROD",
        level="error",
        status="unresolved",
    )
    mock_sentry_client.get_issue_detail.return_value = {
        "id": "200",
        "title": "New title",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "resolved",
        "count": 10,
        "userCount": 5,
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

    reanalyze_sentry_issue("200", trigger="admin_reanalyze", send_notification=False)

    issue = SentryIssue.objects.get(sentry_issue_id="200")
    assert issue.title == "Old title"  # Should not change for existing issue
    assert issue.status == "resolved"  # Mutable fields should update
    assert issue.event_count == 10
    assert issue.user_count == 5
    runs = AnalysisRun.objects.filter(issue=issue)
    assert runs.count() == 1
    run = runs.first()
    assert run.status == ANALYSIS_STATUS_COMPLETED
    assert run.trigger == "admin_reanalyze"


@pytest.mark.django_db
def test_reanalyze_sentry_issue_sends_notification(
    mock_sentry_client, mock_deepseek_client, mock_send_telegram
):
    settings.SENTRY_DELIVERY_MODE = DELIVERY_MODE_LIVE
    SentryIssue.objects.create(
        sentry_issue_id="201",
        title="Old title",
        project_slug="proj",
        environment="PROD",
        level="error",
        status="unresolved",
    )
    mock_sentry_client.get_issue_detail.return_value = {
        "id": "201",
        "title": "New title",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "resolved",
        "count": 10,
        "userCount": 5,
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

    reanalyze_sentry_issue("201", trigger="admin_reanalyze", send_notification=True)

    issue = SentryIssue.objects.get(sentry_issue_id="201")
    run = AnalysisRun.objects.get(issue=issue)
    mock_send_telegram.delay.assert_called_once_with(run.id)


@pytest.mark.django_db
def test_reanalyze_sentry_issue_no_notification_in_shadow_mode(
    mock_sentry_client, mock_deepseek_client, mock_send_telegram
):
    settings.SENTRY_DELIVERY_MODE = DELIVERY_MODE_SHADOW
    SentryIssue.objects.create(
        sentry_issue_id="202",
        title="Old title",
        project_slug="proj",
        environment="PROD",
        level="error",
        status="unresolved",
    )
    mock_sentry_client.get_issue_detail.return_value = {
        "id": "202",
        "title": "New title",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "resolved",
        "count": 10,
        "userCount": 5,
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

    reanalyze_sentry_issue("202", trigger="admin_reanalyze", send_notification=True)

    mock_send_telegram.delay.assert_not_called()


@pytest.mark.django_db
def test_reanalyze_sentry_issue_updates_mutable_fields(mock_sentry_client, mock_deepseek_client):
    issue = SentryIssue.objects.create(
        sentry_issue_id="203",
        title="Old title",
        project_slug="proj",
        environment="PROD",
        level="error",
        status="unresolved",
        event_count=1,
        user_count=0,
    )
    mock_sentry_client.get_issue_detail.return_value = {
        "id": "203",
        "title": "New title",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "resolved",
        "count": 42,
        "userCount": 7,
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

    reanalyze_sentry_issue("203", trigger="admin_reanalyze", send_notification=False)

    issue.refresh_from_db()
    assert issue.status == "resolved"
    assert issue.event_count == 42
    assert issue.user_count == 7
    assert issue.title == "Old title"  # Immutable field


@pytest.mark.django_db
def test_reanalyze_sentry_issue_non_prod_ignored(mock_sentry_client):
    mock_sentry_client.get_issue_detail.return_value = {"id": "204", "title": "T"}
    mock_sentry_client.get_representative_event.return_value = {
        "tags": [{"key": "environment", "value": "dev"}]
    }

    reanalyze_sentry_issue("204", trigger="admin_reanalyze", send_notification=False)

    assert SentryIssue.objects.filter(sentry_issue_id="204").count() == 0


@pytest.mark.django_db
def test_reanalyze_sentry_issue_ai_failure(mock_sentry_client, mock_deepseek_client):
    SentryIssue.objects.create(
        sentry_issue_id="205",
        title="Old title",
        project_slug="proj",
        environment="PROD",
        level="error",
        status="unresolved",
    )
    mock_sentry_client.get_issue_detail.return_value = {
        "id": "205",
        "title": "New title",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "resolved",
        "count": 10,
        "userCount": 5,
    }
    mock_sentry_client.get_representative_event.return_value = {
        "tags": [{"key": "environment", "value": "PROD"}],
        "entries": [],
    }
    from core.ai_client import AIClientError

    mock_deepseek_client.analyze_issue.side_effect = AIClientError("AI failed")

    reanalyze_sentry_issue("205", trigger="admin_reanalyze", send_notification=False)

    issue = SentryIssue.objects.get(sentry_issue_id="205")
    run = AnalysisRun.objects.get(issue=issue)
    assert run.status == ANALYSIS_STATUS_FAILED
    assert run.error_summary == "AI failed"


@pytest.mark.django_db
def test_reanalyze_sentry_issue_dedupes_duplicate_runs(mock_sentry_client, mock_deepseek_client):
    """Calling reanalyze twice for the same issue should reuse the existing run."""
    SentryIssue.objects.create(
        sentry_issue_id="206",
        title="Old title",
        project_slug="proj",
        environment="PROD",
        level="error",
        status="unresolved",
    )
    mock_sentry_client.get_issue_detail.return_value = {
        "id": "206",
        "title": "New title",
        "project": {"slug": "proj"},
        "level": "error",
        "status": "resolved",
        "count": 10,
        "userCount": 5,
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

    reanalyze_sentry_issue("206", trigger="admin_reanalyze", send_notification=False)
    reanalyze_sentry_issue("206", trigger="admin_reanalyze", send_notification=False)

    issue = SentryIssue.objects.get(sentry_issue_id="206")
    assert issue.analysis_runs.count() == 1
    run = issue.analysis_runs.first()
    assert run.status == ANALYSIS_STATUS_COMPLETED
