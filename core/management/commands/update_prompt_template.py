"""
Update the active sentry_issue_analysis prompt template to version 3 with rich schema.
"""

import json

from django.core.management.base import BaseCommand

from core.models import PromptTemplate


RICH_SYSTEM_PROMPT = (
    "You are an expert Sentry issue analyzer. Analyze the provided error data "
    "and return ONLY valid JSON with no markdown formatting, no code blocks, "
    "and no extra text."
)

RICH_SCHEMA = {
    "summary": "string - brief description of the error (1-2 sentences)",
    "likely_cause": "string - most probable root cause (2-3 sentences)",
    "impact": "string - severity and scope of the issue (2-3 sentences)",
    "next_step": "string - recommended immediate action (1-2 sentences)",
    "confidence": "low|medium|high - your certainty level",
    "executive_summary": "string - high-level overview for non-technical readers (3-4 sentences)",
    "technical_root_cause": "string - detailed technical explanation (4-6 sentences)",
    "evidence": "list of strings - specific facts from the data supporting the analysis (3-5 bullet points)",
    "affected_scope": "string - what parts of the system are affected (2-3 sentences)",
    "recommended_fix": "string - concrete fix or mitigation (3-5 sentences)",
    "verification_steps": "list of strings - steps to confirm the fix works (2-4 items)",
    "monitoring_checks": "list of strings - metrics or alerts to watch (2-4 items)",
}

RICH_USER_PROMPT = (
    "Analyze the following Sentry error data and return a JSON object "
    "matching this exact schema:\n\n"
    f"{json.dumps(RICH_SCHEMA, indent=2)}\n\n"
    "Requirements:\n"
    "- Be thorough and detailed for the report sections\n"
    "- Be concise for summary, likely_cause, impact, next_step\n"
    "- Do not invent facts not present in the data\n"
    "- Express uncertainty explicitly using the confidence field\n"
    "- Evidence must cite specific data points from the Sentry payload\n"
    "- Return ONLY valid JSON, no markdown, no code blocks, no extra text\n\n"
    "Sentry data:\n{{ payload_json }}"
)


class Command(BaseCommand):
    help = "Update active sentry_issue_analysis prompt to rich schema v3"

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would change without applying",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]

        # Deactivate current active template
        current = PromptTemplate.objects.filter(key="sentry_issue_analysis", is_active=True).first()
        if current:
            if dry_run:
                self.stdout.write(
                    self.style.WARNING(
                        f"Would deactivate: {current.key} v{current.version} (id={current.id})"
                    )
                )
            else:
                current.is_active = False
                current.save()
                self.stdout.write(
                    self.style.SUCCESS(f"Deactivated: {current.key} v{current.version}")
                )

        # Update existing template or create new one
        existing = PromptTemplate.objects.filter(key="sentry_issue_analysis").first()
        if dry_run:
            if existing:
                self.stdout.write(
                    self.style.WARNING(
                        f"Would update: {existing.key} v{existing.version} -> v3 (rich schema)"
                    )
                )
            else:
                self.stdout.write(
                    self.style.WARNING("Would create: sentry_issue_analysis v3 (rich schema)")
                )
        else:
            if existing:
                existing.version = "3"
                existing.system_prompt = RICH_SYSTEM_PROMPT
                existing.user_prompt_template = RICH_USER_PROMPT
                existing.is_active = True
                existing.notes = (
                    "Rich schema with executive_summary, technical_root_cause, evidence, etc."
                )
                existing.save()
                self.stdout.write(
                    self.style.SUCCESS(f"Updated active prompt: {existing.key} v{existing.version}")
                )
            else:
                new_template = PromptTemplate.objects.create(
                    key="sentry_issue_analysis",
                    version="3",
                    system_prompt=RICH_SYSTEM_PROMPT,
                    user_prompt_template=RICH_USER_PROMPT,
                    is_active=True,
                    notes="Rich schema with executive_summary, technical_root_cause, evidence, etc.",
                )
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Created active prompt: {new_template.key} v{new_template.version}"
                    )
                )

        self.stdout.write(self.style.SUCCESS("Done!"))
