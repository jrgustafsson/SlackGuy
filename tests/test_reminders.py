from datetime import timedelta

from src.knowledge.reminders import parse_reminder


def test_parse_minutes():
    delay, text = parse_reminder("in 30 minutes check the deploy")
    assert delay == timedelta(minutes=30)
    assert text == "check the deploy"


def test_parse_hours():
    delay, text = parse_reminder("in 2 hours about the Acme meeting")
    assert delay == timedelta(hours=2)
    assert text == "the Acme meeting"


def test_parse_days():
    delay, text = parse_reminder("in 3 days to follow up with Northwind")
    assert delay == timedelta(days=3)
    assert text == "follow up with Northwind"


def test_parse_weeks():
    delay, text = parse_reminder("in 1 week about the quarterly review")
    assert delay == timedelta(weeks=1)
    assert text == "the quarterly review"


def test_parse_short_units():
    delay, _ = parse_reminder("in 5m check logs")
    assert delay == timedelta(minutes=5)

    delay, _ = parse_reminder("in 2h about standup")
    assert delay == timedelta(hours=2)

    delay, _ = parse_reminder("in 1d to review PR")
    assert delay == timedelta(days=1)

    delay, _ = parse_reminder("in 1w about release")
    assert delay == timedelta(weeks=1)


def test_parse_tomorrow():
    delay, text = parse_reminder("tomorrow to follow up with Acme")
    assert delay == timedelta(days=1)
    assert text == "follow up with Acme"


def test_parse_next_week():
    delay, text = parse_reminder("next week about the quarterly review")
    assert delay == timedelta(weeks=1)
    assert text == "the quarterly review"


def test_parse_no_time():
    delay, text = parse_reminder("something without a time")
    assert delay is None
    assert text == "something without a time"


def test_parse_time_at_end():
    delay, text = parse_reminder("check the deploy in 30 minutes")
    assert delay == timedelta(minutes=30)
    assert "check the deploy" in text
