"""The main loop of the alert service.

    every POLL_INTERVAL_SECONDS:
        1. read the new measurements from InfluxDB            (sources/influxdb_source.py)
        2. give each one to the rules, with the thresholds     (rules/engine.py, rules/thresholds.py)
        3. look for sensors that stopped sending data          (rules/engine.py)
        4. publish the alerts to RabbitMQ, exchange "alerts"   (producers/alert_publisher.py)

If InfluxDB is down the cycle is skipped and tried again later: nothing can be checked without
data, and "no data" is not reported as "sensor inactive" while the database itself is unreachable.
If RabbitMQ is down the alerts wait in the publisher outbox and are sent after the reconnection.
"""

import logging
import time

import pika

log = logging.getLogger("alert.monitor")

NETWORK_ERRORS = (pika.exceptions.AMQPError, OSError)
FIRST_WINDOW_SECONDS = 60     # at start-up, look at the last minute of data


def describe(exc):
    text = str(exc).strip()
    text = text.splitlines()[0][:200] if text else ""
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


class Monitor:
    def __init__(self, settings, engine, thresholds, source, publisher, clock=time.time):
        self.settings = settings
        self.engine = engine
        self.thresholds = thresholds
        self.source = source
        self.publisher = publisher
        self.clock = clock
        self.bootstrapped = False
        self.influx_down = False
        self.window = FIRST_WINDOW_SECONDS

    # ------------------------------------------------------------------ one cycle
    def bootstrap(self):
        """Learn which sensors exist and when each one was last seen (sensors that were already
        silent before this service started must be detected too)."""
        known = self.source.last_seen(self.settings.engine.forget_seconds)
        for sensor_id, epoch in known.items():
            self.engine.note_sensor(sensor_id, epoch)
        log.info("Watching %d sensor(s) found in InfluxDB: %s", len(known), ", ".join(sorted(known)) or "-")
        self.bootstrapped = True

    def cycle(self):
        """One check. Returns the number of readings examined, or None if InfluxDB failed."""
        try:
            if not self.bootstrapped:
                self.bootstrap()
            readings = self.source.new_readings(self.window)
        except Exception as exc:  # noqa: BLE001 - InfluxDB unreachable, bad token, ...
            if not self.influx_down:
                log.warning("Cannot read InfluxDB (%s). Checks are paused, retrying every cycle.", describe(exc))
            self.influx_down = True
            return None
        if self.influx_down:
            log.info("InfluxDB is reachable again")
            self.influx_down = False
        self.window = max(3 * self.settings.poll_interval_seconds, 30)

        thresholds = self.thresholds.get()
        events = []
        for reading in readings:
            try:
                events.extend(self.engine.process(reading, thresholds))
            except ValueError as exc:
                log.error("Ignoring an unusable measurement %r (%s)", reading, describe(exc))
        events.extend(self.engine.check_offline())
        self.publisher.add(events)
        return len(readings)

    # --------------------------------------------------------------- RabbitMQ loop
    def run_forever(self, params):
        reported = False
        while True:
            connection = None
            try:
                connection = pika.BlockingConnection(params)
                self.publisher.attach(connection.channel())
                log.info("Connected to RabbitMQ, checking InfluxDB every %ss", self.settings.poll_interval_seconds)
                reported = False
                self.publisher.flush()      # alerts that waited during an outage
                while True:
                    self.cycle()
                    self.publisher.flush()
                    # Like time.sleep, but keeps the RabbitMQ connection alive.
                    connection.sleep(self.settings.poll_interval_seconds)
            except KeyboardInterrupt:
                log.info("Stopping")
                return
            except NETWORK_ERRORS as exc:
                if not reported:
                    log.warning("RabbitMQ connection problem (%s). Retrying every 3s...", describe(exc))
                    reported = True
                time.sleep(3)
            finally:
                try:
                    if connection is not None and connection.is_open:
                        connection.close()
                except Exception:  # noqa: BLE001 - closing a dead connection may raise anything
                    pass
