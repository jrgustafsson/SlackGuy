"""Execute scheduled tasks: gather data -> LLM analyze -> conditional post -> record."""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from src.config import settings
from src.db.database import async_session
from src.db.models import TaskRun
from src.llm.client import achat
from src.llm.prompts import (
    TASK_ANALYSIS_SYSTEM, TASK_ANALYSIS_PROMPT,
    TASK_ANOMALY_SYSTEM, TASK_ANOMALY_PROMPT,
)
from src.tasks.config import TaskConfig

logger = logging.getLogger(__name__)

_MAX_WEB_CONTENT = 8000
_HISTORY_RETENTION_DAYS = 30


@dataclass
class TaskRunResult:
    status: str  # "success", "error", "no_data"
    alerted: bool = False
    summary: str | None = None
    error_message: str | None = None
    tokens_used: int = 0


async def run_task(config: TaskConfig, slack_client=None) -> TaskRunResult:
    """Run a scheduled task end-to-end."""
    logger.info(
        "Running task '%s' (type=%s, channel=%s, always_report=%s, paused=%s)",
        config.name, config.task_type, config.target_channel,
        config.always_report, config.is_paused,
    )
    if config.url:
        logger.info("Task '%s': url=%s", config.name, config.url)
    if config.db_name:
        logger.info("Task '%s': db_name=%s", config.name, config.db_name)
    logger.info("Task '%s': instruction=%s", config.name, config.instruction[:200])

    # Step 1: Gather data
    try:
        data = await _gather_data(config)
    except Exception as e:
        logger.warning("Task '%s': data gathering failed: %s", config.name, e, exc_info=True)
        error_message = str(e)[:500]
        alerted = False
        if slack_client and config.target_channel:
            alerted = await _post_failure(slack_client, config, error_message)
        result = TaskRunResult(status="error", error_message=error_message, alerted=alerted)
        await _record_run(config.name, result)
        return result

    if not data:
        logger.info("Task '%s': no data returned from %s gather", config.name, config.task_type)
        result = TaskRunResult(status="no_data")
        await _record_run(config.name, result)
        return result

    logger.info("Task '%s': gathered %d chars of data", config.name, len(data))
    logger.debug("Task '%s': gathered data preview: %.500s", config.name, data)

    # Step 2: LLM analysis (with optional anomaly history)
    history = None
    if config.anomaly:
        history = await _get_recent_summaries(config.name)
        if history:
            logger.info("Task '%s': anomaly mode — loaded %d chars of history", config.name, len(history))
        else:
            logger.info("Task '%s': anomaly mode — no history yet, running standard analysis", config.name)

    try:
        analysis, tokens = await _analyze(config.instruction, data, history=history)
    except Exception as e:
        logger.warning("Task '%s': LLM analysis failed: %s", config.name, e, exc_info=True)
        error_message = str(e)[:500]
        alerted = False
        if slack_client and config.target_channel:
            alerted = await _post_failure(slack_client, config, error_message)
        result = TaskRunResult(status="error", error_message=error_message, alerted=alerted)
        await _record_run(config.name, result)
        return result

    should_alert = analysis.get("should_alert", False)
    summary = analysis.get("summary", "")
    severity = analysis.get("severity", "info")
    details = analysis.get("details", "")

    logger.info(
        "Task '%s': analysis result — should_alert=%s, severity=%s, summary=%.200s",
        config.name, should_alert, severity, summary,
    )
    if details:
        logger.debug("Task '%s': analysis details: %.500s", config.name, details)

    # Step 3: Conditional post
    alerted = False
    will_post = (should_alert or config.always_report) and slack_client and config.target_channel
    logger.info(
        "Task '%s': alert decision — should_alert=%s, always_report=%s, "
        "has_client=%s, has_channel=%s → will_post=%s",
        config.name, should_alert, config.always_report,
        slack_client is not None, bool(config.target_channel), will_post,
    )
    if will_post:
        alerted = await _post_alert(
            slack_client, config, summary, severity, details,
        )

    result = TaskRunResult(
        status="success",
        alerted=alerted,
        summary=summary[:500] if summary else None,
        tokens_used=tokens,
    )

    # Step 4: Record
    await _record_run(config.name, result)
    logger.info(
        "Task '%s': completed — status=%s, alerted=%s, tokens=%d",
        config.name, result.status, result.alerted, result.tokens_used,
    )
    return result


async def _gather_data(config: TaskConfig) -> str | None:
    """Gather data based on task type."""
    if config.task_type == "db":
        return await _gather_db(config)
    elif config.task_type == "web":
        return await _gather_web(config)
    elif config.task_type == "kb":
        return await _gather_kb(config)
    else:
        raise ValueError(f"Unknown task type: {config.task_type}")


