"""Poll the API health endpoint and alert after three consecutive failures.

Run from the project root with ``python -m monitoring.health_checker``. Set
``CYBERGUARD_HEALTH_URL`` when monitoring a server on another machine.
"""
import logging
import os
import time
from datetime import datetime, timezone
from typing import Callable, Optional
from urllib.request import Request, urlopen

from backend.app.alerts.telegram import TelegramSender

logger = logging.getLogger("cyberguard.monitoring.health_checker")


def probe_health(url: str, timeout_seconds: float = 5) -> bool:
    """Return True only for an HTTP 200 health response; never expose response data."""
    request = Request(url, headers={"Accept": "application/json"})
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            return response.status == 200
    except Exception as error:
        logger.warning("Health probe failed (%s)", type(error).__name__)
        return False


class HealthChecker:
    def __init__(self, probe: Callable[[], bool], send_alert: Callable[[str], bool], *,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 failure_threshold: int = 3, cooldown_seconds: int = 600):
        self.probe = probe
        self.send_alert = send_alert
        self.clock = clock
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.consecutive_failures = 0
        self.last_alert_at: Optional[datetime] = None

    def check_once(self) -> bool:
        """Probe once; return the health result, sending at most one alert per cooldown."""
        try:
            healthy = bool(self.probe())
        except Exception as error:
            logger.warning("Health probe failed (%s)", type(error).__name__)
            healthy = False
        if healthy:
            if self.consecutive_failures:
                logger.info("CyberGuard health check recovered")
            self.consecutive_failures = 0
            return True

        self.consecutive_failures += 1
        logger.warning("CyberGuard health check failed (%d consecutive)",
                       self.consecutive_failures)
        if self.consecutive_failures < self.failure_threshold:
            return False
        now = self.clock()
        if (self.last_alert_at is not None and
                (now - self.last_alert_at).total_seconds() < self.cooldown_seconds):
            return False
        self.send_alert(
            "CyberGuard health check failed: the backend has missed "
            f"{self.failure_threshold} consecutive checks."
        )
        # Rate-limit even failed deliveries so an unavailable Telegram API cannot
        # cause the checker to post on every 60-second poll.
        self.last_alert_at = now
        return False


def main() -> None:
    url = os.getenv("CYBERGUARD_HEALTH_URL", "http://127.0.0.1:8000/health")
    sender = TelegramSender.from_environment()
    checker = HealthChecker(
        lambda: probe_health(url, timeout_seconds=5), sender.send_alert,
    )
    logger.info("Monitoring %s every 60 seconds", url)
    while True:
        checker.check_once()
        time.sleep(60)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s | %(levelname)s | %(message)s")
    main()
