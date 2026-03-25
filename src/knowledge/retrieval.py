import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from src.config import settings
from sqlalchemy import cast, func, or_, select, ARRAY, String, Text

from src.db.database import async_session
from src.db.models import Learning, QueryLog
from src.graph.client import search as graphiti_search
from src.graph.queries import find_paths_between, get_entity_neighborhood
from src.llm.client import achat
from src.llm.prompts import (
    CATCHUP_PROMPT,
    CATCHUP_SYSTEM,
    DB_SYNTHESIS_PROMPT,
    DB_SYNTHESIS_SYSTEM,
    SYNTHESIS_PROMPT,
    SYNTHESIS_SYSTEM,
)

logger = logging.getLogger(__name__)


def _system_context() -> dict[str, str]:
    """Return common template vars for system prompts (date/time, timezone, team identity)."""
    ctx = ""
    if settings.bot_context:
        ctx = f"\nTeam/company context: {settings.bot_context}\n"
    try:
        tz = ZoneInfo(settings.bot_timezone)
    except Exception:
        tz = timezone.utc
    now = datetime.now(tz)
    return {
        "today": now.strftime("%Y-%m-%d %H:%M %Z"),
        "bot_context": ctx,
    }


# Approximate token budget for context (leaves room for system + question + output)
MAX_CONTEXT_CHARS = 12000


def _build_group_ids(user_id: str | None, channel_id: str | None) -> list[str]:
    """Build the list of Graphiti group_ids a user is allowed to search.

    - "global" is always included (visible to everyone).
    - "user_{user_id}" includes the user's own private learnings.
    - "channel_{channel_id}" includes channel-scoped learnings for the current channel.
    """
    groups = ["global"]
    if user_id:
        groups.append(f"user_{user_id}")
    if channel_id:
        groups.append(f"channel_{channel_id}")
    return groups


async def answer_question(
    question: str,
    user_id: str | None = None,
    channel_id: str | None = None,
    with_sources: bool = False,
    num_results: int = 10,
    thread_context: str | None = None,
) -> str:
    start = time.monotonic()

    # When we have thread context, also search using it for better retrieval
    search_query = question
    if thread_context:
        # Use last few lines of conversation for richer search
        recent_lines = thread_context.strip().split("\n")[-3:]
        search_query = " ".join(recent_lines) + " " + question

    group_ids = _build_group_ids(user_id, channel_id)
    results = await graphiti_search(search_query, num_results=num_results, group_ids=group_ids)

    if not results:
        answer = "I don't have any knowledge about that yet. Try adding some learnings first!"
        await _log_query(question, answer, user_id, channel_id, start)
        return answer

    results = _deduplicate(results)

    # Expand with neighborhood facts for entities found in search results
    results = await _expand_with_neighborhood(results)

    context = _format_context(results, max_chars=MAX_CONTEXT_CHARS)

    # Resolve source links — included in context for inline references
    source_links = await _find_source_links_from_results(results)
    if source_links:
        context += "\n\nAvailable source links:\n" + source_links

    # Build the prompt with optional thread conversation context
    prompt_question = question
    if thread_context:
        prompt_question = (
            f"Prior conversation:\n{thread_context}\n\n"
            f"Current question: {question}"
        )

    answer = await achat(
        SYNTHESIS_PROMPT.format(context=context, question=prompt_question),
        system=SYNTHESIS_SYSTEM.format(**_system_context()),
        model=settings.synthesis_model,
        max_tokens=8192,
        operation="query_synthesis",
    )

    # Always append source links programmatically so they are never lost
    if source_links:
        answer += "\n\n*Sources:*\n" + source_links

    await _log_query(question, answer, user_id, channel_id, start)
    return answer


