from datetime import timedelta

from django.contrib import admin, messages
from django.http import HttpResponseRedirect
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import mark_safe

from .constants import ANALYSIS_STATUS_FAILED, ANALYSIS_STATUS_PENDING
from .models import (
    AnalysisRun,
    NotificationTemplate,
    PollerCursor,
    PromptTemplate,
    SentryIssue,
    TelegramDelivery,
    WebhookReceipt,
)
from .services import render_telegram_message
from .tasks import reanalyze_sentry_issue, send_telegram_notification


@admin.register(SentryIssue)
class SentryIssueAdmin(admin.ModelAdmin):
    search_fields = ("sentry_issue_id", "title", "project_slug")
    list_filter = (
        "environment",
        "status",
        "seeded",
        "notify_state",
        "first_detected_via",
    )
    list_display = (
        "sentry_issue_id",
        "project_slug",
        "environment",
        "status",
        "seeded",
        "notify_state",
        "latest_ai_title",
        "created_at",
    )
    readonly_fields = (
        "analyzed_at",
        "telegram_sent_at",
        "latest_prompt_version",
        "latest_telegram_preview",
        "latest_report_link",
        "latest_ai_title",
    )
    change_form_template = "admin/core/sentryissue/change_form.html"

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                "<path:object_id>/run-analysis/",
                self.admin_site.admin_view(self.run_analysis_view),
                name="core_sentryissue_run_analysis",
            ),
            path(
                "<path:object_id>/run-analysis-send/",
                self.admin_site.admin_view(self.run_analysis_and_send_view),
                name="core_sentryissue_run_analysis_send",
            ),
            path(
                "<path:object_id>/send-latest-notification/",
                self.admin_site.admin_view(self.send_latest_notification_view),
                name="core_sentryissue_send_latest_notification",
            ),
        ]
        return custom_urls + urls

    def _has_active_analysis(self, issue):
        """Return True if there is a pending or recently failed analysis run."""
        recent_cutoff = timezone.now() - timedelta(hours=1)
        return issue.analysis_runs.filter(
            status__in=[ANALYSIS_STATUS_PENDING, ANALYSIS_STATUS_FAILED],
            created_at__gte=recent_cutoff,
        ).exists()

    def run_analysis_view(self, request, object_id):
        issue = self.get_object(request, object_id)
        if issue is None:
            messages.error(request, "Issue not found.")
            return HttpResponseRedirect(reverse("admin:core_sentryissue_changelist"))
        if self._has_active_analysis(issue):
            messages.warning(
                request,
                f"Issue {issue.sentry_issue_id} already has an active analysis run. "
                "Skipping duplicate enqueue.",
            )
            return HttpResponseRedirect(reverse("admin:core_sentryissue_change", args=[object_id]))
        reanalyze_sentry_issue.delay(
            issue.sentry_issue_id, trigger="admin_reanalyze", send_notification=False
        )
        messages.success(request, f"Analysis queued for issue {issue.sentry_issue_id}.")
        return HttpResponseRedirect(reverse("admin:core_sentryissue_change", args=[object_id]))

    def run_analysis_and_send_view(self, request, object_id):
        issue = self.get_object(request, object_id)
        if issue is None:
            messages.error(request, "Issue not found.")
            return HttpResponseRedirect(reverse("admin:core_sentryissue_changelist"))
        if self._has_active_analysis(issue):
            messages.warning(
                request,
                f"Issue {issue.sentry_issue_id} already has an active analysis run. "
                "Skipping duplicate enqueue.",
            )
            return HttpResponseRedirect(reverse("admin:core_sentryissue_change", args=[object_id]))
        reanalyze_sentry_issue.delay(
            issue.sentry_issue_id, trigger="admin_reanalyze", send_notification=True
        )
        messages.success(
            request, f"Analysis + notification queued for issue {issue.sentry_issue_id}."
        )
        return HttpResponseRedirect(reverse("admin:core_sentryissue_change", args=[object_id]))

    def send_latest_notification_view(self, request, object_id):
        issue = self.get_object(request, object_id)
        if issue is None:
            messages.error(request, "Issue not found.")
            return HttpResponseRedirect(reverse("admin:core_sentryissue_changelist"))
        latest_run = issue.analysis_runs.filter(status="completed").first()
        if not latest_run:
            messages.error(request, "No completed analysis found for this issue.")
            return HttpResponseRedirect(reverse("admin:core_sentryissue_change", args=[object_id]))
        send_telegram_notification.delay(latest_run.id)
        messages.success(
            request, f"Telegram notification queued for issue {issue.sentry_issue_id}."
        )
        return HttpResponseRedirect(reverse("admin:core_sentryissue_change", args=[object_id]))

    def latest_telegram_preview(self, obj):
        latest_run = obj.analysis_runs.filter(status="completed").first()
        if not latest_run:
            return "No completed analysis yet."
        text, version = render_telegram_message(obj, latest_run)
        return mark_safe(
            f"<pre style='white-space: pre-wrap;'>{text}</pre><br><small>Template: {version}</small>"
        )

    latest_telegram_preview.short_description = "Latest Telegram Preview"

    def latest_prompt_version(self, obj):
        latest_run = obj.analysis_runs.filter(status="completed").first()
        if not latest_run:
            return "No completed analysis yet."
        return latest_run.prompt_version or "unknown"

    latest_prompt_version.short_description = "Latest Prompt Version"

    def latest_report_link(self, obj):
        latest_run = obj.analysis_runs.filter(status="completed").first()
        if not latest_run or not latest_run.public_report_token:
            return "No completed analysis yet."
        from django.conf import settings

        url = f"{settings.APP_BASE_URL.rstrip('/')}/reports/{latest_run.public_report_token}/"
        return mark_safe(f'<a href="{url}" target="_blank">{url}</a>')

    latest_report_link.short_description = "Latest Report Link"

    def latest_ai_title(self, obj):
        latest_run = obj.analysis_runs.filter(status="completed").first()
        if not latest_run:
            return "No completed analysis yet."
        ai_title = latest_run.result_json.get("generated_title", "")
        if ai_title:
            return ai_title
        return "No AI title available."

    latest_ai_title.short_description = "Latest AI Title"


