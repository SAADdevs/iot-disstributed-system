"""All settings come from environment variables (see .env.example at the root of the project)."""

import os
from dataclasses import dataclass

from rules.engine import EngineSettings

# Names shared with the notification service. They must be the same in both services.
ALERTS_EXCHANGE = "alerts"
NOTIFICATIONS_QUEUE = "notifications"
DEAD_EXCHANGE = "alerts.dead"
DEAD_QUEUE = "notifications.dead"


def _text(name, default):
    value = os.getenv(name, "").strip()
    return value or default


def _number(name, default, cast=int, minimum=None):
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError:
        raise SystemExit(f"{name} must be a number (got {raw!r})")
    if minimum is not None and value < minimum:
        raise SystemExit(f"{name} must be at least {minimum} (got {value})")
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
    influx_url: str
    influx_token: str
    influx_org: str
    influx_bucket: str
    influx_measurement: str
    poll_interval_seconds: float
    rest_api_url: str
    thresholds_refresh_seconds: int
    engine: EngineSettings


def load_settings():
    engine = EngineSettings(
        confirm_readings=_number("ALERT_CONFIRM_READINGS", 2, minimum=1),
        resolve_readings=_number("ALERT_RESOLVE_READINGS", 3, minimum=1),
        repeat_seconds=_number("ALERT_REPEAT_SECONDS", 600, minimum=0),
        fire_temperature_c=_number("FIRE_TEMPERATURE_C", 50.0, float),
        fire_humidity_pct=_number("FIRE_HUMIDITY_PCT", 25.0, float),
        fire_require_low_humidity=_flag("FIRE_REQUIRE_LOW_HUMIDITY", True),
        fire_confirm_readings=_number("FIRE_CONFIRM_READINGS", 2, minimum=1),
        fire_repeat_seconds=_number("FIRE_REPEAT_SECONDS", 60, minimum=0),
        offline_seconds=_number("SENSOR_OFFLINE_SECONDS", 120, minimum=0),
        forget_seconds=_number("SENSOR_FORGET_SECONDS", 86400, minimum=60),
    )
    token = _text("INFLUXDB_TOKEN", "")
    org = _text("INFLUXDB_ORG", "")
    if not token or not org:
        raise SystemExit("INFLUXDB_TOKEN and INFLUXDB_ORG are required (see .env.example)")
    return Settings(
        rabbit_host=_text("RABBITMQ_HOST", "localhost"),
        rabbit_port=_number("RABBITMQ_PORT", 5672, minimum=1),
        rabbit_user=_text("RABBITMQ_USERNAME", "guest"),
        rabbit_password=_text("RABBITMQ_PASSWORD", "guest"),
        rabbit_vhost=_text("RABBITMQ_VHOST", "/"),
        influx_url=_text("INFLUXDB_URL", "http://localhost:8086"),
        influx_token=token,
        influx_org=org,
        influx_bucket=_text("INFLUXDB_BUCKET", "iot-bucket"),
        influx_measurement=_text("INFLUXDB_MEASUREMENT", "sensors"),
        poll_interval_seconds=_number("POLL_INTERVAL_SECONDS", 5.0, float, minimum=1.0),
        rest_api_url=_text("REST_API_URL", "http://rest-api:3000"),
        thresholds_refresh_seconds=_number("THRESHOLDS_REFRESH_SECONDS", 30, minimum=1),
        engine=engine,
    )
