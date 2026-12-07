"""Alert rules for Critical incidents, repeated HTTP 500s and AI failures."""
from collections import deque
from datetime import datetime, timezone
import logging
from threading import Lock
from typing import Callable, Deque, Optional

from backend.app.alerts.cooldown import AlertCooldown

logger = logging.getLogger("cyberguard.alerts.rules")


class AlertRules:
    HTTP_500_THRESHOLD = 5
    HTTP_500_WINDOW_SECONDS = 300
    AI_FAILURE_THRESHOLD = 3

    def __init__(self, cooldown: AlertCooldown,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self.cooldown = cooldown
        self.clock = clock
        self._http_500_times: Deque[datetime] = deque()
        self._consecutive_ai_failures = 0
        self._lock = Lock()

    def critical_incident(self, *, incident_id: int, analysis_id: int,
                          incident_type: str, severity: str, occurred_at: str) -> bool:
        """Notify once for a newly detected Critical incident."""
        if severity != "Critical":
            return False
        message = (
            "CyberGuard Critical incident\n"
            f"Incident ID: {incident_id}\nAnalysis ID: {analysis_id}\n"
            f"Type: {incident_type}\nSeverity: {severity}\nTime: {occurred_at}"
        )
        return self.cooldown.send_critical(incident_id=incident_id, text=message)

    def record_http_500(self, endpoint: str, error_type: str) -> bool:
        """Count unhandled 500s in a rolling five-minute window and alert at five."""
        now = self.clock()
        with self._lock:
            cutoff = now.timestamp() - self.HTTP_500_WINDOW_SECONDS
            while self._http_500_times and self._http_500_times[0].timestamp() <= cutoff:
                self._http_500_times.popleft()
            self._http_500_times.append(now)
            count = len(self._http_500_times)
        logger.error("Unhandled 500 observed: endpoint=%s error_type=%s count_5m=%d",
                     endpoint, error_type, count)
        if count < self.HTTP_500_THRESHOLD:
            return False
        message = ("CyberGuard backend error burst\n"
                   f"At least {self.HTTP_500_THRESHOLD} unhandled errors in 5 minutes.\n"
                   f"Latest endpoint: {endpoint}\nLatest error type: {error_type}")
        return self.cooldown.send_operational("HTTP_500_BURST", message)

    def record_ai_failure(self, endpoint: str, error_type: str) -> bool:
        """Alert on the third consecutive AI failure; a success resets the sequence."""
        with self._lock:
            self._consecutive_ai_failures += 1
            count = self._consecutive_ai_failures
        logger.error("AI request failed: endpoint=%s error_type=%s consecutive=%d",
                     endpoint, error_type, count)
        if count != self.AI_FAILURE_THRESHOLD:
            return False
        message = ("CyberGuard AI failure alert\n"
                   f"{count} consecutive AI requests failed.\n"
                   f"Latest endpoint: {endpoint}\nLatest error type: {error_type}")
        return self.cooldown.send_operational("AI_FAILURES", message)

    def record_ai_success(self) -> None:
        with self._lock:
            self._consecutive_ai_failures = 0
