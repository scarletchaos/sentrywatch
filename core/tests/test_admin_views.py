from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse

from core.models import AnalysisRun, SentryIssue

User = get_user_model()


@pytest.fixture
def admin_user(db):
    return User.objects.create_superuser("admin", "admin@test.com", "password")


@pytest.fixture
def admin_client(client, admin_user):
    client.force_login(admin_user)
    return client


@pytest.mark.django_db
def test_admin_sentryissue_run_analysis(admin_client):
    issue = SentryIssue.objects.create(
        sentry_issue_id="100",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test",
    )
    with patch("core.admin.reanalyze_sentry_issue") as mock_task:
        url = reverse("admin:core_sentryissue_run_analysis", args=[issue.pk])
        response = admin_client.get(url)
        assert response.status_code == 302
        mock_task.delay.assert_called_once_with(
            issue.sentry_issue_id, trigger="admin_reanalyze", send_notification=False
        )


@pytest.mark.django_db
def test_admin_sentryissue_send_latest_notification(admin_client):
    issue = SentryIssue.objects.create(
        sentry_issue_id="101",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        status="completed",
        result_json={"likely_cause": "bug"},
    )
    with patch("core.admin.send_telegram_notification") as mock_task:
        url = reverse("admin:core_sentryissue_send_latest_notification", args=[issue.pk])
        response = admin_client.get(url)
        assert response.status_code == 302
        mock_task.delay.assert_called_once_with(run.id)


@pytest.mark.django_db
def test_admin_sentryissue_send_latest_notification_no_run(admin_client):
    issue = SentryIssue.objects.create(
        sentry_issue_id="102",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test",
    )
    with patch("core.admin.send_telegram_notification") as mock_task:
        url = reverse("admin:core_sentryissue_send_latest_notification", args=[issue.pk])
        response = admin_client.get(url)
        assert response.status_code == 302
        mock_task.delay.assert_not_called()


@pytest.mark.django_db
def test_admin_analysisrun_send_notification(admin_client):
    issue = SentryIssue.objects.create(
        sentry_issue_id="103",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        status="completed",
        result_json={"likely_cause": "bug"},
    )
    with patch("core.admin.send_telegram_notification") as mock_task:
        url = reverse("admin:core_analysisrun_send_notification", args=[run.pk])
        response = admin_client.get(url)
        assert response.status_code == 302
        mock_task.delay.assert_called_once_with(run.id)


@pytest.mark.django_db
def test_admin_analysisrun_send_notification_incomplete(admin_client):
    issue = SentryIssue.objects.create(
        sentry_issue_id="104",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        status="pending",
        result_json={},
    )
    with patch("core.admin.send_telegram_notification") as mock_task:
        url = reverse("admin:core_analysisrun_send_notification", args=[run.pk])
        response = admin_client.get(url)
        assert response.status_code == 302
        mock_task.delay.assert_not_called()


@pytest.mark.django_db
def test_admin_sentryissue_run_analysis_and_send(admin_client):
    issue = SentryIssue.objects.create(
        sentry_issue_id="105",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test",
    )
    with patch("core.admin.reanalyze_sentry_issue") as mock_task:
        url = reverse("admin:core_sentryissue_run_analysis_send", args=[issue.pk])
        response = admin_client.get(url)
        assert response.status_code == 302
        mock_task.delay.assert_called_once_with(
            issue.sentry_issue_id, trigger="admin_reanalyze", send_notification=True
        )


@pytest.mark.django_db
def test_admin_sentryissue_run_analysis_duplicate_blocked(admin_client):
    issue = SentryIssue.objects.create(
        sentry_issue_id="100-dup",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test",
    )
    AnalysisRun.objects.create(issue=issue, status="pending")
    with patch("core.admin.reanalyze_sentry_issue") as mock_task:
        url = reverse("admin:core_sentryissue_run_analysis", args=[issue.pk])
        response = admin_client.get(url)
        assert response.status_code == 302
        mock_task.delay.assert_not_called()


@pytest.mark.django_db
def test_admin_sentryissue_run_analysis_not_found(admin_client):
    with patch("core.admin.reanalyze_sentry_issue") as mock_task:
        url = reverse("admin:core_sentryissue_run_analysis", args=[99999])
        response = admin_client.get(url)
        assert response.status_code == 302
        mock_task.delay.assert_not_called()


@pytest.mark.django_db
def test_admin_analysisrun_send_notification_not_found(admin_client):
    with patch("core.admin.send_telegram_notification") as mock_task:
        url = reverse("admin:core_analysisrun_send_notification", args=[99999])
        response = admin_client.get(url)
        assert response.status_code == 302
        mock_task.delay.assert_not_called()


@pytest.mark.django_db
def test_admin_sentryissue_latest_prompt_version_with_run(admin_client):
    from core.admin import SentryIssueAdmin

    issue = SentryIssue.objects.create(
        sentry_issue_id="106",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test",
    )
    AnalysisRun.objects.create(
        issue=issue,
        status="completed",
        prompt_version="v2",
        result_json={"likely_cause": "bug"},
    )
    admin = SentryIssueAdmin(SentryIssue, None)
    assert admin.latest_prompt_version(issue) == "v2"


@pytest.mark.django_db
def test_admin_sentryissue_latest_prompt_version_no_run(admin_client):
    from core.admin import SentryIssueAdmin

    issue = SentryIssue.objects.create(
        sentry_issue_id="107",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test",
    )
    admin = SentryIssueAdmin(SentryIssue, None)
    assert admin.latest_prompt_version(issue) == "No completed analysis yet."