async def discover_relationships(
    entity_a: str,
    entity_b: str,
    user_id: str | None = None,
    channel_id: str | None = None,
) -> str:
    start = time.monotonic()

    paths = await find_paths_between(entity_a, entity_b)

    group_ids = _build_group_ids(user_id, channel_id)

    search_results = None
    if not paths:
        search_results = await graphiti_search(f"{entity_a} {entity_b}", num_results=10, group_ids=group_ids)
        if not search_results:
            answer = f"I couldn't find any connections between '{entity_a}' and '{entity_b}'."
            await _log_query(f"connection: {entity_a} <-> {entity_b}", answer, user_id, channel_id, start)
            return answer
        search_results = _deduplicate(search_results)
        context = _format_context(search_results)
    else:
        context = _format_paths(paths)

    question = f"What connects {entity_a} to {entity_b}?"

    if search_results:
        source_links = await _find_source_links_from_results(search_results, connector_only=True)
    else:
        source_links = await _find_source_links(question, connector_only=True)
    if source_links:
        context += "\n\nAvailable source links:\n" + source_links

    answer = await achat(
        SYNTHESIS_PROMPT.format(context=context, question=question),
        system=SYNTHESIS_SYSTEM.format(**_system_context()),
        model=settings.synthesis_model,
        max_tokens=8192,
        operation="relationship_query",
    )

    if source_links:
        answer += "\n\n*Sources:*\n" + source_links

    await _log_query(question, answer, user_id, channel_id, start)
    return answer


async def catchup(
    topic: str,
    user_id: str | None = None,
    channel_id: str | None = None,
) -> str:
    start = time.monotonic()

    group_ids = _build_group_ids(user_id, channel_id)
    results = await graphiti_search(topic, num_results=20, group_ids=group_ids)

    if not results:
        answer = f"I don't have much knowledge about '{topic}' yet."
        await _log_query(f"catchup: {topic}", answer, user_id, channel_id, start)
        return answer

    results = _deduplicate(results)
    results = await _expand_with_neighborhood(results)
    context = _format_context(results, max_chars=MAX_CONTEXT_CHARS)

    source_links = await _find_source_links_from_results(results)
    if source_links:
        context += "\n\nSources:\n" + source_links

    prompt_template = CATCHUP_PROMPT
    answer = await achat(
        prompt_template.format(topic=topic, context=context),
        system=CATCHUP_SYSTEM.format(**_system_context()),
        model=settings.synthesis_model,
        max_tokens=3000,
        operation="catchup",
    )

    # Append source links after LLM response for catchup (structured briefing)
    if source_links:
        answer += "\n\n*Sources:*\n" + source_links

    await _log_query(f"catchup: {topic}", answer, user_id, channel_id, start)
    return answer


async def answer_db_question(
    question: str,
    db_name: str,
    db_results_text: str,
    user_id: str | None = None,
    channel_id: str | None = None,
) -> str:
    start = time.monotonic()

    # Optionally search Graphiti for complementary team knowledge
    team_context = ""
    try:
        group_ids = _build_group_ids(user_id, channel_id)
        results = await graphiti_search(question, num_results=5, group_ids=group_ids)
        if results:
            results = _deduplicate(results)
            context = _format_context(results, max_chars=4000)
            team_context = f"Related team knowledge:\n{context}"
    except Exception:
        logger.debug("Graphiti search failed during DB question, continuing without it")

    prompt = DB_SYNTHESIS_PROMPT.format(
        db_name=db_name,
        db_results=db_results_text,
        team_context=team_context,
        question=question,
    )

    answer = await achat(
        prompt,
        system=DB_SYNTHESIS_SYSTEM.format(**_system_context()),
        model=settings.synthesis_model,
        max_tokens=8192,
        operation="db_synthesis",
    )

    await _log_query(f"[db:{db_name}] {question}", answer, user_id, channel_id, start)
    return answer


def answer_question_sync(
    question: str,
    user_id: str | None = None,
    channel_id: str | None = None,
    with_sources: bool = False,
) -> str:
    from src.async_loop import run_async
    return run_async(answer_question(question, user_id, channel_id, with_sources))


