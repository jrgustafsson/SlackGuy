import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from src.config import settings
from src.db.database import async_session
from src.db.models import MonitorItem
from src.graph.client import search as graphiti_search
from src.knowledge.retrieval import (
    MAX_CONTEXT_CHARS,
    _deduplicate,
    _find_source_links_from_results,
    _format_context,
    _system_context,
)
from src.llm.client import achat
from src.llm.prompts import MEETING_PREP_PROMPT, MEETING_PREP_SYSTEM

logger = logging.getLogger(__name__)


async def prepare_meeting_briefing(
    topic: str,
    user_id: str | None = None,
    channel_id: str | None = None,
) -> str:
    """Gather data from all sources and synthesize a meeting prep briefing."""

    # Run all data sources in parallel
    kb_task = _gather_kb(topic)
    crm_task = _gather_crm(topic)
    devops_task = _gather_devops(topic)
    monitor_task = _gather_monitor_items(topic)

    kb_context, crm_data, devops_data, monitor_items = await asyncio.gather(
        kb_task, crm_task, devops_task, monitor_task,
    )

    # Unpack KB results (context string + source links)
    kb_text, source_links = kb_context

    if not any([kb_text, crm_data, devops_data, monitor_items]):
        return f"I don't have any information about '{topic}' yet."

    answer = await achat(
        MEETING_PREP_PROMPT.format(
            topic=topic,
            kb_context=kb_text or "No knowledge base entries found.",
            crm_data=crm_data or "No CRM data available.",
            devops_data=devops_data or "No DevOps data available.",
            monitor_items=monitor_items or "No recent news or mentions.",
        ),
        system=MEETING_PREP_SYSTEM.format(**_system_context()),
        model=settings.synthesis_model,
        max_tokens=3000,
        operation="meeting_prep",
    )

    # Append source links after LLM response
    if source_links:
        answer += "\n\n*Sources:*\n" + source_links

    return answer


async def _gather_kb(topic: str) -> tuple[str, str]:
    """Search knowledge base. Returns (context_text, source_links).

    System-level search: only queries global learnings (no user-private data).
    """
    try:
        results = await graphiti_search(topic, num_results=20, group_ids=["global"])
        if not results:
            return "", ""
        results = _deduplicate(results)
        context = _format_context(results, max_chars=MAX_CONTEXT_CHARS)
        source_links = await _find_source_links_from_results(results)
        return context, source_links
    except Exception:
        logger.debug("KB search failed for meeting prep", exc_info=True)
        return "", ""


async def _gather_crm(topic: str) -> str:
    """Query external databases for CRM data."""
    try:
        from src.external_db import get_configs as get_ext_db_configs
        from src.external_db.executor import execute_query
        from src.external_db.router import route_question
        from src.external_db.schema import get_schema
        from src.external_db.sql_generator import generate_sql
        from src.external_db.sql_validator import validate_and_fix

        configs = get_ext_db_configs()
        if not configs:
            return ""

        question = f"Summary of {topic}"
        matched, cleaned = route_question(question, configs)
        if not matched:
            return ""

        config = matched[0]
        schema_ddl = await get_schema(config)
        sql = await generate_sql(question, schema_ddl, config.display_name)
        sql = validate_and_fix(sql)
        rows, columns, row_count = await execute_query(config, sql)

        if not rows:
            return ""

        # Format as simple table
        lines = [" | ".join(str(c) for c in columns)]
        for row in rows[:20]:
            lines.append(" | ".join(str(v) for v in row))
        return f"Database: {config.display_name}\n" + "\n".join(lines)
    except Exception:
        logger.debug("CRM query failed for meeting prep", exc_info=True)
        return ""


async def _gather_devops(topic: str) -> str:
    """Query Azure DevOps for open work items."""
    try:
        from src.devops.handler import handle_devops_question

        result = await handle_devops_question(f"open work items for {topic}")
        return result or ""
    except Exception:
        logger.debug("DevOps query failed for meeting prep", exc_info=True)
        return ""


async def _gather_monitor_items(topic: str) -> str:
    """Query recent monitor items matching the topic."""
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(days=90)
        async with async_session() as session:
            q = (
                select(MonitorItem)
                .where(MonitorItem.title.ilike(f"%{topic}%"))
                .where(MonitorItem.first_seen >= cutoff)
                .order_by(MonitorItem.first_seen.desc())
                .limit(10)
            )
            result = await session.execute(q)
            items = result.scalars().all()

        if not items:
            return ""

        lines = []
        for item in items:
            date_str = item.first_seen.strftime("%Y-%m-%d") if item.first_seen else ""
            url_part = f" — {item.url}" if item.url else ""
            lines.append(f"• {item.title}{url_part} ({date_str})")
        return "\n".join(lines)
    except Exception:
        logger.debug("Monitor items query failed for meeting prep", exc_info=True)
        return ""