async def _gather_db(config: TaskConfig) -> str | None:
    """Query external database and return formatted results."""
    from src.external_db import get_configs as get_ext_db_configs
    from src.external_db.config import ExternalDbConfig
    from src.external_db.executor import execute_query
    from src.external_db.router import route_question
    from src.external_db.schema import get_schema
    from src.external_db.sql_generator import generate_sql
    from src.external_db.sql_validator import SqlValidationError, validate_and_fix

    configs = get_ext_db_configs()
    if not configs:
        logger.warning("Task '%s': no external DB configs found", config.name)
        return None

    # Find the target DB
    db_config: ExternalDbConfig | None = None
    question = config.instruction

    if config.db_name:
        for cfg in configs:
            if cfg.name.lower() == config.db_name.lower():
                db_config = cfg
                break
        if not db_config:
            raise ValueError(f"Database '{config.db_name}' not found")
        logger.info("Task '%s': using explicit DB '%s'", config.name, db_config.name)
    else:
        matched, question = route_question(config.instruction, configs)
        if matched:
            db_config = matched[0]
            logger.info("Task '%s': auto-routed to DB '%s'", config.name, db_config.name)
        else:
            logger.warning("Task '%s': no DB matched for instruction", config.name)

    if not db_config:
        return None

    schema_ddl = await get_schema(db_config)
    if not schema_ddl:
        raise ValueError(f"Could not load schema for '{db_config.name}'")
    logger.info("Task '%s': loaded schema for '%s' (%d chars)", config.name, db_config.name, len(schema_ddl))

    sql = await generate_sql(question, schema_ddl, db_config.description)
    if not sql:
        raise ValueError("LLM failed to generate SQL")
    logger.info("Task '%s': generated SQL: %s", config.name, sql)

    try:
        sql = validate_and_fix(sql, max_rows=db_config.max_rows, exclude_tables=db_config.exclude_tables)
    except SqlValidationError as e:
        raise ValueError(f"SQL validation failed: {e}")

    result = await execute_query(sql, db_config)
    if result.error:
        raise ValueError(f"Query error: {result.error}")

    logger.info("Task '%s': query returned %d rows", config.name, result.row_count)
    formatted = result.format_for_llm()
    if result.row_count == 0:
        return None

    return f"Database: {db_config.display_name}\nSQL: {sql}\n\n{formatted}"


