import pytest
from django.conf import settings
from django.urls import reverse

from core.models import AnalysisRun, SentryIssue


@pytest.mark.django_db
def test_report_view_valid_token(client):
    settings.APP_BASE_URL = "https://sentrywatch.moneyfesto.ru"
    issue = SentryIssue.objects.create(
        sentry_issue_id="500",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test issue",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        status="completed",
        result_json={
            "generated_title": "Test AI Title",
            "summary": "s",
            "likely_cause": "c",
            "impact": "i",
            "next_step": "n",
            "confidence": "high",
        },
    )
    url = reverse("analysis_report", args=[run.public_report_token])
    response = client.get(url)
    assert response.status_code == 200
    assert b"Test issue" in response.content
    assert b"Open in Sentry" not in response.content  # no permalink set


@pytest.mark.django_db
def test_report_view_invalid_token(client):
    import uuid

    url = reverse("analysis_report", args=[uuid.uuid4()])
    response = client.get(url)
    assert response.status_code == 404


@pytest.mark.django_db
def test_report_view_incomplete_run(client):
    issue = SentryIssue.objects.create(
        sentry_issue_id="501",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test issue",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        status="pending",
        result_json={},
    )
    url = reverse("analysis_report", args=[run.public_report_token])
    response = client.get(url)
    assert response.status_code == 404


@pytest.mark.django_db
def test_report_view_escapes_html(client):
    settings.APP_BASE_URL = "https://sentrywatch.moneyfesto.ru"
    issue = SentryIssue.objects.create(
        sentry_issue_id="502",
        project_slug="proj",
        environment="PROD",
        level="error",
        title="Test issue",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        status="completed",
        result_json={
            "generated_title": "Test AI Title",
            "summary": "s",
            "likely_cause": "c",
            "impact": "i",
            "next_step": "n",
            "confidence": "high",
            "executive_summary": '<script>alert("xss")</script>',
        },
    )
    url = reverse("analysis_report", args=[run.public_report_token])
    response = client.get(url)
    assert response.status_code == 200
    assert b"<script>" not in response.content
    assert b"&lt;script&gt;" in response.content
