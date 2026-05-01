import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


class TelegramClientError(Exception):
    pass


class TelegramClient:
    def __init__(self):
        self.token = settings.TELEGRAM_BOT_TOKEN
        self.chat_id = settings.TELEGRAM_CHAT_ID

    def send_message(self, text: str) -> dict:
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        body = {
            "chat_id": self.chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": False,
        }
        headers = {"Content-Type": "application/json"}

        try:
            response = requests.post(url, headers=headers, json=body, timeout=30)
            response.raise_for_status()
        except requests.exceptions.Timeout:
            logger.error("Telegram request timed out")
            raise TelegramClientError("Request failed")
        except requests.exceptions.ConnectionError:
            logger.error("Telegram request connection error")
            raise TelegramClientError("Request failed")
        except requests.exceptions.HTTPError:
            logger.error("Telegram request HTTP error: %s", response.status_code)
            raise TelegramClientError(f"HTTP {response.status_code}: {response.text}")

        try:
            return response.json()
        except requests.exceptions.JSONDecodeError as e:
            logger.error("Telegram response JSON decode failed: %s", e)
            raise TelegramClientError("Invalid JSON response")
