import logging

from celery import shared_task
from django.conf import settings
from django.utils import timezone

from .ai_client import AIClientError, DeepSeekClient
from .constants import (
    ANALYSIS_STATUS_COMPLETED,
    ANALYSIS_STATUS_FAILED,
    ANALYSIS_STATUS_PENDING,
    DELIVERY_MODE_LIVE,
    NOTIFY_STATE_FAILED,
    NOTIFY_STATE_PENDING,
    NOTIFY_STATE_SENT,
    NOTIFY_STATE_SUPPRESSED,
    SOURCE_POLLER,
    TRIGGER_NEW_ISSUE,
)
from .models import AnalysisRun, PollerCursor, TelegramDelivery
from .sentry_client import SentryClient
from .services import (
    build_analysis_payload,
    extract_environment,
    is_prod_environment,
    normalize_issue,
    render_telegram_message,
    sanitize_issue_event_for_ai,
    upsert_issue_from_normalized,
)
from .telegram_client import TelegramClient, TelegramClientError

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def process_sentry_issue(self, issue_id, source="webhook", seeded=False, trigger="new_issue"):
    """Fetch issue details, analyze with AI, and optionally notify."""
    client = SentryClient()

    issue_detail = client.get_issue_detail(issue_id)
    if issue_detail is None:
        logger.warning("Failed to fetch issue detail for %s", issue_id)
        return

    event = client.get_representative_event(issue_id, environment="PROD")
    if event is None:
        logger.warning("Failed to fetch representative event for issue %s", issue_id)
        return

    env = extract_environment(event)
    if not is_prod_environment(env):
        logger.info("Ignoring non-prod issue %s (env=%s)", issue_id, env)
        return

    normalized = normalize_issue(issue_detail, event, source)
    issue, created = upsert_issue_from_normalized(normalized, source, seeded=seeded)

    if not created:
        logger.info("Issue %s already exists, skipping analysis", issue_id)
        return

    if seeded:
        issue.notify_state = NOTIFY_STATE_SUPPRESSED
        issue.save(update_fields=["notify_state"])
        logger.info("Seeded issue %s suppressed", issue_id)
        return

    # New non-seeded issue: run AI analysis
    sanitized = sanitize_issue_event_for_ai(event)
    payload = build_analysis_payload(issue, sanitized)

    ai_client = DeepSeekClient()
    prompt_context = ai_client.build_prompt_context(payload)

    run = AnalysisRun.objects.create(
        issue=issue,
        trigger=trigger,
        delivery_mode=settings.SENTRY_DELIVERY_MODE,
        status=ANALYSIS_STATUS_PENDING,
        model=settings.LLM_MODEL,
        prompt_version=prompt_context["prompt_version"],
        input_snapshot_json=payload,
    )

    try:
        result, prompt_version = ai_client.analyze_issue(payload)
        # Store actual version used (may differ from context if fallback happened during retry)
        run.prompt_version = prompt_version
        run.status = ANALYSIS_STATUS_COMPLETED
        run.result_json = result
        run.save()
    except AIClientError as exc:
        logger.error("AI analysis failed for issue %s: %s", issue_id, exc)
        run.status = ANALYSIS_STATUS_FAILED
        run.error_summary = str(exc)
        run.save()
        return

    issue.analyzed_at = timezone.now()
    issue.save(update_fields=["analyzed_at"])

    if settings.SENTRY_DELIVERY_MODE == DELIVERY_MODE_LIVE:
        send_telegram_notification.delay(run.id)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def reanalyze_sentry_issue(
    self, sentry_issue_id, trigger="admin_reanalyze", send_notification=False
):
    """Re-analyze an existing Sentry issue from admin or manual trigger."""
    client = SentryClient()

    issue_detail = client.get_issue_detail(sentry_issue_id)
    if issue_detail is None:
        logger.warning("Reanalyze: failed to fetch issue detail for %s", sentry_issue_id)
        return

    event = client.get_representative_event(sentry_issue_id, environment="PROD")
    if event is None:
        logger.warning(
            "Reanalyze: failed to fetch representative event for issue %s", sentry_issue_id
        )
        return

    env = extract_environment(event)
    if not is_prod_environment(env):
        logger.info("Reanalyze: ignoring non-prod issue %s (env=%s)", sentry_issue_id, env)
        return

    normalized = normalize_issue(issue_detail, event, trigger)
    issue, created = upsert_issue_from_normalized(normalized, trigger, seeded=False)

    if not created:
        # Update mutable fields for existing issue
        issue.last_seen = normalized["last_seen"]
        issue.event_count = normalized["event_count"]
        issue.user_count = normalized["user_count"]
        issue.status = normalized["status"]
        issue.save(update_fields=["last_seen", "event_count", "user_count", "status", "updated_at"])

    # Always run fresh analysis
    sanitized = sanitize_issue_event_for_ai(event)
    payload = build_analysis_payload(issue, sanitized)

    ai_client = DeepSeekClient()
    prompt_context = ai_client.build_prompt_context(payload)

    run = AnalysisRun.objects.create(
        issue=issue,
        trigger=trigger,
        delivery_mode=settings.SENTRY_DELIVERY_MODE,
        status=ANALYSIS_STATUS_PENDING,
        model=settings.LLM_MODEL,
        prompt_version=prompt_context["prompt_version"],
        input_snapshot_json=payload,
    )

    try:
        result, prompt_version = ai_client.analyze_issue(payload)
        run.prompt_version = prompt_version
        run.status = ANALYSIS_STATUS_COMPLETED
        run.result_json = result
        run.save()
    except AIClientError as exc:
        logger.error("Reanalyze AI failed for issue %s: %s", sentry_issue_id, exc)
        run.status = ANALYSIS_STATUS_FAILED
        run.error_summary = str(exc)
        run.save()
        return

    issue.analyzed_at = timezone.now()
    issue.save(update_fields=["analyzed_at"])

    if send_notification and settings.SENTRY_DELIVERY_MODE == DELIVERY_MODE_LIVE:
        send_telegram_notification.delay(run.id)

    logger.info("Reanalyze complete for issue %s, run %s", sentry_issue_id, run.id)


