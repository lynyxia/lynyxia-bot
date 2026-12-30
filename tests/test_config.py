import pytest
from pydantic import SecretStr, ValidationError

from bot.config import (
    DatabaseSettings,
    LiveSettings,
    LLMEndpoint,
    LLMSettings,
    ReportSettings,
    Settings,
    TwitchSettings,
)


def test_secrets_are_redacted(settings) -> None:
    assert "test-client-secret" not in repr(settings)
    assert "test-password" not in repr(settings.database)


def test_database_dsn_is_built_from_parts(settings) -> None:
    assert settings.database.dsn == (
        "postgresql+asyncpg://bot:test-password@localhost:5432/test_twitch_bot"
    )


def test_database_dsn_url_override() -> None:
    override = "postgresql+asyncpg://u:p@db:5432/example"
    config = DatabaseSettings(url=override, password=SecretStr("ignored"))
    assert config.dsn == override


def twitch_settings(**overrides: object) -> TwitchSettings:
    values: dict[str, object] = {
        "client_id": "id",
        "client_secret": SecretStr("secret"),
        "bot_username": "bot",
        "bot_id": "42",
        "channel": ["channel"],
        "channel_id": ["7"],
    }
    values.update(overrides)
    return TwitchSettings(**values)  # type: ignore[arg-type]


def test_twitch_ids_must_be_numeric() -> None:
    with pytest.raises(ValidationError):
        twitch_settings(bot_id="not-a-number")

    with pytest.raises(ValidationError):
        twitch_settings(channel_id=["7", "not-a-number"], channel=["a", "b"])


def test_single_channel_strings_are_normalized() -> None:
    config = twitch_settings(channel="channel", channel_id="7")
    assert config.channel == ["channel"]
    assert config.channel_id == ["7"]


def test_multiple_channels_are_accepted() -> None:
    config = twitch_settings(channel=["a", "b"], channel_id=["7", "8"])
    assert config.channel_id == ["7", "8"]


def test_duplicate_channel_ids_are_rejected() -> None:
    with pytest.raises(ValidationError, match="unique"):
        twitch_settings(channel=["a", "b"], channel_id=["7", "7"])


def test_channel_lists_must_match_in_length() -> None:
    with pytest.raises(ValidationError, match="length"):
        twitch_settings(channel=["a"], channel_id=["7", "8"])


def test_oauth_redirect_uri_must_be_http() -> None:
    with pytest.raises(ValidationError, match="http"):
        twitch_settings(oauth_redirect_uri="localhost:8080/callback")


def test_oauth_scopes_accept_single_string() -> None:
    config = twitch_settings(oauth_scopes="user:read:chat")
    assert config.oauth_scopes == ["user:read:chat"]


def test_banned_phrase_config(settings) -> None:
    assert settings.chat.banned_phrases == []
    assert (
        settings.chat.banned_phrase_replacement
        == "[System] Blocklisted phrase detected in reply... Aborting."
    )

    configured = Settings(
        twitch=settings.twitch,
        database=settings.database,
        chat={
            "banned_phrases": ["  Bad Word ", "bad word", ""],
            "banned_phrase_replacement": "[filtered]",
        },
    )
    assert configured.chat.banned_phrases == ["bad word"]
    assert configured.chat.banned_phrase_replacement == "[filtered]"


def test_chat_settings_defaults_and_bounds(settings) -> None:
    assert settings.chat.min_interval_seconds == 1.5
    assert settings.chat.queue_maxsize == 100
    with pytest.raises(ValidationError):
        Settings(
            twitch=settings.twitch,
            database=settings.database,
            chat={"min_interval_seconds": -1},
        )


def test_default_channel_scopes(settings) -> None:
    assert settings.twitch.channel_scopes == ["channel:bot"]
    assert twitch_settings(channel_scopes="channel:bot").channel_scopes == ["channel:bot"]


def test_defaults_include_all_foundations_modules(settings) -> None:
    assert settings.enabled_modules == [
        "chat_logger",
        "quotes",
        "ecount",
        "lines",
        "ai_chat",
        "lynyxia",
        "livepass",
        "echo",
        "hangman",
        "trivia",
        "pyramid",
        "unused_emotes",
        "emote_sets",
    ]


def test_report_settings_normalize_url_prefix() -> None:
    reports = ReportSettings(url_prefix=" https://reports.example.com/ ")
    assert reports.url_prefix == "https://reports.example.com"
    assert reports.reports_dir == "reports"
    with pytest.raises(ValidationError):
        ReportSettings(url_prefix="reports.example.com")


def test_live_gate_defaults_and_list_normalization() -> None:
    live = LiveSettings()
    assert live.enabled is True
    assert live.poll_interval_seconds == 60.0
    assert set(live.exempt_commands) == {
        "chatset",
        "livepass",
        "lynyxia",
        "guess",
    }
    assert LiveSettings(exempt_commands="livepass").exempt_commands == ["livepass"]
    assert LiveSettings(poll_interval_seconds=30).poll_interval_seconds == 30.0
    assert LiveSettings(poll_interval_seconds=120).poll_interval_seconds == 120.0
    with pytest.raises(ValidationError):
        LiveSettings(poll_interval_seconds=29)
    with pytest.raises(ValidationError):
        LiveSettings(poll_interval_seconds=121)


def test_llm_endpoints_are_normalized_and_secrets_redacted() -> None:
    llm = LLMSettings(
        endpoints={
            "OpenRouter": {
                "base_url": "https://openrouter.ai/api/v1/",
                "api_key": "super-secret",
                "default_model": " openai/gpt-4o-mini ",
            }
        }
    )
    assert list(llm.endpoints) == ["openrouter"]
    assert isinstance(llm.endpoints["openrouter"], LLMEndpoint)
    assert llm.endpoints["openrouter"].base_url == "https://openrouter.ai/api/v1"
    assert llm.endpoints["openrouter"].default_model == "openai/gpt-4o-mini"
    assert llm.default_endpoint == "openrouter"
    assert "super-secret" not in repr(llm)


def test_llm_explicit_default_endpoint_is_honored() -> None:
    endpoints = {
        "a": {"base_url": "https://a.example/v1", "api_key": "x"},
        "b": {"base_url": "https://b.example/v1", "api_key": "y"},
    }
    assert LLMSettings(endpoints=endpoints, default_endpoint="B").default_endpoint == "b"


def test_llm_unknown_default_endpoint_is_rejected() -> None:
    with pytest.raises(ValidationError, match="must name a configured endpoint"):
        LLMSettings(
            endpoints={"a": {"base_url": "https://a.example/v1", "api_key": "x"}},
            default_endpoint="missing",
        )


def test_llm_endpoint_requires_http_url() -> None:
    with pytest.raises(ValidationError, match="http"):
        LLMEndpoint(base_url="ftp://example.com", api_key=SecretStr("x"))
