import hashlib
import hmac
import html
import logging
import re

from django.conf import settings
from django.utils.dateparse import parse_datetime

from .constants import (
    NOTIFY_STATE_PENDING,
)
from .models import AnalysisRun, SentryIssue

logger = logging.getLogger(__name__)

ALLOWED_NOTIFICATION_PLACEHOLDERS = {
    "title",
    "project",
    "level",
    "environment",
    "error_type",
    "error_value",
    "likely_cause",
    "impact",
    "next_step",
    "confidence",
    "permalink",
}

SAFE_TAGS = (
    "environment",
    "server_name",
    "level",
    "transaction",
    "release",
    "runtime",
    "runtime.name",
    "runtime.version",
    "os.name",
    "os.version",
    "browser.name",
    "browser.version",
    "device",
    "device.family",
)


def verify_sentry_signature(raw_body: bytes, signature: str, secret: str) -> bool:
    """Verify HMAC-SHA256 signature from Sentry webhook header."""
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    if signature.startswith("sentry-hook-signature="):
        provided = signature[len("sentry-hook-signature=") :]
    else:
        provided = signature
    return hmac.compare_digest(expected, provided)


def compute_payload_hash(raw_body: bytes) -> str:
    """Return SHA-256 hex digest of raw body."""
    return hashlib.sha256(raw_body).hexdigest()


def extract_issue_webhook_payload(payload: dict) -> dict | None:
    """Extract issue dict from Sentry webhook payload if action is 'created'."""
    if payload.get("action") != "created":
        return None
    issue = payload.get("data", {}).get("issue")
    if not issue:
        return None
    return issue


def get_tag_value(tags: list[dict], key: str) -> str | None:
    """Return value for first tag matching key, or None."""
    for tag in tags:
        if tag.get("key") == key:
            return tag.get("value")
    return None


def extract_environment(issue_event: dict) -> str | None:
    """Extract environment tag value from issue event."""
    return get_tag_value(issue_event.get("tags", []), "environment")


def _get_first_exception_value(issue_event: dict) -> dict | None:
    """Helper: return first exception value from issue event entries."""
    for entry in issue_event.get("entries", []):
        if entry.get("type") == "exception":
            values = entry.get("data", {}).get("values", [])
            if values:
                return values[0]
    return None


def extract_error_type(issue_event: dict) -> str | None:
    """Extract error type from first exception value."""
    value = _get_first_exception_value(issue_event)
    if value is None:
        return None
    return value.get("type")


def extract_error_value(issue_event: dict) -> str | None:
    """Extract error value/message from first exception value."""
    value = _get_first_exception_value(issue_event)
    if value is None:
        return None
    return value.get("value")


def extract_stack_frames(issue_event: dict, max_frames: int = 10) -> list[dict]:
    """Extract sanitized stack frames from first exception value."""
    value = _get_first_exception_value(issue_event)
    if value is None:
        return []
    frames = value.get("stacktrace", {}).get("frames", [])
    result = []
    for frame in frames[:max_frames]:
        result.append(
            {
                "filename": frame.get("filename", ""),
                "function": frame.get("function", ""),
                "lineno": frame.get("lineno"),
                "in_app": frame.get("in_app", False),
            }
        )
    return result


def normalize_issue(issue_detail: dict, issue_event: dict, source: str) -> dict:
    """Build normalized dict from Sentry API issue detail and event."""
    first_seen_raw = issue_detail.get("firstSeen")
    last_seen_raw = issue_detail.get("lastSeen")
    return {
        "sentry_issue_id": str(issue_detail.get("id", "")),
        "project_slug": issue_detail.get("project", {}).get("slug", ""),
        "environment": extract_environment(issue_event) or "",
        "title": issue_detail.get("title", ""),
        "culprit": issue_detail.get("culprit", ""),
        "level": issue_detail.get("level", ""),
        "status": issue_detail.get("status", ""),
        "first_seen": parse_datetime(first_seen_raw) if first_seen_raw else None,
        "last_seen": parse_datetime(last_seen_raw) if last_seen_raw else None,
        "event_count": int(issue_detail.get("count", 0) or 0),
        "user_count": int(issue_detail.get("userCount", 0) or 0),
        "permalink": issue_detail.get("permalink", ""),
        "first_detected_via": source,
        "last_source": source,
    }


def is_prod_environment(value: str, prod_envs: str | None = None) -> bool:
    """Check if value is a configured production environment (exact match)."""
    if prod_envs is None:
        prod_envs = getattr(settings, "SENTRY_PROD_ENVS", "PROD")
    valid = [e.strip() for e in prod_envs.split(",") if e.strip()]
    return value in valid


def upsert_issue_from_normalized(
    normalized: dict, source: str, seeded: bool = False
) -> tuple[SentryIssue, bool]:
    """Create or update SentryIssue from normalized data. Returns (issue, created)."""
    issue, created = SentryIssue.objects.get_or_create(
        sentry_issue_id=normalized["sentry_issue_id"]
    )
    if created:
        issue.project_slug = normalized["project_slug"]
        issue.environment = normalized["environment"]
        issue.title = normalized["title"]
        issue.culprit = normalized["culprit"]
        issue.level = normalized["level"]
        issue.status = normalized["status"]
        issue.first_seen = normalized["first_seen"]
        issue.last_seen = normalized["last_seen"]
        issue.event_count = normalized["event_count"]
        issue.user_count = normalized["user_count"]
        issue.permalink = normalized["permalink"]
        issue.seeded = seeded
        issue.first_detected_via = normalized["first_detected_via"]
        issue.last_source = source
        issue.notify_state = NOTIFY_STATE_PENDING
        issue.save()
        logger.info("Created SentryIssue %s from source=%s", issue.sentry_issue_id, source)
        return issue, True

    # Existing issue: update mutable metadata only
    issue.last_seen = normalized["last_seen"]
    issue.event_count = normalized["event_count"]
    issue.user_count = normalized["user_count"]
    issue.status = normalized["status"]
    issue.last_source = source
    issue.save(
        update_fields=[
            "last_seen",
            "event_count",
            "user_count",
            "status",
            "last_source",
            "updated_at",
        ]
    )
    logger.info("Updated SentryIssue %s from source=%s", issue.sentry_issue_id, source)
    return issue, False


