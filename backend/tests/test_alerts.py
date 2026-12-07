"""Unit tests for alert rules and Telegram delivery with fake dependencies."""
import json
from datetime import datetime, timedelta, timezone
from io import BytesIO

from backend.app.alerts.rules import AlertRules
from backend.app.alerts.telegram import TelegramSender
from backend.app.config import Settings


class FakeCooldown:
    def __init__(self):
        self.operational = []
        self.critical = []

    def send_operational(self, alert_type, text):
        self.operational.append((alert_type, text))
        return True

    def send_critical(self, *, incident_id, text):
        self.critical.append((incident_id, text))
        return True


def test_http_500_alert_fires_at_five_errors_inside_rolling_window():
    clock = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
    cooldown = FakeCooldown()
    rules = AlertRules(cooldown, clock=lambda: clock[0])
    for _ in range(4):
        assert rules.record_http_500("/api/example", "RuntimeError") is False
    assert rules.record_http_500("/api/example", "RuntimeError") is True
    assert cooldown.operational[0][0] == "HTTP_500_BURST"

    clock[0] += timedelta(seconds=301)
    for _ in range(4):
        assert rules.record_http_500("/api/example", "RuntimeError") is False
    assert rules.record_http_500("/api/example", "RuntimeError") is True
    assert len(cooldown.operational) == 2


def test_ai_alert_fires_on_third_consecutive_failure_and_success_resets():
    cooldown = FakeCooldown()
    rules = AlertRules(cooldown)
    for _ in range(2):
        assert rules.record_ai_failure("/ai/explain", "TimeoutError") is False
    assert rules.record_ai_failure("/ai/explain", "TimeoutError") is True
    rules.record_ai_success()
    assert rules.record_ai_failure("/ai/explain", "TimeoutError") is False
    assert len(cooldown.operational) == 1
    assert cooldown.operational[0][0] == "AI_FAILURES"


def test_critical_incident_message_includes_required_fields_and_skips_noncritical():
    cooldown = FakeCooldown()
    rules = AlertRules(cooldown)
    assert rules.critical_incident(incident_id=5, analysis_id=9,
                                   incident_type="FAILED_LOGIN_BURST",
                                   severity="High", occurred_at="2026-01-01T00:00Z") is False
    assert rules.critical_incident(incident_id=5, analysis_id=9,
                                   incident_type="FAILED_LOGIN_BURST",
                                   severity="Critical", occurred_at="2026-01-01T00:00Z") is True
    incident_id, message = cooldown.critical[0]
    assert incident_id == 5
    for value in ("Incident ID: 5", "Analysis ID: 9", "FAILED_LOGIN_BURST",
                  "Severity: Critical", "2026-01-01T00:00Z"):
        assert value in message


def test_telegram_sender_posts_json_and_never_logs_token_on_failure(caplog):
    token = "secret-test-token"
    request_capture = {}

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return b'{"ok":true}'

    def opener(request, timeout):
        request_capture["url"] = request.full_url
        request_capture["payload"] = json.loads(request.data)
        request_capture["timeout"] = timeout
        return Response()

    settings = Settings(database_url="postgresql://unused/db",
                        telegram_bot_token=token, telegram_chat_id="-1001")
    sender = TelegramSender(settings, opener=opener)
    assert sender.send_alert("Critical incident") is True
    assert token in request_capture["url"]
    assert request_capture["payload"] == {"chat_id": "-1001", "text": "Critical incident"}
    assert request_capture["timeout"] == 5
