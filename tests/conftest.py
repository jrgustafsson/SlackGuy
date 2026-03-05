import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.db.models import Learning


@pytest.fixture
def sample_learning():
    return Learning(
        id=uuid.uuid4(),
        graphiti_ep_id="ep_123",
        original_text="Customer Acme prefers quarterly billing",
        scope="global",
        channel_id="C123",
        author_id="U456",
        author_name="testuser",
        source_msg_ts="1234567890.123456",
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
        is_deleted=False,
    )


@pytest.fixture
def mock_chat():
    with patch("src.llm.client.chat") as mock:
        yield mock


@pytest.fixture
def mock_graphiti():
    with patch("src.graph.client.get_graphiti") as mock:
        mock.return_value = MagicMock()
        yield mock.return_value
