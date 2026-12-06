"""Alert service: watches the measurements stored in InfluxDB and publishes alerts to RabbitMQ.

    InfluxDB --(measurements)--> ALERT SERVICE --(alerts)--> RabbitMQ "alerts" --> notification service
    REST API --(thresholds)----^

It detects:  values outside the range of the tomato crop, a possible FIRE, and sensors that
stopped sending data. See README.md for the rules and every setting.
"""

import logging
import signal
import time

import pika

from config.settings import load_settings
from producers.alert_publisher import AlertPublisher
from rules.engine import AlertEngine
from rules.thresholds import ThresholdsClient
from sources.influxdb_source import InfluxSource
from monitor import Monitor

log = logging.getLogger("alert")


def stop_on_sigterm(signum, frame):
    raise KeyboardInterrupt   # `docker stop` sends SIGTERM: leave the loop cleanly


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("pika").setLevel(logging.CRITICAL)   # this service reports connection problems itself
    signal.signal(signal.SIGTERM, stop_on_sigterm)

    settings = load_settings()
    e = settings.engine
    log.info(
        "Rules: alert after %d reading(s), fire at >= %.0f C%s, sensor inactive after %ss",
        e.confirm_readings, e.fire_temperature_c,
        f" and air humidity <= {e.fire_humidity_pct:.0f} %" if e.fire_require_low_humidity else "",
        e.offline_seconds,
    )

    source = InfluxSource(
        settings.influx_url, settings.influx_token, settings.influx_org,
        settings.influx_bucket, settings.influx_measurement,
    )
    monitor = Monitor(
        settings,
        AlertEngine(e, time.time),
        ThresholdsClient(settings.rest_api_url, settings.thresholds_refresh_seconds),
        source,
        AlertPublisher(),
    )
    params = pika.ConnectionParameters(
        host=settings.rabbit_host,
        port=settings.rabbit_port,
        virtual_host=settings.rabbit_vhost,
        credentials=pika.PlainCredentials(settings.rabbit_user, settings.rabbit_password),
        heartbeat=60,
        connection_attempts=1,
        socket_timeout=5,
        blocked_connection_timeout=30,
    )
    try:
        monitor.run_forever(params)
    finally:
        source.close()


if __name__ == "__main__":
    main()
