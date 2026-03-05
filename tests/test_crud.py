import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.db.models import Learning


@pytest.mark.asyncio
@patch("src.knowledge.crud.async_session")
async def test_list_learnings(mock_session_factory):
    from src.knowledge.crud import list_learnings

    learning = Learning(
        id=uuid.uuid4(),
        original_text="Test learning",
        author_id="U123",
        scope="global",
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        is_deleted=False,
    )

    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [learning]

    mock_session = AsyncMock()
    mock_session.__aenter__ = AsyncMock(return_value=mock_session)
    mock_session.__aexit__ = AsyncMock(return_value=False)
    mock_session.execute = AsyncMock(return_value=mock_result)
    mock_session_factory.return_value = mock_session

    result = await list_learnings(author_id="U123")
    assert len(result) == 1
    assert result[0].original_text == "Test learning"
