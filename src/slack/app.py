import logging

from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_sdk import WebClient

from src.config import settings
from src.slack.handlers import register_handlers

logger = logging.getLogger(__name__)

# Bot identity, populated at startup
bot_name: str = "KnowledgeBot"
bot_user_id: str = ""


def create_slack_app() -> tuple[App, SocketModeHandler]:
    global bot_name, bot_user_id

    app = App(token=settings.slack_bot_token)

    # Fetch the bot's actual display name from Slack
    try:
        client = WebClient(token=settings.slack_bot_token)
        auth = client.auth_test()
        bot_user_id = auth.get("user_id", "")
        # auth_test returns the bot username; get the display name from user info
        if bot_user_id:
            info = client.users_info(user=bot_user_id)
            profile = info.get("user", {}).get("profile", {})
            bot_name = (
                profile.get("display_name")
                or profile.get("real_name")
                or info.get("user", {}).get("real_name")
                or auth.get("user", "KnowledgeBot")
            )
        else:
            bot_name = auth.get("user", "KnowledgeBot")
        logger.info("Bot identity: %s (ID: %s)", bot_name, bot_user_id)
    except Exception:
        logger.warning("Could not fetch bot name from Slack, using default", exc_info=True)

    register_handlers(app)
    handler = SocketModeHandler(app, settings.slack_app_token)
    return app, handler
