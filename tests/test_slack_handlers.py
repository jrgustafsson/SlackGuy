import re
import sys
from unittest.mock import MagicMock

# Pre-load src.slack.app as a mock to break the circular import chain
# (handlers -> slack.app -> handlers)
if "src.slack.app" not in sys.modules:
    sys.modules["src.slack.app"] = MagicMock()

from src.slack.handlers import BOT_MENTION_RE, CONNECT_RE, UPDATE_RE, DELETE_RE, CATCHUP_RE


def test_bot_mention_regex():
    assert BOT_MENTION_RE.sub("", "<@U12345> hello") == "hello"
    assert BOT_MENTION_RE.sub("", "<@BOTID> what do we know?") == "what do we know?"
    assert BOT_MENTION_RE.sub("", "no mention here") == "no mention here"


def test_update_regex():
    match = UPDATE_RE.search('update learning abc-123 "new text here"')
    assert match is not None
    assert match.group(1) == "abc-123"
    assert match.group(2) == "new text here"


def test_delete_regex():
    match = DELETE_RE.search("delete learning abc-123")
    assert match is not None
    assert match.group(1) == "abc-123"


def test_connect_regex():
    match = CONNECT_RE.search("What connects Acme to billing issues?")
    assert match is not None
    assert match.group(1).strip() == "Acme"
    assert match.group(2).strip() == "billing issues"


def test_catchup_regex():
    match = CATCHUP_RE.search("catch me up on product features")
    assert match is not None
    assert match.group(1) == "product features"

    match2 = CATCHUP_RE.search("catch up on billing")
    assert match2 is not None
    assert match2.group(1) == "billing"
