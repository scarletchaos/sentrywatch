import json
import logging

from django.conf import settings
from django.http import HttpResponseForbidden, HttpResponseNotFound, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt

from .constants import ANALYSIS_STATUS_COMPLETED, SOURCE_WEBHOOK, TRIGGER_NEW_ISSUE
from .models import AnalysisRun, WebhookReceipt
from .services import compute_payload_hash, extract_issue_webhook_payload, verify_sentry_signature
from .tasks import process_sentry_issue

logger = logging.getLogger(__name__)


@csrf_exempt
def sentry_webhook(request):
    """Handle incoming Sentry webhook POST requests."""
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed"}, status=405)

    signature = request.headers.get("X-Sentry-Hook-Signature", "")
    request_id = request.headers.get("X-Sentry-Hook-Request-ID", "")
    resource = request.headers.get("X-Sentry-Hook-Resource", "")
    raw_body = request.body

    try:
        payload_hash = compute_payload_hash(raw_body)

        # Deduplication check
        if WebhookReceipt.objects.filter(payload_hash=payload_hash).exists():
            return JsonResponse({"ok": True}, status=200)

        # Signature verification
        if not verify_sentry_signature(raw_body, signature, settings.SENTRY_WEBHOOK_SECRET):
            return HttpResponseForbidden("Invalid signature")

        # Only handle issue webhooks
        if resource != "issue":
            return JsonResponse({"ok": True}, status=200)

        # Parse JSON payload
        try:
            payload = json.loads(raw_body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        # Extract issue data
        issue_data = extract_issue_webhook_payload(payload)
        if issue_data is None:
            return JsonResponse({"ok": True}, status=200)

        issue_id = issue_data.get("id")
        if not issue_id:
            return JsonResponse({"ok": True}, status=200)

        # Save receipt
        WebhookReceipt.objects.create(
            request_id=request_id,
            payload_hash=payload_hash,
            event_type="issue",
            processed=False,
        )

        # Enqueue processing task
        process_sentry_issue.delay(
            issue_id, source=SOURCE_WEBHOOK, seeded=False, trigger=TRIGGER_NEW_ISSUE
        )

        return JsonResponse({"ok": True}, status=202)

    except Exception:
        logger.exception("Unexpected error in sentry_webhook")
        return JsonResponse({"error": "Internal error"}, status=500)


def analysis_report(request, token):
    """Render a public HTML report for a completed analysis run."""
    try:
        run = AnalysisRun.objects.select_related("issue").get(public_report_token=token)
    except AnalysisRun.DoesNotExist:
        return HttpResponseNotFound("Report not found.")

    if run.status != ANALYSIS_STATUS_COMPLETED:
        return HttpResponseNotFound("Report not available yet.")

    return render(
        request,
        "core/analysis_report.html",
        {
            "issue": run.issue,
            "run": run,
            "result": run.result_json or {},
            "input_snapshot": run.input_snapshot_json or {},
        },
    )