def sanitize_issue_event_for_ai(issue_event: dict) -> dict:
    """Build sanitized event dict for AI consumption, stripping PII."""
    tags = issue_event.get("tags", [])
    safe_tags = [tag for tag in tags if tag.get("key") in SAFE_TAGS]

    return {
        "error_type": extract_error_type(issue_event),
        "error_value": extract_error_value(issue_event),
        "environment": extract_environment(issue_event),
        "platform": issue_event.get("platform", ""),
        "release": issue_event.get("release", ""),
        "frames": extract_stack_frames(issue_event, max_frames=10),
        "tags": safe_tags,
    }


def build_analysis_payload(issue: SentryIssue, sanitized_event: dict) -> dict:
    """Build payload dict for AI analysis."""
    return {
        "issue_id": issue.sentry_issue_id,
        "project": issue.project_slug,
        "title": issue.title,
        "culprit": issue.culprit,
        "level": issue.level,
        "event_summary": sanitized_event,
    }


def _truncate(text: str, max_len: int) -> str:
    """Truncate text to max_len characters, appending ... if truncated."""
    if len(text) > max_len:
        return text[:max_len] + "..."
    return text


def get_active_notification_template(key="telegram_issue_notification"):
    from .models import NotificationTemplate

    try:
        return NotificationTemplate.objects.get(key=key, is_active=True)
    except NotificationTemplate.DoesNotExist:
        return None


CONFIDENCE_LABELS_RU = {
    "low": "низкая",
    "medium": "средняя",
    "high": "высокая",
}


def build_telegram_message_context(issue, run):
    result_json = run.result_json or {}
    input_snapshot = run.input_snapshot_json or {}
    event_summary = input_snapshot.get("event_summary", {})

    confidence_raw = result_json.get("confidence", "") or ""
    confidence = CONFIDENCE_LABELS_RU.get(confidence_raw, confidence_raw)

    analysis_url = ""
    if run.public_report_token and settings.APP_BASE_URL:
        analysis_url = f"{settings.APP_BASE_URL.rstrip('/')}/reports/{run.public_report_token}/"

    return {
        "title": _truncate(issue.title, 160),
        "project": issue.project_slug,
        "level": issue.level,
        "environment": issue.environment,
        "error_type": event_summary.get("error_type", "") or "",
        "error_value": _truncate(event_summary.get("error_value", "") or "", 2000),
        "likely_cause": _truncate(result_json.get("likely_cause", ""), 280),
        "impact": _truncate(result_json.get("impact", ""), 220),
        "next_step": _truncate(result_json.get("next_step", ""), 220),
        "confidence": confidence,
        "confidence_raw": confidence_raw,
        "permalink": issue.permalink,
        "analysis_url": analysis_url,
    }


def render_telegram_message(issue, run):
    template = get_active_notification_template()
    context = build_telegram_message_context(issue, run)

    if template:
        text = template.body_template
        for key, value in context.items():
            text = text.replace(f"{{{{ {key} }}}}", html.escape(str(value)))
            text = text.replace(f"{{{{{key}}}}}", html.escape(str(value)))
        # Clean up remaining unknown placeholders
        text = re.sub(r"\{\{\s*\w+\s*\}\}", "", text)
        # Clean up repeated blank lines
        lines = text.split("\n")
        cleaned = []
        prev_blank = False
        for line in lines:
            is_blank = not line.strip()
            if is_blank and prev_blank:
                continue
            cleaned.append(line)
            prev_blank = is_blank
        text = "\n".join(cleaned).rstrip()
        return text, template.version

    # Builtin fallback (refactored from current format_telegram_message)
    likely_cause = context["likely_cause"]
    impact = context["impact"]
    next_step = context["next_step"]
    confidence = context["confidence"]
    error_type = context["error_type"]
    error_value = context["error_value"]

    lines = [
        "<b>New PROD Sentry issue</b>",
        "",
        f"<b>{html.escape(context['title'])}</b>",
        "",
        f"<code>{html.escape(context['project'])}</code> | <code>{html.escape(context['level'])}</code> | <code>{html.escape(context['environment'])}</code>",
    ]

    if error_type:
        lines.extend(
            [
                "",
                "<b>Error</b>",
                f"<code>{html.escape(error_type)}</code>: {html.escape(error_value)}",
            ]
        )

    lines.extend(
        [
            "",
            "<b>Likely cause</b>",
            html.escape(likely_cause),
            "",
            "<b>Impact</b>",
            html.escape(impact),
            "",
            "<b>Next step</b>",
            html.escape(next_step),
            "",
            f"<b>Confidence:</b> <code>{html.escape(confidence)}</code>",
        ]
    )

    if context["analysis_url"]:
        lines.append(f'<a href="{html.escape(context["analysis_url"])}">Open detailed analysis</a>')

    if context["permalink"]:
        lines.append(f'<a href="{html.escape(context["permalink"])}">Open in Sentry</a>')

    return "\n".join(lines).rstrip(), "builtin-v1"


def format_telegram_message(issue: SentryIssue, run: AnalysisRun) -> str:
    """Build HTML-formatted message for Telegram."""
    text, _ = render_telegram_message(issue, run)
    return text
