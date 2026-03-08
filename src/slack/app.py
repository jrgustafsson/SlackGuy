import logging

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from src.config import settings
from src.slack.handlers import register_handlers

logger = logging.getLogger(__name__)

# Bot identity, populated at startup
bot_name: str = "KnowledgeBot"
bot_user_id: str = ""


_app: App | None = None


def get_slack_client():
    """Get the Slack WebClient from the running app."""
    if _app:
        return _app.client
    return None


def create_slack_app() -> tuple[App, SocketModeHandler]:
    global bot_name, bot_user_id, _app

    app = App(token=settings.slack_bot_token)
    _app = app

    # Fetch the bot's name from Slack (auth.test needs no extra scopes)
    try:
        auth = app.client.auth_test()
        bot_user_id = auth.get("user_id", "")
        bot_name = auth.get("user", "KnowledgeBot")
        logger.info("Bot identity: %s (ID: %s)", bot_name, bot_user_id)
    except Exception:
        logger.warning("Could not fetch bot name from Slack, using default", exc_info=True)

    register_handlers(app)
    handler = SocketModeHandler(app, settings.slack_app_token)
    return app, handler
