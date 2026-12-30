"""Configuration from environment variables, validated at start-up."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DICTIONARY = PROJECT_ROOT / "data" / "dictionary.tsv"


class ConfigError(Exception):
    """Raised for invalid configuration. Never includes secret values."""


def _bool(name: str, raw: str | None, default: bool) -> bool:
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false")


def _int(name: str, raw: str | None, default: int, minimum: int = 0) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    return value


def _admin_ids(raw: str | None) -> frozenset[int]:
    if not raw:
        return frozenset()
    ids = set()
    for part in raw.replace(" ", "").split(","):
        if not part:
            continue
        if not part.lstrip("-").isdigit():
            raise ConfigError("ADMIN_IDS must be a comma-separated list of numeric Telegram IDs")
        ids.add(int(part))
    return frozenset(ids)


def _gist_id(raw: str | None) -> str:
    value = (raw or "").strip()
    if not value:
        return ""
    if not re.fullmatch(r"[0-9a-fA-F]{20,64}", value):
        raise ConfigError("DECK_GIST_ID must be the hex id of a GitHub gist")
    return value


def _gist_file(raw: str | None) -> str:
    value = (raw or "").strip() or "deck.md"
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", value):
        raise ConfigError("DECK_GIST_FILE must be a plain file name")
    return value


def _backup_bucket(env: dict[str, str]) -> dict[str, str]:
    """The bucket for copies of the database: all of it or nothing. A mistake
    here turns the feature off, it does not stop the bot."""
    names = ("BACKUP_BUCKET", "BACKUP_ENDPOINT", "BACKUP_ACCESS_KEY_ID", "BACKUP_SECRET_ACCESS_KEY")
    values = {name.lower(): (env.get(name) or "").strip() for name in names}
    if not any(values.values()):
        return {}
    values["backup_endpoint"] = values["backup_endpoint"].rstrip("/")
    problem = ""
    if not all(values.values()):
        problem = "set all of " + ", ".join(names)
    elif not re.fullmatch(r"https://[A-Za-z0-9.-]+", values["backup_endpoint"]):
        problem = "BACKUP_ENDPOINT must look like https://storage.example.com"
    elif not re.fullmatch(r"[a-z0-9][a-z0-9.-]+", values["backup_bucket"]):
        problem = "BACKUP_BUCKET must be the S3 name of the bucket"
    if problem:
        logging.getLogger(__name__).warning("copies in a bucket are off: %s", problem)
        return {}
    return values | {"backup_region": (env.get("BACKUP_REGION") or "").strip() or "auto"}


def _chat_id(raw: str | None) -> str:
    value = (raw or "").strip()
    if value and not re.fullmatch(r"-?\d+", value):
        raise ConfigError("DRIP_CHAT_ID must be a numeric Telegram chat id")
    return value


def _date(name: str, raw: str | None) -> date:
    value = (raw or "").strip() or "2026-10-08"
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ConfigError(f"{name} must be YYYY-MM-DD") from None


_WEEKDAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _days(raw: str | None) -> frozenset[int]:
    """DRIP_DAYS, the same format as drip.py: 'mon,wed,thu,sat'. Empty = every day."""
    names = [part.strip().lower()[:3] for part in (raw or "").replace(" ", ",").split(",") if part.strip()]
    if not names:
        return frozenset(range(7))
    if any(name not in _WEEKDAYS for name in names):
        raise ConfigError("DRIP_DAYS must list days like mon,wed,thu,sat")
    return frozenset(_WEEKDAYS[name] for name in names)


def _timezone(raw: str | None) -> str:
    value = (raw or "").strip() or "Europe/Lisbon"
    try:
        ZoneInfo(value)
    except ZoneInfoNotFoundError:
        raise ConfigError("DRIP_TZ must be an IANA timezone like Europe/Lisbon") from None
    return value


def _bot_username(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    name = raw.strip().lstrip("@")
    if not name.replace("_", "").isalnum() or not name.lower().endswith("bot"):
        raise ConfigError("REDIRECT_TO_BOT must be a bot username like @my_new_bot")
    return name


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str = field(repr=False)
    anthropic_api_key: str | None = field(default=None, repr=False)
    google_translate_api_key: str | None = field(default=None, repr=False)
    # Speech to text for «Говоріння»; without the key the section is hidden.
    elevenlabs_api_key: str | None = field(default=None, repr=False)
    elevenlabs_model: str = "scribe_v3"
    speech_daily_minutes: int = 30
    speech_user_daily_minutes: int = 15
    admin_ids: frozenset[int] = frozenset()
    database_path: Path = Path("data/runtime/bot.sqlite3")
    dictionary_path: Path = DEFAULT_DICTIONARY
    store_raw_text: bool = False
    log_level: str = "INFO"
    llm_model: str = "claude-haiku-5-5"
    # A stronger model translates, reads handouts (photos, PDFs), grades letters and talks;
    # everything else stays on llm_model.
    llm_lesson_model: str = "claude-sonnet-5-5"
    llm_daily_limit: int = 500
    llm_user_daily_limit: int = 60
    max_input_length: int = 1000
    max_tts_length: int = 300
    user_rate_limit_per_minute: int = 20
    max_concurrent_requests: int = 8
    http_timeout_seconds: float = 8.0
    retention_days: int = 180
    redirect_to_bot: str | None = None
    github_token: str | None = field(default=None, repr=False)
    deck_gist_id: str = ""
    deck_gist_file: str = "deck.md"
    teacher_ids: frozenset[int] = frozenset()
    drip_chat_id: str = ""
    drip_start: date = date(2026, 10, 8)
    drip_tz: str = "Europe/Lisbon"
    drip_days: frozenset[int] = frozenset(range(7))
    # Daily copies of the database outside its volume; empty = only on the volume.
    backup_bucket: str = ""
    backup_endpoint: str = ""
    backup_region: str = "auto"
    backup_access_key_id: str = field(default="", repr=False)
    backup_secret_access_key: str = field(default="", repr=False)

    @property
    def llm_enabled(self) -> bool:
        return bool(self.anthropic_api_key)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        env = dict(os.environ) if env is None else env
        token = (env.get("TELEGRAM_BOT_TOKEN") or "").strip()
        if not token:
            raise ConfigError(
                "TELEGRAM_BOT_TOKEN is not set. Copy .env.example to .env "
                "or set the variable in your hosting provider."
            )
        if ":" not in token:
            raise ConfigError("TELEGRAM_BOT_TOKEN has an unexpected format (value not shown)")

        log_level = (env.get("LOG_LEVEL") or "INFO").strip().upper()
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ConfigError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
        github_token = (env.get("GITHUB_TOKEN") or "").strip() or None
        deck_gist_id = _gist_id(env.get("DECK_GIST_ID"))
        if bool(github_token) != bool(deck_gist_id):
            # Half-configured deck: keep the bot running and leave the feature off.
            logging.getLogger(__name__).warning(
                "class deck is off: set both GITHUB_TOKEN and DECK_GIST_ID (only one of them is set)"
            )
            github_token, deck_gist_id = None, ""

        return cls(
            telegram_bot_token=token,
            anthropic_api_key=(env.get("ANTHROPIC_API_KEY") or "").strip() or None,
            google_translate_api_key=(env.get("GOOGLE_TRANSLATE_API_KEY") or "").strip() or None,
            elevenlabs_api_key=(env.get("ELEVENLABS_API_KEY") or "").strip() or None,
            elevenlabs_model=(env.get("ELEVENLABS_MODEL") or "scribe_v3").strip(),
            speech_daily_minutes=_int("SPEECH_DAILY_MINUTES", env.get("SPEECH_DAILY_MINUTES"), 30),
            speech_user_daily_minutes=_int(
                "SPEECH_USER_DAILY_MINUTES", env.get("SPEECH_USER_DAILY_MINUTES"), 15, 1
            ),
            admin_ids=_admin_ids(env.get("ADMIN_IDS")),
            database_path=Path(env.get("DATABASE_PATH") or "data/runtime/bot.sqlite3"),
            dictionary_path=Path(env.get("DICTIONARY_PATH") or DEFAULT_DICTIONARY),
            store_raw_text=_bool("STORE_RAW_TEXT", env.get("STORE_RAW_TEXT"), False),
            log_level=log_level,
            llm_model=(env.get("LLM_MODEL") or "claude-haiku-5-5").strip(),
            llm_lesson_model=(env.get("LLM_LESSON_MODEL") or "claude-sonnet-5-5").strip(),
            llm_daily_limit=_int("LLM_DAILY_LIMIT", env.get("LLM_DAILY_LIMIT"), 500),
            llm_user_daily_limit=_int("LLM_USER_DAILY_LIMIT", env.get("LLM_USER_DAILY_LIMIT"), 60, 1),
            max_input_length=_int("MAX_INPUT_LENGTH", env.get("MAX_INPUT_LENGTH"), 1000, 10),
            max_tts_length=_int("MAX_TTS_LENGTH", env.get("MAX_TTS_LENGTH"), 300, 10),
            user_rate_limit_per_minute=_int(
                "USER_RATE_LIMIT_PER_MINUTE", env.get("USER_RATE_LIMIT_PER_MINUTE"), 20, 1
            ),
            max_concurrent_requests=_int("MAX_CONCURRENT_REQUESTS", env.get("MAX_CONCURRENT_REQUESTS"), 8, 1),
            retention_days=_int("RETENTION_DAYS", env.get("RETENTION_DAYS"), 180, 1),
            redirect_to_bot=_bot_username(env.get("REDIRECT_TO_BOT")),
            github_token=github_token,
            deck_gist_id=deck_gist_id,
            deck_gist_file=_gist_file(env.get("DECK_GIST_FILE")),
            teacher_ids=_admin_ids(env.get("TEACHER_IDS")),
            drip_chat_id=_chat_id(env.get("DRIP_CHAT_ID")),
            drip_start=_date("DRIP_START", env.get("DRIP_START")),
            drip_tz=_timezone(env.get("DRIP_TZ")),
            drip_days=_days(env.get("DRIP_DAYS")),
            **_backup_bucket(env),
        )
