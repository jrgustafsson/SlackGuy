from datetime import timedelta

from src.knowledge.reminders import parse_reminder


# ── One-shot reminders ──────────────────────────────────────────────────────

def test_parse_minutes():
    r = parse_reminder("in 30 minutes check the deploy")
    assert r.delay == timedelta(minutes=30)
    assert r.text == "check the deploy"
    assert r.recurrence is None


def test_parse_hours():
    r = parse_reminder("in 2 hours about the Acme meeting")
    assert r.delay == timedelta(hours=2)
    assert r.text == "the Acme meeting"


def test_parse_days():
    r = parse_reminder("in 3 days to follow up with Northwind")
    assert r.delay == timedelta(days=3)
    assert r.text == "follow up with Northwind"


def test_parse_weeks():
    r = parse_reminder("in 1 week about the quarterly review")
    assert r.delay == timedelta(weeks=1)
    assert r.text == "the quarterly review"


def test_parse_short_units():
    r = parse_reminder("in 5m check logs")
    assert r.delay == timedelta(minutes=5)

    r = parse_reminder("in 2h about standup")
    assert r.delay == timedelta(hours=2)

    r = parse_reminder("in 1d to review PR")
    assert r.delay == timedelta(days=1)

    r = parse_reminder("in 1w about release")
    assert r.delay == timedelta(weeks=1)


def test_parse_tomorrow():
    r = parse_reminder("tomorrow to follow up with Acme")
    assert r.delay == timedelta(days=1)
    assert r.text == "follow up with Acme"


def test_parse_next_week():
    r = parse_reminder("next week about the quarterly review")
    assert r.delay == timedelta(weeks=1)
    assert r.text == "the quarterly review"


def test_parse_next_month():
    r = parse_reminder("next month about the quarterly review")
    assert r.delay == timedelta(days=30)
    assert r.text == "the quarterly review"


def test_parse_no_time():
    r = parse_reminder("something without a time")
    assert r.delay is None
    assert r.text == "something without a time"


def test_parse_time_at_end():
    r = parse_reminder("check the deploy in 30 minutes")
    assert r.delay == timedelta(minutes=30)
    assert "check the deploy" in r.text


# ── Monthly recurring ───────────────────────────────────────────────────────

def test_parse_monthly_the_nth_every_month():
    r = parse_reminder("the 12th every month about making the salaries for the company")
    assert r.delay is not None
    assert r.recurrence == "monthly:12:09:00"
    assert r.text == "making the salaries for the company"
    assert "12th" in r.recurrence_display


def test_parse_monthly_every_month_on_the():
    r = parse_reminder("every month on the 1st to send invoices")
    assert r.recurrence == "monthly:1:09:00"
    assert r.text == "send invoices"


def test_parse_monthly_on_the():
    r = parse_reminder("monthly on the 25th about payroll")
    assert r.recurrence == "monthly:25:09:00"
    assert r.text == "payroll"


def test_parse_monthly_with_time():
    r = parse_reminder("the 15th every month at 14 to review budget")
    assert r.recurrence == "monthly:15:14:00"
    assert r.text == "review budget"


# ── Weekly recurring ────────────────────────────────────────────────────────

def test_parse_weekly_every_day():
    r = parse_reminder("every Monday about the standup")
    assert r.recurrence == "weekly:mon:09:00"
    assert r.text == "the standup"


def test_parse_weekly_on_day():
    r = parse_reminder("weekly on Friday to send the report")
    assert r.recurrence == "weekly:fri:09:00"
    assert r.text == "send the report"


def test_parse_weekly_with_time():
    r = parse_reminder("every Wednesday at 15 about team sync")
    assert r.recurrence == "weekly:wed:15:00"
    assert r.text == "team sync"


# ── Daily recurring ─────────────────────────────────────────────────────────

def test_parse_daily():
    r = parse_reminder("every day to check the dashboard")
    assert r.recurrence == "daily:09:00"
    assert r.text == "check the dashboard"


def test_parse_daily_keyword():
    r = parse_reminder("daily about standup prep")
    assert r.recurrence == "daily:09:00"
    assert r.text == "standup prep"


def test_parse_daily_with_time():
    r = parse_reminder("daily at 8 to check the dashboard")
    assert r.recurrence == "daily:08:00"
    assert r.text == "check the dashboard"


# ── Recurrence has delay ────────────────────────────────────────────────────

def test_recurring_has_positive_delay():
    """All recurring reminders should have a positive delay to the first fire."""
    r = parse_reminder("the 1st every month about rent")
    assert r.delay is not None
    assert r.delay.total_seconds() > 0

    r = parse_reminder("every Tuesday about review")
    assert r.delay is not None
    assert r.delay.total_seconds() > 0

    r = parse_reminder("daily about standup")
    assert r.delay is not None
    assert r.delay.total_seconds() > 0