@shared_task
def poll_sentry_issues():
    """Poll Sentry for new issues and enqueue them for processing."""
    client = SentryClient()

    cursor, _ = PollerCursor.objects.get_or_create(
        name="issues_poll", defaults={"cursor_value": ""}
    )

    results, next_cursor = client.list_issues(
        environment="PROD", cursor=cursor.cursor_value or None, limit=25
    )

    for issue in results:
        process_sentry_issue.delay(
            issue_id=issue["id"], source=SOURCE_POLLER, seeded=False, trigger=TRIGGER_NEW_ISSUE
        )

    cursor.cursor_value = next_cursor or ""
    cursor.save()

    if next_cursor is None:
        logger.info("Poll cycle complete")


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def send_telegram_notification(self, analysis_run_id):
    """Send a Telegram notification for a completed analysis run."""
    try:
        run = AnalysisRun.objects.get(id=analysis_run_id)
    except AnalysisRun.DoesNotExist:
        logger.warning("AnalysisRun %s not found", analysis_run_id)
        return

    issue = run.issue
    text, template_version = render_telegram_message(issue, run)

    delivery = TelegramDelivery.objects.create(
        analysis_run=run,
        chat_id=settings.TELEGRAM_CHAT_ID,
        status=NOTIFY_STATE_PENDING,
        message_text=text,
        template_version=template_version,
    )

    try:
        client = TelegramClient()
        result = client.send_message(text)
    except TelegramClientError as exc:
        logger.error("Telegram notification failed for run %s: %s", analysis_run_id, exc)
        delivery.status = NOTIFY_STATE_FAILED
        delivery.error_summary = str(exc)
        delivery.save()
        raise self.retry(exc=exc)

    delivery.status = NOTIFY_STATE_SENT
    delivery.telegram_message_id = str(result.get("result", {}).get("message_id", ""))
    delivery.save()

    issue.notify_state = NOTIFY_STATE_SENT
    issue.telegram_sent_at = timezone.now()
    issue.save(update_fields=["notify_state", "telegram_sent_at"])
