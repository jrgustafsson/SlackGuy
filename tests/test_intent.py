from unittest.mock import patch

from src.knowledge.intent import classify_intent


def test_command_patterns():
    assert classify_intent("update learning abc-123 \"new text\"") == "COMMAND:UPDATE"
    assert classify_intent("delete learning abc-123") == "COMMAND:DELETE"
    assert classify_intent("list my learnings") == "COMMAND:LIST"
    assert classify_intent("list learnings") == "COMMAND:LIST"
    assert classify_intent("list learnings about \"Acme\"") == "COMMAND:SEARCH"
    assert classify_intent("catch me up on product features") == "COMMAND:CATCHUP"
    assert classify_intent("catch up on billing") == "COMMAND:CATCHUP"
    assert classify_intent("export") == "COMMAND:EXPORT"
    assert classify_intent("help") == "COMMAND:HELP"
    assert classify_intent("remind me in 2 hours about the meeting") == "COMMAND:REMIND"
    assert classify_intent("remind me tomorrow to check the deploy") == "COMMAND:REMIND"
    assert classify_intent("action points") == "COMMAND:ACTION_POINTS"
    assert classify_intent("action items from this thread") == "COMMAND:ACTION_POINTS"
    assert classify_intent("extract actions") == "COMMAND:ACTION_POINTS"
    assert classify_intent("meeting actions") == "COMMAND:ACTION_POINTS"


@patch("src.knowledge.intent.chat")
def test_llm_classification_learning(mock_chat):
    mock_chat.return_value = "LEARNING"
    result = classify_intent("Customer Acme prefers quarterly billing")
    assert result == "LEARNING"
    mock_chat.assert_called_once()


@patch("src.knowledge.intent.chat")
def test_llm_classification_question(mock_chat):
    mock_chat.return_value = "QUESTION"
    result = classify_intent("What do we know about Acme?")
    assert result == "QUESTION"


@patch("src.knowledge.intent.chat")
def test_llm_classification_fallback(mock_chat):
    mock_chat.return_value = "GARBAGE"
    result = classify_intent("some random message")
    assert result == "LEARNING"
