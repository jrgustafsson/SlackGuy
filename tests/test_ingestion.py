from unittest.mock import AsyncMock, patch

import pytest

from src.knowledge.ingestion import ingest_learning


@pytest.mark.asyncio
@patch("src.knowledge.ingestion.async_session")
@patch("src.knowledge.ingestion.add_episode", new_callable=AsyncMock)
async def test_ingest_learning(mock_add_episode, mock_session_factory):
    mock_add_episode.return_value = "ep_test_123"

    mock_session = AsyncMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)
    mock_session_factory.return_value = mock_session

    learning = await ingest_learning(
        text="Acme prefers quarterly billing",
        author_id="U123",
        author_name="testuser",
        channel_id="C456",
    )

    assert learning.original_text == "Acme prefers quarterly billing"
    assert learning.author_id == "U123"
    assert learning.graphiti_ep_id == "ep_test_123"
    assert learning.scope == "global"
    mock_add_episode.assert_awaited_once()