@admin.register(AnalysisRun)
class AnalysisRunAdmin(admin.ModelAdmin):
    list_filter = ("status", "delivery_mode", "trigger")
    list_display = ("issue", "trigger", "status", "delivery_mode", "prompt_version", "created_at")
    search_fields = ("issue__sentry_issue_id", "issue__title")
    readonly_fields = (
        "telegram_preview",
        "public_report_link",
        "created_at",
        "updated_at",
    )
    change_form_template = "admin/core/analysisrun/change_form.html"

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                "<path:object_id>/send-notification/",
                self.admin_site.admin_view(self.send_notification_view),
                name="core_analysisrun_send_notification",
            ),
        ]
        return custom_urls + urls

    def send_notification_view(self, request, object_id):
        run = self.get_object(request, object_id)
        if run is None:
            messages.error(request, "Analysis run not found.")
            return HttpResponseRedirect(reverse("admin:core_analysisrun_changelist"))
        if run.status != "completed":
            messages.error(request, "Analysis must be completed before sending notification.")
            return HttpResponseRedirect(reverse("admin:core_analysisrun_change", args=[object_id]))
        send_telegram_notification.delay(run.id)
        messages.success(request, f"Telegram notification queued for run {run.id}.")
        return HttpResponseRedirect(reverse("admin:core_analysisrun_change", args=[object_id]))

    def telegram_preview(self, obj):
        if obj.status != "completed":
            return "Analysis not yet completed."
        text, version = render_telegram_message(obj.issue, obj)
        return mark_safe(
            f"<pre style='white-space: pre-wrap;'>{text}</pre><br><small>Template: {version}</small>"
        )

    telegram_preview.short_description = "Telegram Preview"

    def public_report_link(self, obj):
        if not obj.public_report_token:
            return "No report token."
        from django.conf import settings

        url = f"{settings.APP_BASE_URL.rstrip('/')}/reports/{obj.public_report_token}/"
        return mark_safe(f'<a href="{url}" target="_blank">{url}</a>')

    public_report_link.short_description = "Public Report Link"


@admin.register(NotificationTemplate)
class NotificationTemplateAdmin(admin.ModelAdmin):
    list_display = ("key", "version", "is_active", "updated_at")
    list_filter = ("key", "is_active")
    search_fields = ("key", "version")
    readonly_fields = ("created_at", "updated_at")


@admin.register(WebhookReceipt)
class WebhookReceiptAdmin(admin.ModelAdmin):
    list_filter = ("processed", "event_type")
    list_display = ("request_id", "event_type", "processed", "received_at")
    search_fields = ("request_id", "payload_hash")


@admin.register(PollerCursor)
class PollerCursorAdmin(admin.ModelAdmin):
    list_display = ("name", "cursor_value", "updated_at")


@admin.register(TelegramDelivery)
class TelegramDeliveryAdmin(admin.ModelAdmin):
    list_filter = ("status",)
    list_display = ("analysis_run", "chat_id", "status", "template_version", "created_at")
    search_fields = ("analysis_run__issue__sentry_issue_id",)


@admin.register(PromptTemplate)
class PromptTemplateAdmin(admin.ModelAdmin):
    list_display = ("key", "version", "is_active", "updated_at")
    list_filter = ("key", "is_active")
    search_fields = ("key", "version")
    readonly_fields = ("created_at", "updated_at")
