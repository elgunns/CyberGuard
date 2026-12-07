"""Health checker tests with a simulated endpoint and Telegram sender."""
from datetime import datetime, timedelta, timezone

from monitoring.health_checker import HealthChecker


def test_alerts_after_three_consecutive_failures_and_respects_cooldown():
    clock = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
    outcomes = iter((False, False, False, False, True, False, False, False,
                     False, False, False))
    alerts = []
    checker = HealthChecker(lambda: next(outcomes),
                            lambda message: alerts.append(message) or True,
                            clock=lambda: clock[0])

    assert [checker.check_once() for _ in range(3)] == [False, False, False]
    assert len(alerts) == 1
    checker.check_once()
    checker.check_once()  # recovery resets the failure count
    assert checker.check_once() is False
    checker.check_once()
    checker.check_once()  # still in the 10-minute cooldown
    assert len(alerts) == 1

    clock[0] += timedelta(seconds=600)
    for _ in range(3):
        checker.check_once()
    assert len(alerts) == 2


def test_alert_send_failure_can_be_retried_after_cooldown():
    clock = [datetime(2026, 1, 1, tzinfo=timezone.utc)]
    outcomes = iter((False, False, False, False, False, False))
    sends = iter((False, True))
    alerts = []
    checker = HealthChecker(lambda: next(outcomes),
                            lambda message: alerts.append(message) or next(sends),
                            clock=lambda: clock[0])

    for _ in range(6):
        checker.check_once()
    assert len(alerts) == 1
    clock[0] += timedelta(seconds=600)
    for _ in range(3):
        checker.check_once()
    assert len(alerts) == 2
