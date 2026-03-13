"""Execute scheduled tasks: gather data -> LLM analyze -> conditional post -> record."""

import json
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select

from src.config import settings
from src.db.database import async_session
from src.db.models import TaskRun
from src.llm.client import achat
from src.llm.prompts import TASK_ANALYSIS_SYSTEM, TASK_ANALYSIS_PROMPT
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
    logger.info("Running task '%s' (type=%s)", config.name, config.task_type)

    # Step 1: Gather data
    try:
        data = await _gather_data(config)
    except Exception as e:
        logger.warning("Task '%s': data gathering failed", config.name, exc_info=True)
        result = TaskRunResult(status="error", error_message=str(e)[:500])
        await _record_run(config.name, result)
        return result

    if not data:
        logger.info("Task '%s': no data returned", config.name)
        result = TaskRunResult(status="no_data")
        await _record_run(config.name, result)
        return result

    # Step 2: LLM analysis
    try:
        analysis, tokens = await _analyze(config.instruction, data)
    except Exception as e:
        logger.warning("Task '%s': LLM analysis failed", config.name, exc_info=True)
        result = TaskRunResult(status="error", error_message=str(e)[:500])
        await _record_run(config.name, result)
        return result

    should_alert = analysis.get("should_alert", False)
    summary = analysis.get("summary", "")
    severity = analysis.get("severity", "info")
    details = analysis.get("details", "")

    # Step 3: Conditional post
    alerted = False
    if (should_alert or config.always_report) and slack_client and config.target_channel:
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
    else:
        matched, question = route_question(config.instruction, configs)
        if matched:
            db_config = matched[0]

    if not db_config:
        return None

    schema_ddl = await get_schema(db_config)
    if not schema_ddl:
        raise ValueError(f"Could not load schema for '{db_config.name}'")

    sql = await generate_sql(question, schema_ddl, db_config.description)
    if not sql:
        raise ValueError("LLM failed to generate SQL")

    try:
        sql = validate_and_fix(sql, max_rows=db_config.max_rows, exclude_tables=db_config.exclude_tables)
    except SqlValidationError as e:
        raise ValueError(f"SQL validation failed: {e}")

    result = await execute_query(sql, db_config)
    if result.error:
        raise ValueError(f"Query error: {result.error}")

    formatted = result.format_for_llm()
    if result.row_count == 0:
        return None

    return f"Database: {db_config.display_name}\nSQL: {sql}\n\n{formatted}"


async def _gather_web(config: TaskConfig) -> str | None:
    """Fetch URL content and return stripped text."""
    import httpx

    if not config.url:
        return None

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

    # Strip HTML tags for basic text extraction
    import re
    text = re.sub(r"<script[^>]*>.*?</script>", "", content, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()

    if not text:
        return None

    return text[:_MAX_WEB_CONTENT]


async def _gather_kb(config: TaskConfig) -> str | None:
    """Search knowledge base and return formatted context."""
    from src.graph.client import search as graphiti_search

    results = await graphiti_search(config.instruction, num_results=10)
    if not results:
        return None

    lines = []
    for r in results:
        fact = getattr(r, "fact", None) or str(r)
        lines.append(f"- {fact}")

    return "\n".join(lines)


def _extract_json(raw: str) -> dict | None:
    """Try to extract JSON from LLM output."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    start = raw.find("{")
    if start < 0:
        return None
    fragment = raw[start:]
    try:
        return json.loads(fragment)
    except json.JSONDecodeError:
        pass
    repaired = fragment.rstrip()
    if repaired.count('"') % 2 == 1:
        repaired += '"'
    if not repaired.endswith("}"):
        repaired += "}"
    try:
        return json.loads(repaired)
    except json.JSONDecodeError:
        return None


async def _analyze(instruction: str, data: str) -> tuple[dict, int]:
    """Use LLM to analyze gathered data against instruction."""
    prompt = TASK_ANALYSIS_PROMPT.format(instruction=instruction, data=data[:6000])

    fallback = {"should_alert": False, "summary": "Analysis inconclusive", "severity": "info", "details": ""}

    try:
        raw = await achat(
            prompt=prompt,
            system=TASK_ANALYSIS_SYSTEM,
            model=settings.synthesis_model,
            max_tokens=1024,
            temperature=0.1,
            operation="task_analysis",
        )
        tokens = getattr(raw, "input_tokens", 0) + getattr(raw, "output_tokens", 0)
        result = _extract_json(raw)
        if result and "should_alert" in result:
            return result, tokens
        logger.warning("Task analysis: failed to parse JSON. Raw: %s", raw[:500])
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
