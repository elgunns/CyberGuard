"""Small Telegram Bot API client. Credentials are never included in log messages."""
import json
import logging
import os
from pathlib import Path
from typing import Callable, Optional
from urllib.error import URLError
from urllib.request import Request, urlopen

from dotenv import dotenv_values

from backend.app.config import DEFAULT_ENV_FILE, Settings

logger = logging.getLogger("cyberguard.alerts.telegram")


class TelegramSender:
    def __init__(self, settings: Optional[Settings] = None, *, token: Optional[str] = None,
                 chat_id: Optional[str] = None, timeout_seconds: float = 5,
                 opener: Optional[Callable] = None):
        self._token = settings.telegram_bot_token if settings is not None else token
        self._chat_id = settings.telegram_chat_id if settings is not None else chat_id
        self._timeout = timeout_seconds
        self._opener = opener or urlopen

    @classmethod
    def from_environment(cls, env_file: Optional[Path] = DEFAULT_ENV_FILE) -> "TelegramSender":
        """Load only Telegram settings, so the remote checker needs no database secret."""
        file_values = dotenv_values(env_file) if env_file is not None and env_file.exists() else {}
        token = os.environ.get("TELEGRAM_BOT_TOKEN") or file_values.get("TELEGRAM_BOT_TOKEN")
        chat_id = os.environ.get("TELEGRAM_CHAT_ID") or file_values.get("TELEGRAM_CHAT_ID")
        return cls(token=token, chat_id=chat_id)

    def send_alert(self, text: str) -> bool:
        """Send a plain-text alert; return False on missing configuration or API errors."""
        if not self._token or not self._chat_id:
            logger.warning("Telegram alert not sent: bot token or chat ID is not configured")
            return False

        url = f"https://api.telegram.org/bot{self._token}/sendMessage"
        payload = json.dumps({"chat_id": self._chat_id, "text": text}).encode("utf-8")
        request = Request(url, data=payload, headers={"Content-Type": "application/json"})
        try:
            with self._opener(request, timeout=self._timeout) as response:
                result = json.loads(response.read().decode("utf-8"))
            if response.status == 200 and result.get("ok") is True:
                return True
            logger.warning("Telegram rejected an alert (HTTP %s)", response.status)
        except (URLError, TimeoutError, OSError, ValueError) as error:
            # Do not log exception text: URL errors can include the bot token URL.
            logger.warning("Telegram alert delivery failed (%s)", type(error).__name__)
        return False