def discover_relationships_sync(
    entity_a: str,
    entity_b: str,
    user_id: str | None = None,
    channel_id: str | None = None,
) -> str:
    from src.async_loop import run_async
    return run_async(discover_relationships(entity_a, entity_b, user_id, channel_id))


def catchup_sync(
    topic: str,
    user_id: str | None = None,
    channel_id: str | None = None,
) -> str:
    from src.async_loop import run_async
    return run_async(catchup(topic, user_id, channel_id))


async def _expand_with_neighborhood(results: list[dict]) -> list[dict]:
    """Expand search results with neighborhood facts for discovered entities."""
    entity_names = [
        r.get("name", "")
        for r in results
        if r.get("type") == "entity_summary" and r.get("name")
    ]
    if not entity_names:
        return results

    try:
        tasks = [
            get_entity_neighborhood(name, max_hops=2, limit=10)
            for name in entity_names[:3]
        ]
        all_neighbors = await asyncio.gather(*tasks, return_exceptions=True)

        existing_facts = {r.get("fact", "").lower().strip() for r in results}
        for neighbors in all_neighbors:
            if isinstance(neighbors, Exception):
                continue
            for nf in neighbors:
                fact_key = nf.get("fact", "").lower().strip()
                if fact_key and fact_key not in existing_facts:
                    results.append({
                        "fact": nf["fact"],
                        "name": nf.get("name", ""),
                        "created_at": "",
                    })
                    existing_facts.add(fact_key)
    except Exception:
        logger.debug("Neighborhood expansion failed, continuing with search results only")

    return results


def _deduplicate(results: list[dict]) -> list[dict]:
    """Remove results with duplicate fact text."""
    seen: set[str] = set()
    unique = []
    for r in results:
        key = r.get("fact", "").lower().strip()
        if key and key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


def _format_context(results: list[dict], max_chars: int = MAX_CONTEXT_CHARS) -> str:
    # Sort newest first — LLMs weigh earlier context more heavily,
    # so putting the latest facts first reduces stale-data answers.
    results = sorted(results, key=lambda r: r.get("created_at", ""), reverse=True)
    lines = []
    total = 0
    for i, r in enumerate(results, 1):
        fact = r.get("fact", str(r))
        name = r.get("name", "")
        created = r.get("created_at", "")
        header = f"[{i}]"
        if name:
            header += f" ({name})"
        if created:
            header += f" [{created}]"
        line = f"{header}: {fact}"
        total += len(line)
        if total > max_chars:
            break
        lines.append(line)
    return "\n".join(lines)


def _format_paths(paths: list[dict]) -> str:
    lines = []
    for i, p in enumerate(paths, 1):
        nodes = p.get("nodes", [])
        rels = p.get("relationships", [])
        path_parts = []
        for j, node in enumerate(nodes):
            path_parts.append(str(node))
            if j < len(rels):
                path_parts.append(f"--[{rels[j]}]-->")
        lines.append(f"Path {i}: {' '.join(path_parts)}")
    return "\n".join(lines)


async def _find_source_links_from_results(
    results: list[dict], limit: int = 5, connector_only: bool = False,
) -> str:
    """Find source links by tracing Graphiti search results back to their Learning records.

    Uses episode UUIDs from the search results to look up the actual Learning records
    that contributed each fact, ensuring source citations match the answer content.
    Sources are ranked by how many episode matches they have (most relevant first).
    """
    # Collect all episode UUIDs from the search results
    episode_ids: set[str] = set()
    for r in results:
        for ep_id in r.get("episodes", []):
            episode_ids.add(ep_id)

    if not episode_ids:
        return ""

    try:
        # Use PostgreSQL array overlap (&&) for exact element matching
        # instead of LIKE substring matching on comma-separated strings
        ep_list = list(episode_ids)
        ep_array = cast(ep_list, ARRAY(Text))
        overlap_condition = func.string_to_array(
            Learning.graphiti_ep_id, ","
        ).op("&&")(ep_array)

        async with async_session() as session:
            q = (
                select(Learning)
                .where(Learning.is_deleted.is_(False))
                .where(Learning.source_url.isnot(None))
                .where(Learning.source_url != "")
                .where(Learning.graphiti_ep_id.isnot(None))
                .where(overlap_condition)
            )
            if connector_only:
                q = q.where(Learning.source_type.notin_(["slack", None]))
            result = await session.execute(q)
            learnings = result.scalars().all()

        # Rank by number of matching episodes (most relevant sources first)
        scored = []
        for lr in learnings:
            lr_eps = set((lr.graphiti_ep_id or "").split(","))
            match_count = len(lr_eps & episode_ids)
            scored.append((match_count, lr))
        scored.sort(key=lambda x: x[0], reverse=True)

        return _format_source_lines([lr for _, lr in scored], limit)
    except Exception:
        logger.exception("Failed to find source links from results")
        return ""


