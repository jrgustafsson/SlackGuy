from unittest.mock import AsyncMock, patch

import pytest

from src.knowledge.retrieval import (
    _build_group_ids,
    answer_question,
    catchup,
    discover_relationships,
)


# ---------------------------------------------------------------------------
# _build_group_ids
# ---------------------------------------------------------------------------

class TestBuildGroupIds:
    def test_global_only_when_no_user(self):
        assert _build_group_ids(None, None) == ["global"]

    def test_includes_user_private_group(self):
        ids = _build_group_ids("U123", None)
        assert "global" in ids
        assert "user_U123" in ids
        assert len(ids) == 2

    def test_includes_channel_group(self):
        ids = _build_group_ids(None, "C456")
        assert "global" in ids
        assert "channel_C456" in ids
        assert len(ids) == 2

    def test_includes_all_three(self):
        ids = _build_group_ids("U123", "C456")
        assert ids == ["global", "user_U123", "channel_C456"]


# ---------------------------------------------------------------------------
# Scope isolation: group_ids passed to graphiti_search
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@patch("src.knowledge.retrieval._log_query", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.achat", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.graphiti_search", new_callable=AsyncMock)
async def test_answer_question_with_results(mock_search, mock_achat, mock_log):
    mock_search.return_value = [
        {"fact": "Acme prefers quarterly billing", "name": "billing", "created_at": "2025-01-01"},
        {"fact": "Acme needs PDF invoices", "name": "invoicing", "created_at": "2025-01-02"},
    ]
    mock_achat.return_value = "Acme prefers quarterly billing and needs PDF invoices."

    answer = await answer_question("What are Acme's billing preferences?", user_id="U123")

    assert "billing" in answer.lower()
    mock_search.assert_awaited_once()
    mock_achat.assert_awaited_once()


@pytest.mark.asyncio
@patch("src.knowledge.retrieval._log_query", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.graphiti_search", new_callable=AsyncMock)
async def test_answer_question_no_results(mock_search, mock_log):
    mock_search.return_value = []

    answer = await answer_question("What is the meaning of life?")

    assert "don't have" in answer.lower()


@pytest.mark.asyncio
@patch("src.knowledge.retrieval._log_query", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.achat", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.graphiti_search", new_callable=AsyncMock)
async def test_answer_question_passes_group_ids_for_channel(mock_search, mock_achat, mock_log):
    """Questions from a channel should search global + user + channel groups."""
    mock_search.return_value = [
        {"fact": "test fact", "name": "test", "created_at": "2025-01-01"},
    ]
    mock_achat.return_value = "Answer."

    await answer_question("test?", user_id="U123", channel_id="C456")

    call_kwargs = mock_search.call_args
    assert call_kwargs.kwargs["group_ids"] == ["global", "user_U123", "channel_C456"]


@pytest.mark.asyncio
@patch("src.knowledge.retrieval._log_query", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.achat", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.graphiti_search", new_callable=AsyncMock)
async def test_answer_question_passes_group_ids_for_dm(mock_search, mock_achat, mock_log):
    """DM questions (no channel_id) should search global + user groups only."""
    mock_search.return_value = [
        {"fact": "private fact", "name": "secret", "created_at": "2025-01-01"},
    ]
    mock_achat.return_value = "Answer."

    await answer_question("test?", user_id="U999")

    call_kwargs = mock_search.call_args
    assert call_kwargs.kwargs["group_ids"] == ["global", "user_U999"]


@pytest.mark.asyncio
@patch("src.knowledge.retrieval._log_query", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.achat", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.graphiti_search", new_callable=AsyncMock)
async def test_answer_question_no_user_only_global(mock_search, mock_achat, mock_log):
    """Without user_id or channel_id, only global group is searched."""
    mock_search.return_value = []

    await answer_question("test?")

    call_kwargs = mock_search.call_args
    assert call_kwargs.kwargs["group_ids"] == ["global"]


@pytest.mark.asyncio
@patch("src.knowledge.retrieval._log_query", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.achat", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.graphiti_search", new_callable=AsyncMock)
async def test_other_user_cannot_see_private_learnings(mock_search, mock_achat, mock_log):
    """User B's search must NOT include user_A's private group."""
    mock_search.return_value = [
        {"fact": "some fact", "name": "x", "created_at": "2025-01-01"},
    ]
    mock_achat.return_value = "Answer."

    await answer_question("secret project?", user_id="USER_B", channel_id="C001")

    call_kwargs = mock_search.call_args
    group_ids = call_kwargs.kwargs["group_ids"]
    assert "user_USER_A" not in group_ids
    assert "user_USER_B" in group_ids
    assert "global" in group_ids


@pytest.mark.asyncio
@patch("src.knowledge.retrieval._log_query", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.achat", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.graphiti_search", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.find_paths_between", new_callable=AsyncMock)
async def test_discover_relationships_passes_group_ids(
    mock_paths, mock_search, mock_achat, mock_log,
):
    """discover_relationships should scope searches by group_ids."""
    mock_paths.return_value = []
    mock_search.return_value = [
        {"fact": "A relates to B", "name": "rel", "created_at": "2025-01-01"},
    ]
    mock_achat.return_value = "A connects to B."

    await discover_relationships("A", "B", user_id="U123", channel_id="C456")

    call_kwargs = mock_search.call_args
    assert call_kwargs.kwargs["group_ids"] == ["global", "user_U123", "channel_C456"]


@pytest.mark.asyncio
@patch("src.knowledge.retrieval._log_query", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.achat", new_callable=AsyncMock)
@patch("src.knowledge.retrieval.graphiti_search", new_callable=AsyncMock)
async def test_catchup_passes_group_ids(mock_search, mock_achat, mock_log):
    """catchup should scope searches by group_ids."""
    mock_search.return_value = [
        {"fact": "topic fact", "name": "topic", "created_at": "2025-01-01"},
    ]
    mock_achat.return_value = "Catchup summary."

    await catchup("some topic", user_id="U123", channel_id="C456")

    call_kwargs = mock_search.call_args
    assert call_kwargs.kwargs["group_ids"] == ["global", "user_U123", "channel_C456"]
