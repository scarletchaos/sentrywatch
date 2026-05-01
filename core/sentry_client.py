import logging
import re

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

# Regex to extract cursor from Link header, e.g.:
# <https://.../api/0/organizations/org/issues/?&cursor=xxx>; rel="next"; results="true"; cursor="xxx"
_LINK_NEXT_CURSOR_RE = re.compile(
    r'<[^>]+>;\s*rel="next"[^,]*;\s*results="true"[^,]*;\s*cursor="([^"]+)"'
)


class SentryClient:
    """Thin HTTP client for the Sentry REST API (v0)."""

    def __init__(self):
        self.base_url = settings.SENTRY_BASE_URL.rstrip("/")
        self.token = settings.SENTRY_API_TOKEN
        self.org = settings.SENTRY_ORG_SLUG
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def _request(self, method, path, params=None, timeout=30):
        """Make an authenticated request to the Sentry API.

        Returns parsed JSON on success, or None on any error.
        """
        url = f"{self.base_url}/api/0{path}"
        try:
            response = requests.request(
                method, url, headers=self.headers, params=params, timeout=timeout
            )
            response.raise_for_status()
            return response
        except requests.exceptions.Timeout:
            logger.warning("Sentry API timeout: %s %s", method, url)
        except requests.exceptions.ConnectionError:
            logger.warning("Sentry API connection error: %s %s", method, url)
        except requests.exceptions.HTTPError as exc:
            logger.warning(
                "Sentry API HTTP error: %s %s -> %s", method, url, exc.response.status_code
            )
        return None

    def list_issues(self, environment=None, status=None, query=None, cursor=None, limit=25):
        """List issues for the organization.

        Returns a tuple of (list_of_issue_dicts, next_cursor_or_None).
        """
        path = f"/organizations/{self.org}/issues/"
        params = {
            "limit": limit,
            "statsPeriod": "",
        }
        if environment is not None:
            params["environment"] = environment
        if status is not None:
            params["status"] = status
        if query is not None:
            params["query"] = query
        if cursor is not None:
            params["cursor"] = cursor

        response = self._request("GET", path, params=params)
        if response is None:
            return [], None

        try:
            data = response.json()
        except ValueError:
            logger.warning("Sentry API returned invalid JSON for list_issues")
            return [], None

        if not isinstance(data, list):
            logger.warning("Sentry API list_issues returned non-list: %s", type(data).__name__)
            return [], None

        next_cursor = None
        link_header = response.headers.get("Link", "")
        if link_header:
            match = _LINK_NEXT_CURSOR_RE.search(link_header)
            if match:
                next_cursor = match.group(1)

        return data, next_cursor

    def get_issue_detail(self, issue_id):
        """Fetch metadata for a single issue."""
        path = f"/organizations/{self.org}/issues/{issue_id}/"
        response = self._request("GET", path)
        if response is None:
            return None
        try:
            return response.json()
        except ValueError:
            logger.warning("Sentry API returned invalid JSON for issue %s", issue_id)
            return None

    def get_recommended_event(self, issue_id, environment=None):
        """Fetch the recommended event for an issue."""
        path = f"/organizations/{self.org}/issues/{issue_id}/events/recommended/"
        params = {}
        if environment is not None:
            params["environment"] = environment
        response = self._request("GET", path, params=params)
        if response is None:
            return None
        try:
            return response.json()
        except ValueError:
            logger.warning("Sentry API returned invalid JSON for recommended event %s", issue_id)
            return None

    def get_latest_event(self, issue_id, environment=None):
        """Fetch the latest event for an issue."""
        path = f"/organizations/{self.org}/issues/{issue_id}/events/latest/"
        params = {}
        if environment is not None:
            params["environment"] = environment
        response = self._request("GET", path, params=params)
        if response is None:
            return None
        try:
            return response.json()
        except ValueError:
            logger.warning("Sentry API returned invalid JSON for latest event %s", issue_id)
            return None

    def get_event_detail(self, issue_id, event_id):
        """Fetch a specific event by ID."""
        path = f"/organizations/{self.org}/issues/{issue_id}/events/{event_id}/"
        response = self._request("GET", path)
        if response is None:
            return None
        try:
            return response.json()
        except ValueError:
            logger.warning(
                "Sentry API returned invalid JSON for event %s of issue %s", event_id, issue_id
            )
            return None

    def get_representative_event(self, issue_id, environment=None):
        """Fetch the best representative event: recommended, falling back to latest."""
        event = self.get_recommended_event(issue_id, environment=environment)
        if event is not None:
            return event
        return self.get_latest_event(issue_id, environment=environment)

    def list_unresolved_issues(self, environment=None, limit=100):
        """Return the first page of unresolved issues."""
        issues, _ = self.list_issues(environment=environment, status="unresolved", limit=limit)
        return issues

    def list_recent_issues(self, environment=None, days=7, limit=100):
        """Return the first page of issues created within the last N days."""
        issues, _ = self.list_issues(environment=environment, query=f"age:-{days}d", limit=limit)
        return issues
