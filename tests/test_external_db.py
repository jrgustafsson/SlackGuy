"""Tests for external database querying — SQL validator, router, config."""

import json
import os
import tempfile

import pytest

from src.external_db.config import ExternalDbConfig, load_configs
from src.external_db.router import route_question
from src.external_db.sql_validator import SqlValidationError, validate_and_fix


# ── SQL Validator Tests ──────────────────────────────────────────────

class TestSqlValidator:
    def test_valid_select(self):
        sql = validate_and_fix("SELECT * FROM users")
        assert sql.startswith("SELECT")
        assert "LIMIT 100" in sql

    def test_existing_limit_respected(self):
        sql = validate_and_fix("SELECT * FROM users LIMIT 50")
        assert "LIMIT 50" in sql

    def test_excessive_limit_capped(self):
        sql = validate_and_fix("SELECT * FROM users LIMIT 999", max_rows=100)
        assert "LIMIT 100" in sql

    def test_custom_max_rows(self):
        sql = validate_and_fix("SELECT * FROM users", max_rows=25)
        assert "LIMIT 25" in sql

    def test_block_insert(self):
        with pytest.raises(SqlValidationError):
            validate_and_fix("INSERT INTO users VALUES (1, 'test')")

    def test_block_update(self):
        with pytest.raises(SqlValidationError):
            validate_and_fix("UPDATE users SET name='hacked'")

    def test_block_delete(self):
        with pytest.raises(SqlValidationError):
            validate_and_fix("DELETE FROM users")

    def test_block_drop(self):
        with pytest.raises(SqlValidationError):
            validate_and_fix("DROP TABLE users")

    def test_block_alter(self):
        with pytest.raises(SqlValidationError):
            validate_and_fix("ALTER TABLE users ADD COLUMN x int")

    def test_block_truncate(self):
        with pytest.raises(SqlValidationError):
            validate_and_fix("TRUNCATE TABLE users")

    def test_block_insert_in_select(self):
        """INSERT hidden inside what looks like a SELECT subquery."""
        with pytest.raises(SqlValidationError, match="INSERT"):
            validate_and_fix("SELECT * FROM users WHERE id IN (INSERT INTO log VALUES(1))")

    def test_block_pg_sleep(self):
        with pytest.raises(SqlValidationError):
            validate_and_fix("SELECT pg_sleep(100)")

    def test_block_pg_catalog(self):
        with pytest.raises(SqlValidationError):
            validate_and_fix("SELECT * FROM pg_catalog.pg_tables")

    def test_block_information_schema(self):
        with pytest.raises(SqlValidationError):
            validate_and_fix("SELECT * FROM information_schema.tables")

    def test_block_non_select(self):
        with pytest.raises(SqlValidationError, match="Only SELECT"):
            validate_and_fix("EXPLAIN SELECT * FROM users")

    def test_empty_sql(self):
        with pytest.raises(SqlValidationError, match="Empty"):
            validate_and_fix("")

    def test_strip_line_comments(self):
        sql = validate_and_fix("SELECT * FROM users -- DROP TABLE users")
        assert "DROP" not in sql

    def test_strip_block_comments(self):
        sql = validate_and_fix("SELECT * FROM users /* DELETE FROM users */")
        assert "DELETE" not in sql

    def test_block_multi_statement(self):
        sql = validate_and_fix("SELECT 1; DROP TABLE users")
        assert "DROP" not in sql
        assert sql.strip().startswith("SELECT")

    def test_subquery_depth_ok(self):
        sql = validate_and_fix("SELECT * FROM (SELECT * FROM (SELECT 1) a) b")
        assert "SELECT" in sql

    def test_subquery_depth_4_ok(self):
        sql = validate_and_fix(
            "SELECT * FROM (SELECT * FROM (SELECT * FROM (SELECT * FROM (SELECT 1) d) a) b) c"
        )
        assert "SELECT" in sql

    def test_subquery_depth_exceeded(self):
        with pytest.raises(SqlValidationError, match="nesting too deep"):
            validate_and_fix(
                "SELECT * FROM (SELECT * FROM (SELECT * FROM (SELECT * FROM (SELECT * FROM (SELECT 1) e) d) a) b) c"
            )

    def test_comment_hiding_attack(self):
        # After stripping comments and multi-statement, the DELETE is removed,
        # and the remaining SELECT is valid. This tests the multi-statement block.
        sql = validate_and_fix("SELECT * FROM users; /* */ DELETE FROM users")
        assert "DELETE" not in sql
        assert sql.startswith("SELECT")

    def test_select_with_joins(self):
        sql = validate_and_fix(
            "SELECT u.name, o.total FROM users u JOIN orders o ON u.id = o.user_id"
        )
        assert "LIMIT 100" in sql

    def test_aggregate_query(self):
        sql = validate_and_fix("SELECT COUNT(*) FROM users GROUP BY status")
        assert "LIMIT 100" in sql

    def test_block_password_column(self):
        with pytest.raises(SqlValidationError, match="sensitive column"):
            validate_and_fix("SELECT username, password FROM users")

    def test_block_password_hash_column(self):
        with pytest.raises(SqlValidationError, match="sensitive column"):
            validate_and_fix("SELECT * FROM users WHERE password_hash = 'abc'")

    def test_block_api_key_column(self):
        with pytest.raises(SqlValidationError, match="sensitive column"):
            validate_and_fix("SELECT api_key FROM settings")

    def test_block_access_token_column(self):
        with pytest.raises(SqlValidationError, match="sensitive column"):
            validate_and_fix("SELECT access_token FROM oauth_tokens")

    def test_block_ssn_column(self):
        with pytest.raises(SqlValidationError, match="sensitive column"):
            validate_and_fix("SELECT name, ssn FROM employees")

    def test_block_credit_card_column(self):
        with pytest.raises(SqlValidationError, match="sensitive column"):
            validate_and_fix("SELECT credit_card FROM payments")

    def test_block_secret_column(self):
        with pytest.raises(SqlValidationError, match="sensitive column"):
            validate_and_fix("SELECT secret FROM api_clients")

    def test_allow_non_sensitive_columns(self):
        sql = validate_and_fix("SELECT name, email, status FROM users")
        assert "SELECT" in sql

    def test_block_excluded_table(self):
        with pytest.raises(SqlValidationError, match="excluded table"):
            validate_and_fix(
                "SELECT * FROM magic_tokens",
                exclude_tables=["magic_tokens", "sessions"],
            )

    def test_block_excluded_table_in_join(self):
        with pytest.raises(SqlValidationError, match="excluded table"):
            validate_and_fix(
                "SELECT t.id FROM trackers t JOIN sessions s ON t.id = s.tracker_id",
                exclude_tables=["sessions"],
            )

    def test_allow_non_excluded_table(self):
        sql = validate_and_fix(
            "SELECT * FROM trackers",
            exclude_tables=["sessions", "magic_tokens"],
        )
        assert "trackers" in sql


