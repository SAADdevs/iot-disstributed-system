"""All settings come from environment variables (see .env.example at the root of the project)."""

import os
import re
from dataclasses import dataclass

# Names shared with the alert service. They must be the same in both services.
ALERTS_EXCHANGE = "alerts"
NOTIFICATIONS_QUEUE = "notifications"
DEAD_EXCHANGE = "alerts.dead"
DEAD_QUEUE = "notifications.dead"


def _text(name, default=""):
    value = os.getenv(name, "").strip()
    return value or default


def _number(name, default, cast=int, minimum=None, maximum=None):
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError:
        raise SystemExit(f"{name} must be a number (got {raw!r})")
    if minimum is not None and value < minimum:
        raise SystemExit(f"{name} must be at least {minimum} (got {value})")
    if maximum is not None and value > maximum:
        raise SystemExit(f"{name} must be at most {maximum} (got {value})")
    return value


def _flag(name, default):
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise SystemExit(f"{name} must be true or false (got {raw!r})")


@dataclass(frozen=True)
class Settings:
    rabbit_host: str
    rabbit_port: int
    rabbit_user: str
    rabbit_password: str
    rabbit_vhost: str
    telegram_token: str          # empty = dry-run: messages are only written in the log
    telegram_chat_ids: tuple
    telegram_api_url: str
    telegram_timeout: float
    language: str                # "en" or "fr"
    max_backoff_seconds: float
    startup_message: bool


def load_settings():
    token = _text("TELEGRAM_BOT_TOKEN")
    chat_ids = tuple(c for c in re.split(r"[,\s;]+", _text("TELEGRAM_CHAT_ID")) if c)
    if token and not chat_ids:
        raise SystemExit("TELEGRAM_CHAT_ID is required when TELEGRAM_BOT_TOKEN is set")
    language = _text("NOTIFY_LANGUAGE", "en").lower()
    if language not in ("en", "fr"):
        raise SystemExit(f"NOTIFY_LANGUAGE must be en or fr (got {language!r})")
    return Settings(
        rabbit_host=_text("RABBITMQ_HOST", "localhost"),
        rabbit_port=_number("RABBITMQ_PORT", 5672, minimum=1),
        rabbit_user=_text("RABBITMQ_USERNAME", "guest"),
        rabbit_password=_text("RABBITMQ_PASSWORD", "guest"),
        rabbit_vhost=_text("RABBITMQ_VHOST", "/"),
        telegram_token=token,
        telegram_chat_ids=chat_ids,
        telegram_api_url=_text("TELEGRAM_API_URL", "https://api.telegram.org").rstrip("/"),
        telegram_timeout=_number("TELEGRAM_TIMEOUT_SECONDS", 10.0, float, minimum=1.0, maximum=30.0),
        language=language,
        # Kept below the RabbitMQ heartbeat (60 s): the connection stays alive while we wait.
        max_backoff_seconds=_number("NOTIFY_MAX_BACKOFF_SECONDS", 30.0, float, minimum=1.0, maximum=40.0),
        startup_message=_flag("NOTIFY_STARTUP_MESSAGE", True),
    )
