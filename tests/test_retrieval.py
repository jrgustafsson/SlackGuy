from unittest.mock import AsyncMock, patch

import pytest

from src.knowledge.retrieval import answer_question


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
