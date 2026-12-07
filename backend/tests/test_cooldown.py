"""Unit tests for alert cooldown behavior; Telegram and PostgreSQL are faked."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from backend.app.alerts.cooldown import AlertCooldown


class FakeClock:
    def __init__(self):
        self.value = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += timedelta(seconds=seconds)


class FakeDatabase:
    def __init__(self, clock):
        self.clock = clock
        self.rows = []

    @contextmanager
    def connect(self, _url):
        database = self

        class Connection:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def execute(self, query, params=()):
                if "pg_advisory_xact_lock" in query:
                    return self
                if query.startswith("SELECT 1") and "incident_id" in query:
                    alert_type, incident_id = params
                    found = any(r[0] == alert_type and r[2] == incident_id
                                for r in database.rows)
                elif query.startswith("SELECT 1"):
                    alert_key, cutoff = params
                    found = any(r[1] == alert_key and r[3] > cutoff
                                for r in database.rows)
                elif query.startswith("INSERT"):
                    alert_type, alert_key, incident_id = params
                    database.rows.append((alert_type, alert_key, incident_id,
                                          database.clock()))
                    found = False
                else:
                    raise AssertionError(f"Unexpected query: {query}")
                self.found = found
                return self

            def fetchone(self):
                return (1,) if self.found else None

        yield Connection()


def test_operational_alert_is_suppressed_until_cooldown_expires():
    clock = FakeClock()
    database = FakeDatabase(clock)
    sent = []
    cooldown = AlertCooldown("unused", lambda text: sent.append(text) or True,
                             connection_factory=database.connect, clock=clock)

    assert cooldown.send_operational("AI_FAILURES", "first") is True
    assert cooldown.send_operational("AI_FAILURES", "duplicate") is False
    assert cooldown.send_operational("HTTP_500_BURST", "other category") is True
    clock.advance(600)
    assert cooldown.send_operational("AI_FAILURES", "after cooldown") is True
    assert sent == ["first", "other category", "after cooldown"]


def test_critical_notifications_are_deduplicated_per_incident_not_category():
    clock = FakeClock()
    database = FakeDatabase(clock)
    sent = []
    cooldown = AlertCooldown("unused", lambda text: sent.append(text) or True,
                             connection_factory=database.connect, clock=clock)

    assert cooldown.send_critical(incident_id=10, text="incident 10") is True
    assert cooldown.send_critical(incident_id=10, text="duplicate 10") is False
    assert cooldown.send_critical(incident_id=11, text="incident 11") is True
    assert sent == ["incident 10", "incident 11"]


def test_failed_delivery_is_not_recorded_or_cooled_down():
    clock = FakeClock()
    database = FakeDatabase(clock)
    attempts = iter((False, True))
    cooldown = AlertCooldown("unused", lambda _text: next(attempts),
                             connection_factory=database.connect, clock=clock)

    assert cooldown.send_operational("AI_FAILURES", "retry") is False
    assert cooldown.send_operational("AI_FAILURES", "retry") is True
