"""Database-backed operational cooldown and per-incident alert deduplication."""
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from backend.app.db import connect

logger = logging.getLogger("cyberguard.alerts.cooldown")


class AlertCooldown:
    """Persist successful sends in ``sent_alerts`` and suppress duplicate notifications.

    The transaction-scoped advisory lock serializes concurrent sends for a key. The
    Telegram request runs while holding that lock, so concurrent workers cannot both
    pass the cooldown check for the same category or incident.
    """

    def __init__(self, database_url: str, sender: Callable[[str], bool],
                 cooldown_seconds: int = 600, connection_factory=connect,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.database_url = database_url
        self.sender = sender
        self.cooldown_seconds = cooldown_seconds
        self.connection_factory = connection_factory
        self.clock = clock

    def send_operational(self, alert_type: str, text: str) -> bool:
        """Send an operational alert only when its category cooldown has expired."""
        if alert_type not in {"HTTP_500_BURST", "AI_FAILURES", "BACKEND_DOWN"}:
            raise ValueError("Unsupported operational alert type")
        return self._send(alert_type, alert_type.lower(), text)

    def send_critical(self, *, incident_id: int, text: str) -> bool:
        """Send one Critical alert per incident ID, without category-wide suppression."""
        return self._send("CRITICAL_INCIDENT", f"incident:{incident_id}", text,
                          incident_id=incident_id)

    def _send(self, alert_type: str, alert_key: str, text: str,
              incident_id: Optional[int] = None) -> bool:
        try:
            with self.connection_factory(self.database_url) as connection:
                connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (alert_key,))
                if alert_type == "CRITICAL_INCIDENT":
                    prior = connection.execute(
                        "SELECT 1 FROM sent_alerts WHERE alert_type = %s AND incident_id = %s LIMIT 1",
                        (alert_type, incident_id),
                    ).fetchone()
                else:
                    prior = connection.execute(
                        "SELECT 1 FROM sent_alerts WHERE alert_key = %s "
                        "AND sent_at > %s LIMIT 1",
                        (alert_key, self.clock() - timedelta(seconds=self.cooldown_seconds)),
                    ).fetchone()
                if prior:
                    return False
                if not self.sender(text):
                    return False
                connection.execute(
                    "INSERT INTO sent_alerts (alert_type, alert_key, incident_id) "
                    "VALUES (%s, %s, %s)",
                    (alert_type, alert_key, incident_id),
                )
                return True
        except Exception as error:
            # Error strings can include the database URL; log only the exception class.
            logger.error("Could not check or record alert cooldown (%s)", type(error).__name__)
            return False
