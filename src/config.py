from functools import lru_cache

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "env_file_ignore_missing": True,
        "extra": "ignore",
    }

    # Slack
    slack_bot_token: str = ""
    slack_app_token: str = ""

    # Anthropic
    anthropic_api_key: str = ""

    # Google Gemini (optional — enables gemini-* models for extraction/intent)
    google_api_key: str = ""

    # Voyage AI
    voyage_api_key: str = ""

    # Neo4j
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "changeme"

    # PostgreSQL
    database_url: str = "postgresql+asyncpg://kb:changeme@localhost:5432/knowledgebase"

    # Web
    web_host: str = "0.0.0.0"
    web_port: int = 8000

    # Digest
    digest_channel_id: str = ""
    digest_cron_day: str = "mon"
    digest_cron_hour: int = 9
    # Per-project digests: "Oxiom:C0123ABC,Cloo:C0456DEF"
    digest_project_channels: str = ""
    # PR review nudge schedule
    pr_nudge_day: str = "mon-fri"
    pr_nudge_hour: int = 10
    pr_nudge_minute: int = 30
    pr_nudge_min_age_hours: int = 48

    # LLM model choices — tiered by task complexity:
    #   Gemini Flash:     entity extraction, internal scoring (cheapest, high volume)
    #   Claude 3 Haiku:   intent classification (cheap, simple task)
    #   Claude 3.5 Haiku: SQL generation (needs reasoning)
    #   Sonnet:           user-facing answers (highest quality)
    # Any model prefixed with "gemini-" routes to Google, otherwise Anthropic.
    intent_model: str = "gemini-2.5-flash"
    extraction_model: str = "gemini-2.5-flash"
    scoring_model: str = "gemini-2.5-flash"
    synthesis_model: str = "claude-sonnet-4-6"
    sql_model: str = "claude-haiku-4-5-20251001"

    # Embedding model
    embedding_model: str = "voyage-3"

    # External databases
    external_db_config_path: str = "external_databases.json"

    # Bot identity — tells the LLM who "we/us/our" refers to.
    # Example: "Terna Systems is an IoT company building connected machine control.
    #  Team members: Johan, Nick, Anders. Products: Hub, Oxiom, globalConnectivity."
    bot_context: str = ""
    # Team timezone for displaying dates/times (IANA format, e.g. Europe/Amsterdam)
    bot_timezone: str = "UTC"

    # Web monitoring
    monitor_news_channel: str = ""
    monitor_default_interval_hours: int = 24
    monitor_context: str = ""

    # Document source connectors (SharePoint, etc.)
    connector_config_path: str = "connectors.json"

    # Document publishing (SharePoint)
    publish_drive_id: str = ""
    publish_folder: str = ""
    publish_sync_interval_minutes: int = 30

    # Coding tasks (Claude Code + Azure DevOps)
    coding_repos_dir: str = "/app/repos"
    coding_default_timeout_minutes: int = 15
    coding_max_concurrent: int = 1
    coding_allowed_tools: str = "Edit,Write,WebFetch,Bash(git diff:*,git log:*,git status:*,git show:*,npm test:*,npm run:*,npx:*,python:*,python3:*,pytest:*,pip install:*,node:*,ls:*,cat:*,find:*,grep:*,head:*,tail:*,wc:*)"
    # "max" = use Claude Code Max subscription (login via docker exec),
    # "api" = use ANTHROPIC_API_KEY from env
    coding_claude_auth: str = "max"
    # Work item state transitions:
    #   pickup states: WI must be in one of these to be eligible
    #   in_progress state: set when bot starts working
    #   done state: set after PR is created (e.g. "Resolved", "To Verify", "Done")
    coding_wi_pickup_states: str = "To Do"
    coding_wi_in_progress_state: str = "Doing"
    coding_wi_done_state: str = "Done"
    # Interactive coding sessions
    coding_interactive_default: bool = False
    coding_session_timeout_hours: int = 24
    coding_kb_context_enabled: bool = True
    # PR review: auto-address review comments on bot-created PRs
    coding_pr_review_enabled: bool = True
    coding_pr_review_interval_minutes: int = 15

    @property
    def sync_database_url(self) -> str:
        return self.database_url.replace("+asyncpg", "").replace(
            "postgresql://", "postgresql+psycopg2://"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