async def _find_source_links(
    question: str, limit: int = 5, connector_only: bool = False,
) -> str:
    """Fallback: search PostgreSQL learnings for source URLs matching question keywords.

    Used only when Graphiti search results are not available (e.g. path-based queries).
    """
    words = [w for w in question.lower().split() if len(w) > 3]
    if not words:
        return ""

    try:
        async with async_session() as session:
            q = (
                select(Learning)
                .where(Learning.is_deleted.is_(False))
                .where(Learning.source_url.isnot(None))
                .where(Learning.source_url != "")
                .order_by(Learning.created_at.desc())
                .limit(100)
            )
            if connector_only:
                q = q.where(Learning.source_type.notin_(["slack", None]))
            result = await session.execute(q)
            learnings = result.scalars().all()

        scored = []
        for lr in learnings:
            text_lower = lr.original_text.lower()
            hits = sum(1 for w in words if w in text_lower)
            if hits > 0:
                scored.append((hits, lr))
        scored.sort(key=lambda x: x[0], reverse=True)

        return _format_source_lines([lr for _, lr in scored], limit)
    except Exception:
        logger.exception("Failed to find source links")
        return ""


def _format_source_lines(learnings: list, limit: int = 5) -> str:
    """Format Learning records into source citation lines."""
    seen_urls: set[str] = set()
    lines = []
    for lr in learnings:
        if len(lines) >= limit:
            break
        if lr.source_url in seen_urls:
            continue
        seen_urls.add(lr.source_url)

        source_type = getattr(lr, "source_type", "slack") or "slack"
        if source_type == "sharepoint":
            link = f"<{lr.source_url}|{lr.author_name or 'SharePoint document'}>"
            badge = ":page_facing_up:"
        elif source_type == "azure_devops":
            link = f"<{lr.source_url}|{lr.author_name or 'DevOps Wiki page'}>"
            badge = ":book:"
        elif source_type == "web_monitor":
            link = f"<{lr.source_url}|{lr.author_name or 'Web source'}>"
            badge = ":satellite_antenna:"
        elif source_type != "slack":
            link = f"<{lr.source_url}|{lr.author_name or 'Source'}>"
            badge = ":link:"
        else:
            link = f"<{lr.source_url}|View message>"
            badge = ":speech_balloon:"
        date_str = ""
        if hasattr(lr, "created_at") and lr.created_at:
            date_str = f" ({lr.created_at.strftime('%Y-%m-%d')})"
        lines.append(f"- {badge} {link}{date_str}")
    return "\n".join(lines)


async def _log_query(
    question: str,
    answer: str,
    user_id: str | None,
    channel_id: str | None,
    start_time: float,
):
    elapsed_ms = int((time.monotonic() - start_time) * 1000)
    try:
        async with async_session() as session:
            log = QueryLog(
                id=uuid.uuid4(),
                question=question,
                answer=answer,
                user_id=user_id,
                channel_id=channel_id,
                response_time_ms=elapsed_ms,
            )
            session.add(log)
            await session.commit()
    except Exception:
        logger.exception("Failed to log query")
