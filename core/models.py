import uuid

from django.db import models


class SentryIssue(models.Model):
    sentry_issue_id = models.CharField(max_length=64, unique=True, db_index=True)
    project_slug = models.CharField(max_length=128, blank=True)
    environment = models.CharField(max_length=64, blank=True)
    title = models.TextField(blank=True)
    culprit = models.TextField(blank=True)
    level = models.CharField(max_length=32, blank=True)
    status = models.CharField(max_length=32, blank=True)
    first_seen = models.DateTimeField(null=True, blank=True)
    last_seen = models.DateTimeField(null=True, blank=True)
    event_count = models.PositiveIntegerField(default=0)
    user_count = models.PositiveIntegerField(default=0)
    permalink = models.URLField(blank=True)
    seeded = models.BooleanField(default=False)
    first_detected_via = models.CharField(max_length=32, blank=True)
    last_source = models.CharField(max_length=32, blank=True)
    notify_state = models.CharField(max_length=32, default="pending")
    analyzed_at = models.DateTimeField(null=True, blank=True)
    telegram_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status"]),
            models.Index(fields=["environment"]),
            models.Index(fields=["seeded"]),
            models.Index(fields=["notify_state"]),
        ]

    def __str__(self):
        return f"SentryIssue({self.sentry_issue_id})"


class AnalysisRun(models.Model):
    issue = models.ForeignKey(SentryIssue, on_delete=models.CASCADE, related_name="analysis_runs")
    public_report_token = models.UUIDField(
        default=uuid.uuid4, editable=False, unique=True, db_index=True
    )
    trigger = models.CharField(max_length=64, blank=True)
    delivery_mode = models.CharField(max_length=32, blank=True)
    status = models.CharField(max_length=32, default="pending")
    model = models.CharField(max_length=128, blank=True)
    prompt_version = models.CharField(max_length=32, blank=True)
    input_snapshot_json = models.JSONField(default=dict, blank=True)
    result_json = models.JSONField(default=dict, blank=True)
    error_summary = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"AnalysisRun({self.id}, issue={self.issue_id})"


class WebhookReceipt(models.Model):
    request_id = models.CharField(max_length=128, blank=True, db_index=True)
    payload_hash = models.CharField(max_length=64, blank=True, db_index=True)
    event_type = models.CharField(max_length=64, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    processed = models.BooleanField(default=False)
    error_summary = models.TextField(blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["request_id"]),
            models.Index(fields=["payload_hash"]),
        ]

    def __str__(self):
        return f"WebhookReceipt({self.request_id or self.id})"


class PollerCursor(models.Model):
    name = models.CharField(max_length=64, unique=True)
    cursor_value = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"PollerCursor({self.name})"


class TelegramDelivery(models.Model):
    analysis_run = models.ForeignKey(
        AnalysisRun, on_delete=models.CASCADE, related_name="telegram_deliveries"
    )
    chat_id = models.CharField(max_length=128, blank=True)
    status = models.CharField(max_length=32, default="pending")
    telegram_message_id = models.CharField(max_length=128, blank=True)
    message_text = models.TextField(blank=True)
    error_summary = models.TextField(blank=True)
    template_version = models.CharField(max_length=32, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"TelegramDelivery({self.id}, run={self.analysis_run_id})"


class NotificationTemplate(models.Model):
    key = models.CharField(max_length=64, unique=True)
    version = models.CharField(max_length=32)
    body_template = models.TextField()
    is_active = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["key"],
                condition=models.Q(is_active=True),
                name="unique_active_notification_template_per_key",
            )
        ]

    def __str__(self):
        return f"NotificationTemplate({self.key} v{self.version})"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.is_active:
            import re

            if "{{ likely_cause }}" not in self.body_template:
                raise ValidationError(
                    {"body_template": "Must contain {{ likely_cause }} placeholder"}
                )

            title_placeholders = ["{{ title }}", "{{ generated_title }}"]
            if not any(ph in self.body_template for ph in title_placeholders):
                raise ValidationError(
                    {
                        "body_template": "Must contain {{ title }} or {{ generated_title }} placeholder"
                    }
                )

            found = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", self.body_template))
            allowed = {
                "title",
                "generated_title",
                "project",
                "level",
                "environment",
                "error_type",
                "error_value",
                "likely_cause",
                "impact",
                "next_step",
                "confidence",
                "confidence_raw",
                "permalink",
                "analysis_url",
            }
            unknown = found - allowed
            if unknown:
                raise ValidationError(
                    {"body_template": f"Unknown placeholders: {', '.join(unknown)}"}
                )


class PromptTemplate(models.Model):
    key = models.CharField(max_length=64, unique=True)
    version = models.CharField(max_length=32)
    system_prompt = models.TextField()
    user_prompt_template = models.TextField()
    is_active = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["key"],
                condition=models.Q(is_active=True),
                name="unique_active_prompt_per_key",
            )
        ]

    def __str__(self):
        return f"PromptTemplate({self.key} v{self.version})"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.is_active and "{{ payload_json }}" not in self.user_prompt_template:
            raise ValidationError(
                {"user_prompt_template": "Must contain {{ payload_json }} placeholder"}
            )
