import logging

from django.conf import settings
from django.core.management.base import BaseCommand

from ...constants import NOTIFY_STATE_SUPPRESSED, SOURCE_BACKFILL
from ...sentry_client import SentryClient
from ...services import normalize_issue, upsert_issue_from_normalized

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Backfill unresolved and recent PROD Sentry issues into local DB with seeded=True"

    def handle(self, *args, **options):
        client = SentryClient()
        days = getattr(settings, "SENTRY_BACKFILL_DAYS", 7)

        logger.info("Starting backfill: unresolved + last %sd PROD issues", days)

        unresolved = client.list_unresolved_issues(environment="PROD", limit=100)
        recent = client.list_recent_issues(environment="PROD", days=days, limit=100)

        issue_ids = set()
        for issue in unresolved + recent:
            issue_ids.add(issue["id"])

        logger.info("Found %s unique issues to seed", len(issue_ids))

        created_count = 0
        for issue_id in issue_ids:
            issue_detail = client.get_issue_detail(issue_id)
            if issue_detail is None:
                logger.warning("Failed to fetch detail for issue %s, skipping", issue_id)
                continue

            event = client.get_representative_event(issue_id, environment="PROD")
            if event is None:
                logger.warning("Failed to fetch event for issue %s, skipping", issue_id)
                continue

            normalized = normalize_issue(issue_detail, event, SOURCE_BACKFILL)
            issue, created = upsert_issue_from_normalized(normalized, SOURCE_BACKFILL, seeded=True)

            if created:
                issue.notify_state = NOTIFY_STATE_SUPPRESSED
                issue.save(update_fields=["notify_state"])
                created_count += 1
                logger.info("Seeded issue %s", issue_id)
            else:
                logger.info("Issue %s already exists, skipping", issue_id)

        logger.info("Backfill complete. Seeded %s new issues.", created_count)
