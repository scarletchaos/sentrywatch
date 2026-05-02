import pytest

from core.models import AnalysisRun, NotificationTemplate, SentryIssue
from core.services import (
    build_telegram_message_context,
    format_telegram_message,
    get_active_notification_template,
    render_telegram_message,
)


@pytest.mark.django_db
def test_render_telegram_message_builtin_fallback():
    issue = SentryIssue.objects.create(
        sentry_issue_id="20",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="Something bad",
        permalink="https://sentry.io/issues/20/",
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
    text, version = render_telegram_message(issue, run)
    assert "<b>New PROD Sentry issue</b>" in text
    assert "<code>my-proj</code>" in text
    assert '<a href="https://sentry.io/issues/20/">Open in Sentry</a>' in text
    assert version == "builtin-v1"


@pytest.mark.django_db
def test_render_telegram_message_uses_db_template():
    issue = SentryIssue.objects.create(
        sentry_issue_id="21",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="Something bad",
        permalink="https://sentry.io/issues/21/",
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
    template = NotificationTemplate.objects.get(key="telegram_issue_notification")
    template.body_template = "Title: {{ title }}\nCause: {{ likely_cause }}"
    template.version = "custom-v1"
    template.save()
    text, version = render_telegram_message(issue, run)
    assert "Title: Something bad" in text
    assert "Cause: A bug" in text
    assert version == "custom-v1"


@pytest.mark.django_db
def test_render_telegram_message_escapes_html():
    issue = SentryIssue.objects.create(
        sentry_issue_id="22",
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
    text, version = render_telegram_message(issue, run)
    assert "<script>" not in text
    assert "&lt;script&gt;" in text


@pytest.mark.django_db
def test_render_telegram_message_returns_version():
    issue = SentryIssue.objects.create(
        sentry_issue_id="23",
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
    text, version = render_telegram_message(issue, run)
    assert isinstance(version, str)
    assert len(version) > 0


@pytest.mark.django_db
def test_render_telegram_message_handles_compact_placeholders():
    issue = SentryIssue.objects.create(
        sentry_issue_id="24",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="Something bad",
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
    template = NotificationTemplate.objects.get(key="telegram_issue_notification")
    template.body_template = "{{title}} - {{likely_cause}}"
    template.version = "compact-v1"
    template.save()
    text, version = render_telegram_message(issue, run)
    assert "Something bad - A bug" in text


@pytest.mark.django_db
def test_render_telegram_message_uses_generated_title():
    issue = SentryIssue.objects.create(
        sentry_issue_id="24b",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="Raw exception text from Sentry",
        permalink="",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        result_json={
            "generated_title": "AI generated incident title",
            "likely_cause": "A bug",
            "impact": "High",
            "next_step": "Fix it",
            "confidence": "high",
        },
        input_snapshot_json={"event_summary": {}},
    )
    template = NotificationTemplate.objects.get(key="telegram_issue_notification")
    template.body_template = "Title: {{ generated_title }}\nCause: {{ likely_cause }}"
    template.version = "gen-v1"
    template.save()
    text, version = render_telegram_message(issue, run)
    assert "Title: AI generated incident title" in text
    assert "Cause: A bug" in text
    assert "Raw exception text" not in text


@pytest.mark.django_db
def test_format_telegram_message_uses_render():
    issue = SentryIssue.objects.create(
        sentry_issue_id="25",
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
    assert "<b>New PROD Sentry issue</b>" in text


@pytest.mark.django_db
def test_get_active_notification_template_found():
    template = NotificationTemplate.objects.get(key="telegram_issue_notification")
    result = get_active_notification_template()
    assert result == template


@pytest.mark.django_db
def test_get_active_notification_template_not_found():
    NotificationTemplate.objects.filter(key="telegram_issue_notification").delete()
    result = get_active_notification_template()
    assert result is None


@pytest.mark.django_db
def test_build_telegram_message_context():
    issue = SentryIssue.objects.create(
        sentry_issue_id="26",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="x" * 200,
        permalink="https://sentry.io/issues/26/",
    )
    run = AnalysisRun.objects.create(
        issue=issue,
        result_json={
            "likely_cause": "y" * 300,
            "impact": "z" * 250,
            "next_step": "w" * 250,
            "confidence": "high",
        },
        input_snapshot_json={
            "event_summary": {
                "error_type": "ValueError",
                "error_value": "e" * 250,
            }
        },
    )
    context = build_telegram_message_context(issue, run)
    assert context["title"] == "x" * 160 + "..."
    assert context["likely_cause"] == "y" * 280 + "..."
    assert context["impact"] == "z" * 220 + "..."
    assert context["next_step"] == "w" * 220 + "..."
    # Error value cap raised to 2000, so 250 chars should NOT be truncated
    assert context["error_value"] == "e" * 250
    assert context["error_type"] == "ValueError"
    assert context["confidence"] == "высокая"
    assert context["confidence_raw"] == "high"
    assert context["permalink"] == "https://sentry.io/issues/26/"


@pytest.mark.django_db
def test_build_telegram_message_context_confidence_labels():
    issue = SentryIssue.objects.create(
        sentry_issue_id="27",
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
            "confidence": "low",
        },
        input_snapshot_json={"event_summary": {}},
    )
    context = build_telegram_message_context(issue, run)
    assert context["confidence"] == "низкая"
    assert context["confidence_raw"] == "low"

    run.result_json["confidence"] = "medium"
    run.save()
    context = build_telegram_message_context(issue, run)
    assert context["confidence"] == "средняя"
    assert context["confidence_raw"] == "medium"

    run.result_json["confidence"] = "unknown"
    run.save()
    context = build_telegram_message_context(issue, run)
    assert context["confidence"] == "unknown"
    assert context["confidence_raw"] == "unknown"


@pytest.mark.django_db
def test_build_telegram_message_context_includes_analysis_url():
    from django.conf import settings

    settings.APP_BASE_URL = "https://sentrywatch.moneyfesto.ru"
    issue = SentryIssue.objects.create(
        sentry_issue_id="28",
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
    context = build_telegram_message_context(issue, run)
    assert "analysis_url" in context
    assert str(run.public_report_token) in context["analysis_url"]
    assert "https://sentrywatch.moneyfesto.ru/reports/" in context["analysis_url"]


@pytest.mark.django_db
def test_render_telegram_message_builtin_includes_analysis_link():
    from django.conf import settings

    settings.APP_BASE_URL = "https://sentrywatch.moneyfesto.ru"
    issue = SentryIssue.objects.create(
        sentry_issue_id="29",
        project_slug="my-proj",
        environment="PROD",
        level="error",
        title="Title",
        permalink="https://sentry.io/issues/29/",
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
    text, version = render_telegram_message(issue, run)
    assert "Open detailed analysis" in text
    assert "Open in Sentry" in text
    assert str(run.public_report_token) in text


@pytest.mark.django_db
def test_render_telegram_message_template_with_analysis_url():
    from django.conf import settings

    settings.APP_BASE_URL = "https://sentrywatch.moneyfesto.ru"
    issue = SentryIssue.objects.create(
        sentry_issue_id="30",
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
    template = NotificationTemplate.objects.get(key="telegram_issue_notification")
    template.body_template = "{{ title }} — {{ analysis_url }}"
    template.version = "url-v1"
    template.save()
    text, version = render_telegram_message(issue, run)
    assert "Title" in text
    assert "https://sentrywatch.moneyfesto.ru/reports/" in text
