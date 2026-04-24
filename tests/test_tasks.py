from src.tasks.parser import parse_schedule
from src.knowledge.intent import classify_intent


def test_parse_every_minutes():
    result = parse_schedule("every 5m")
    assert result is not None
    assert result.schedule_type == "interval"
    assert result.schedule_params == {"minutes": 5}


def test_parse_every_hours():
    result = parse_schedule("every 6h")
    assert result is not None
    assert result.schedule_type == "interval"
    assert result.schedule_params == {"hours": 6}


def test_parse_every_days():
    result = parse_schedule("every 2d")
    assert result is not None
    assert result.schedule_type == "interval"
    assert result.schedule_params == {"days": 2}


def test_parse_daily_default():
    result = parse_schedule("daily")
    assert result is not None
    assert result.schedule_type == "cron"
    assert result.schedule_params == {"hour": 9, "minute": 0}


def test_parse_daily_at():
    result = parse_schedule("daily at 14:30")
    assert result is not None
    assert result.schedule_type == "cron"
    assert result.schedule_params == {"hour": 14, "minute": 30}


def test_parse_daily_without_at():
    result = parse_schedule("daily 09:00")
    assert result is not None
    assert result.schedule_type == "cron"
    assert result.schedule_params == {"hour": 9, "minute": 0}


def test_parse_weekdays():
    result = parse_schedule("weekdays 14:00")
    assert result is not None
    assert result.schedule_type == "cron"
    assert result.schedule_params == {"day_of_week": "mon-fri", "hour": 14, "minute": 0}


def test_parse_weekdays_default():
    result = parse_schedule("weekdays")
    assert result is not None
    assert result.schedule_type == "cron"
    assert result.schedule_params == {"day_of_week": "mon-fri", "hour": 9, "minute": 0}


def test_parse_every_named_weekday():
    result = parse_schedule("every Friday at 12:15")
    assert result is not None
    assert result.schedule_type == "cron"
    assert result.schedule_params == {"day_of_week": "fri", "hour": 12, "minute": 15}


def test_parse_every_named_weekday_default_time():
    result = parse_schedule("every mon")
    assert result is not None
    assert result.schedule_type == "cron"
    assert result.schedule_params == {"day_of_week": "mon", "hour": 9, "minute": 0}


def test_parse_cron():
    result = parse_schedule("cron 0 */6 * * *")
    assert result is not None
    assert result.schedule_type == "cron"
    assert result.schedule_params == {
        "minute": "0", "hour": "*/6", "day": "*", "month": "*", "day_of_week": "*",
    }


def test_parse_invalid():
    assert parse_schedule("") is None
    assert parse_schedule("sometime later") is None
    assert parse_schedule("every 0m") is None


def test_parse_every_variants():
    for s in ["every 1h", "every 1 hour", "every 1 hrs", "every 1hours"]:
        result = parse_schedule(s)
        assert result is not None, f"Failed to parse: {s}"
        assert result.schedule_params == {"hours": 1}

    for s in ["every 30min", "every 30 minutes", "every 30mins"]:
        result = parse_schedule(s)
        assert result is not None, f"Failed to parse: {s}"
        assert result.schedule_params == {"minutes": 30}


def test_intent_task_commands():
    assert classify_intent("task list") == "COMMAND:SCHEDULED_TASK"
    assert classify_intent("task add db every 6h: check device count") == "COMMAND:SCHEDULED_TASK"
    assert classify_intent("task add db every Friday at 12:15: send report") == "COMMAND:SCHEDULED_TASK"
    assert classify_intent("task remove my-task") == "COMMAND:SCHEDULED_TASK"
    assert classify_intent("task check my-task") == "COMMAND:SCHEDULED_TASK"
    assert classify_intent("task pause my-task") == "COMMAND:SCHEDULED_TASK"
    assert classify_intent("task history my-task") == "COMMAND:SCHEDULED_TASK"
    assert classify_intent("tasks") == "COMMAND:SCHEDULED_TASK"