async def _gather_web(config: TaskConfig) -> str | None:
    """Fetch URL content and return stripped text."""
    import httpx

    if not config.url:
        logger.warning("Task '%s': web task has no URL configured", config.name)
        return None

    logger.info("Task '%s': fetching URL %s", config.name, config.url)
    try:
        async with httpx.AsyncClient(
            follow_redirects=True, timeout=30.0,
            headers={"User-Agent": "Mozilla/5.0 (compatible; KnowledgeBot/1.0)"},
        ) as client:
            resp = await client.get(config.url)
            resp.raise_for_status()
            content = resp.text
    except Exception as e:
        raise ValueError(f"Failed to fetch {config.url}: {e}")

    logger.info(
        "Task '%s': HTTP %d, content-type=%s, raw size=%d chars",
        config.name, resp.status_code,
        resp.headers.get("content-type", "unknown"), len(content),
    )

    # Strip HTML tags for basic text extraction
    import re
    text = re.sub(r"<script[^>]*>.*?</script>", "", content, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    if not text:
        logger.warning("Task '%s': URL returned empty text after HTML stripping", config.name)
        return None

    truncated = len(text) > _MAX_WEB_CONTENT
    logger.info(
        "Task '%s': extracted %d chars of text%s",
        config.name, len(text), f" (truncated to {_MAX_WEB_CONTENT})" if truncated else "",
    )
    logger.debug("Task '%s': web text preview: %.300s", config.name, text)

    return text[:_MAX_WEB_CONTENT]


async def _gather_kb(config: TaskConfig) -> str | None:
    """Search knowledge base and return formatted context."""
    from src.graph.client import search as graphiti_search

    logger.info("Task '%s': searching KB for: %.200s", config.name, config.instruction)
    results = await graphiti_search(config.instruction, num_results=10, group_ids=["global"])
    if not results:
        logger.info("Task '%s': KB search returned no results", config.name)
        return None

    lines = []
    for r in results:
        fact = getattr(r, "fact", None) or str(r)
        lines.append(f"- {fact}")

    logger.info("Task '%s': KB search returned %d results", config.name, len(results))
    return "\n".join(lines)


from src.utils.parsing import extract_json as _extract_json


async def _get_recent_summaries(task_name: str, limit: int = 10) -> str | None:
    """Fetch recent successful task run summaries for anomaly baseline comparison."""
    async with async_session() as session:
        stmt = (
            select(TaskRun)
            .where(TaskRun.task_name == task_name, TaskRun.status == "success")
            .order_by(TaskRun.ran_at.desc())
            .limit(limit)
        )
        result = await session.execute(stmt)
        runs = result.scalars().all()

    if not runs:
        return None

    lines = []
    for r in runs:
        ts = r.ran_at.strftime("%Y-%m-%d %H:%M") if r.ran_at else "?"
        lines.append(f"{ts}: {r.summary or 'no summary'}")
    return "\n".join(lines)


async def _analyze(instruction: str, data: str, history: str | None = None) -> tuple[dict, int]:
    """Use LLM to analyze gathered data against instruction."""
    data_truncated = data[:6000]

    if history:
        prompt = TASK_ANOMALY_PROMPT.format(
            instruction=instruction, data=data_truncated, history=history[:3000],
        )
        system = TASK_ANOMALY_SYSTEM
    else:
        prompt = TASK_ANALYSIS_PROMPT.format(instruction=instruction, data=data_truncated)
        system = TASK_ANALYSIS_SYSTEM

    logger.info(
        "Task analysis: model=%s, instruction=%.200s, data_len=%d (truncated=%s)",
        settings.scoring_model, instruction, len(data),
        len(data) > 6000,
    )
    logger.debug("Task analysis prompt: %.1000s", prompt)

    fallback = {"should_alert": False, "summary": "Analysis inconclusive", "severity": "info", "details": ""}

    try:
        raw = await achat(
            prompt=prompt,
            system=system,
            model=settings.scoring_model,
            max_tokens=1024,
            temperature=0.1,
            operation="task_analysis",
        )
        tokens = getattr(raw, "input_tokens", 0) + getattr(raw, "output_tokens", 0)
        logger.info("Task analysis: LLM responded, %d tokens, raw_len=%d", tokens, len(raw))
        logger.debug("Task analysis raw response: %.1000s", raw)

        result = _extract_json(raw)
        if result and "should_alert" in result:
            logger.info(
                "Task analysis: parsed OK — should_alert=%s, severity=%s",
                result.get("should_alert"), result.get("severity"),
            )
            return result, tokens
        logger.warning("Task analysis: failed to parse JSON from response. Raw: %s", raw[:500])
        return fallback, tokens
    except Exception:
        logger.warning("Task analysis LLM call failed", exc_info=True)
        return fallback, 0


_SEVERITY_EMOJI = {
    "info": ":information_source:",
    "warning": ":warning:",
    "critical": ":rotating_light:",
}


async def _post_alert(
    slack_client, config: TaskConfig, summary: str, severity: str, details: str,
) -> bool:
    """Post task alert to the target channel."""
    emoji = _SEVERITY_EMOJI.get(severity, ":information_source:")
    text = f"{emoji} *Scheduled Task: {config.name}*\n{summary}"
    if details:
        text += f"\n\n{details[:2000]}"

    context_parts = [f"Type: {config.task_type}"]
    if config.db_name:
        context_parts.append(f"DB: {config.db_name}")
    if config.url:
        url_display = config.url if len(config.url) <= 60 else config.url[:57] + "..."
        context_parts.append(f"URL: {url_display}")
    context_parts.append(f"Schedule: {config.schedule_raw}")

    blocks = [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": text},
        },
        {
            "type": "context",
            "elements": [
                {"type": "mrkdwn", "text": " | ".join(context_parts)},
            ],
        },
    ]

    try:
        slack_client.chat_postMessage(
            channel=config.target_channel,
            blocks=blocks,
            text=f"{config.name}: {summary}",
        )
        logger.info("Task alert posted to %s: %s", config.target_channel, config.name)
        return True
    except Exception:
        logger.warning("Failed to post task alert to %s", config.target_channel, exc_info=True)
        return False


async def _post_failure(slack_client, config: TaskConfig, reason: str) -> bool:
    """Post task failure to the target channel."""
    text = (
        f":x: *Scheduled Task Failed: {config.name}*\n"
        f"Attempted to run the scheduled task but failed.\n"
        f"Reason: `{reason[:1500]}`"
    )

    context_parts = [f"Type: {config.task_type}"]
    if config.db_name:
        context_parts.append(f"DB: {config.db_name}")
    if config.url:
        url_display = config.url if len(config.url) <= 60 else config.url[:57] + "..."
        context_parts.append(f"URL: {url_display}")
    context_parts.append(f"Schedule: {config.schedule_raw}")

    blocks = [
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": text},
        },
        {
            "type": "context",
            "elements": [
                {"type": "mrkdwn", "text": " | ".join(context_parts)},
            ],
        },
    ]

    try:
        slack_client.chat_postMessage(
            channel=config.target_channel,
            blocks=blocks,
            text=f"{config.name}: failed - {reason[:200]}",
        )
        logger.info("Task failure posted to %s: %s", config.target_channel, config.name)
        return True
    except Exception:
        logger.warning("Failed to post task failure to %s", config.target_channel, exc_info=True)
        return False


async def _record_run(task_name: str, result: TaskRunResult) -> None:
    """Record task execution and clean up old history."""
    async with async_session() as session:
        # Clean up old runs
        cutoff = datetime.now(timezone.utc) - timedelta(days=_HISTORY_RETENTION_DAYS)
        await session.execute(
            delete(TaskRun).where(
                TaskRun.task_name == task_name,
                TaskRun.ran_at < cutoff,
            )
        )

        session.add(TaskRun(
            id=uuid.uuid4(),
            task_name=task_name,
            ran_at=datetime.now(timezone.utc),
            status=result.status,
            alerted=result.alerted,
            summary=result.summary,
            error_message=result.error_message,
            tokens_used=result.tokens_used,
        ))
        await session.commit()
