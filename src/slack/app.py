from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from src.config import settings
from src.slack.handlers import register_handlers


def create_slack_app() -> tuple[App, SocketModeHandler]:
    app = App(token=settings.slack_bot_token)
    register_handlers(app)
    handler = SocketModeHandler(app, settings.slack_app_token)
    return app, handler