# ── Router Tests ─────────────────────────────────────────────────────

class TestRouter:
    @pytest.fixture
    def crm_config(self):
        return ExternalDbConfig(
            name="crm",
            display_name="CRM System",
            description="CRM database",
            env_prefix="EXT_DB_CRM",
            routing_keywords=["customer", "client", "account", "deal", "sales", "revenue"],
        )

    @pytest.fixture
    def iot_config(self):
        return ExternalDbConfig(
            name="iot",
            display_name="IoT Platform",
            description="IoT database",
            env_prefix="EXT_DB_IOT",
            routing_keywords=["device", "sensor", "tracker", "fleet", "battery", "firmware"],
        )

    def test_keyword_match_crm(self, crm_config, iot_config):
        configs, q = route_question("How many active customers do we have?", [crm_config, iot_config])
        assert len(configs) == 1
        assert configs[0].name == "crm"

    def test_keyword_match_iot(self, crm_config, iot_config):
        configs, q = route_question("What's our fleet status?", [crm_config, iot_config])
        assert len(configs) == 1
        assert configs[0].name == "iot"

    def test_no_match(self, crm_config, iot_config):
        configs, q = route_question("What's the weather today?", [crm_config, iot_config])
        assert len(configs) == 0

    def test_explicit_override(self, crm_config, iot_config):
        configs, q = route_question("query crm: show top accounts", [crm_config, iot_config])
        assert len(configs) == 1
        assert configs[0].name == "crm"
        assert q == "show top accounts"

    def test_explicit_override_unknown_db(self, crm_config):
        configs, q = route_question("query unknown: test", [crm_config])
        assert len(configs) == 0

    def test_empty_configs(self):
        configs, q = route_question("anything", [])
        assert len(configs) == 0

    def test_multiple_keyword_matches(self, crm_config, iot_config):
        # "customer device" matches both, should return both sorted by score
        configs, q = route_question("customer device status", [crm_config, iot_config])
        assert len(configs) == 2


# ── Config Tests ─────────────────────────────────────────────────────

class TestConfig:
    def test_load_missing_file(self):
        configs = load_configs("/nonexistent/path.json")
        assert configs == []

    def test_load_valid_config(self, tmp_path, monkeypatch):
        monkeypatch.setenv("EXT_DB_TEST_URL", "postgresql+asyncpg://localhost/test")
        config_data = {
            "databases": [
                {
                    "name": "test",
                    "display_name": "Test DB",
                    "description": "A test database",
                    "env_prefix": "EXT_DB_TEST",
                    "routing_keywords": ["test"],
                }
            ]
        }
        config_file = tmp_path / "test_config.json"
        config_file.write_text(json.dumps(config_data))

        configs = load_configs(str(config_file))
        assert len(configs) == 1
        assert configs[0].name == "test"
        assert configs[0].connection_url == "postgresql+asyncpg://localhost/test"

    def test_skip_db_without_url(self, tmp_path, monkeypatch):
        # Make sure env var is NOT set
        monkeypatch.delenv("EXT_DB_NOURL_URL", raising=False)
        config_data = {
            "databases": [
                {
                    "name": "nourl",
                    "display_name": "No URL DB",
                    "description": "Missing URL",
                    "env_prefix": "EXT_DB_NOURL",
                }
            ]
        }
        config_file = tmp_path / "test_config.json"
        config_file.write_text(json.dumps(config_data))

        configs = load_configs(str(config_file))
        assert len(configs) == 0

    def test_invalid_json(self, tmp_path):
        config_file = tmp_path / "bad.json"
        config_file.write_text("not json")
        configs = load_configs(str(config_file))
        assert configs == []
