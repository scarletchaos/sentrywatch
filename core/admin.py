from django.contrib import admin

from .models import AnalysisRun, PollerCursor, SentryIssue, TelegramDelivery, WebhookReceipt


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
        "created_at",
    )


@admin.register(AnalysisRun)
class AnalysisRunAdmin(admin.ModelAdmin):
    list_filter = ("status", "delivery_mode", "trigger")
    list_display = ("issue", "trigger", "status", "delivery_mode", "created_at")
    search_fields = ("issue__sentry_issue_id", "issue__title")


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
    list_display = ("analysis_run", "chat_id", "status", "created_at")
    search_fields = ("analysis_run__issue__sentry_issue_id",)
