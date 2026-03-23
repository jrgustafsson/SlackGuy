"""DevOps query handler — called from Slack handlers when question matches DevOps keywords."""

import logging

from src.config import settings
from src.devops import get_config
from src.devops.client import DevOpsClient
from src.devops.queries import query_devops
from src.knowledge.retrieval import answer_db_question
from src.llm.client import achat
from src.llm.prompts import SYNTHESIS_SYSTEM

logger = logging.getLogger(__name__)

DEVOPS_SYNTHESIS_SYSTEM = """You are a team assistant with access to Azure DevOps data.
Answer the question using the DevOps data provided (work items, PRs, builds, etc.).
Be concise and direct. Use bullet points for lists. Format IDs and branch names in code blocks.
If team knowledge context is also provided, incorporate it naturally.
IMPORTANT: The data contains Slack-formatted links like <URL|text>. You MUST preserve these
link formats exactly as-is in your answer so they render as clickable links in Slack."""

DEVOPS_SYNTHESIS_PROMPT = """Azure DevOps data ({query_type}):
{devops_data}

{team_context}
Question: {question}"""


async def handle_devops_question(
    question: str,
    user_id: str | None = None,
    channel_id: str | None = None,
) -> str | None:
    """Query Azure DevOps and synthesize an answer. Returns None if not configured."""
    config = get_config()
    if not config:
        return None

    client = DevOpsClient(config)
    try:
        await client.authenticate()
        devops_data, query_type = await query_devops(question, config, client)
    except Exception:
        logger.exception("Azure DevOps query failed")
        return None
    finally:
        await client.close()

    if not devops_data or devops_data.startswith("No "):
        return None

    # Optionally enrich with team knowledge
    team_context = ""
    try:
        from src.graph.client import search as graphiti_search

        results = await graphiti_search(question, num_results=5, group_ids=["global"])
        if results:
            from src.knowledge.retrieval import _deduplicate, _format_context

            results = _deduplicate(results)
            context = _format_context(results, max_chars=3000)
            team_context = f"Related team knowledge:\n{context}"
    except Exception:
        logger.debug("Graphiti search failed during DevOps question, continuing without it")

    answer = await achat(
        DEVOPS_SYNTHESIS_PROMPT.format(
            query_type=query_type,
            devops_data=devops_data,
            team_context=team_context,
            question=question,
        ),
        system=DEVOPS_SYNTHESIS_SYSTEM,
        model=settings.synthesis_model,
        max_tokens=8192,
        operation="devops_synthesis",
    )

    return answer
