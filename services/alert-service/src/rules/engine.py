"""The alert rules. Pure logic: no network, no RabbitMQ, so it is easy to test.

The engine receives one sensor reading at a time (read from InfluxDB, plus the current
thresholds from the REST API) and returns the list of alert events that must be sent. It knows 3 kinds of alerts:

    kind "fire"       temperature >= FIRE_TEMPERATURE_C and air humidity <= FIRE_HUMIDITY_PCT
                      (a missing humidity does not block it) (critical)
    kind "threshold"  a value is outside the range allowed for the crop (tomato): the
                      thresholds come from the REST API (warning)
    kind "offline"    a sensor sent nothing for SENSOR_OFFLINE_SECONDS (warning)

Why not alert on a single reading? A sensor can produce one wrong value (the simulator
does it on purpose, and a real DHT11 does it too). An alert is raised only after
`confirm_readings` consecutive bad readings, and it is closed ("resolved") only after
`resolve_readings` consecutive good readings. While an alert stays active it is repeated
every `repeat_seconds`, never more often, so Telegram is not flooded.

Each alert has a life cycle kept in a Tracker:   OK --(N bad readings)--> FIRING
                                                 FIRING --(M good readings)--> OK
"""

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

METRICS = ("temperature", "humidity", "soil_humidity")


@dataclass(frozen=True)
class EngineSettings:
    confirm_readings: int = 2          # bad readings in a row before a threshold alert
    resolve_readings: int = 3          # good readings in a row before "back to normal"
    repeat_seconds: int = 600          # reminder period of an alert that is still active
    fire_temperature_c: float = 50.0   # fire: temperature at or above this value...
    fire_humidity_pct: float = 25.0    # ...and air humidity at or below this value
    fire_require_low_humidity: bool = True  # False: temperature alone is enough
    fire_confirm_readings: int = 2
    fire_repeat_seconds: int = 60
    offline_seconds: int = 120         # 0 disables the "sensor inactive" alert
    forget_seconds: int = 86400        # a sensor silent for longer than this is considered removed


class Tracker:
    """Life cycle of ONE alert condition of ONE sensor (e.g. esp32-01 / temperature / above_max)."""

    __slots__ = ("firing", "bad", "good", "last_sent")

    def __init__(self):
        self.firing = False
        self.bad = 0          # consecutive bad readings
        self.good = 0         # consecutive good readings while firing
        self.last_sent = 0.0

    def reset(self):
        """Forget the alert (it was not announced): it can start again from zero."""
        self.firing = False
        self.bad = self.good = 0

    def update(self, is_bad, now, confirm, resolve, repeat):
        """Feed one reading. Returns "firing", "repeat", "resolved" or None (nothing to send)."""
        if is_bad:
            self.good = 0
            self.bad += 1
            if not self.firing:
                if self.bad >= confirm:
                    self.firing = True
                    self.last_sent = now
                    return "firing"
            elif repeat > 0 and now - self.last_sent >= repeat:
                self.last_sent = now
                return "repeat"
        else:
            self.bad = 0
            if self.firing:
                self.good += 1
                if self.good >= resolve:
                    self.firing = False
                    self.good = 0
                    return "resolved"
        return None


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch_of(stamp):
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def parse_timestamp(text, fallback_epoch):
    """The sensor timestamp when it is valid, otherwise the time the message was received."""
    if isinstance(text, str):
        try:
            datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
            return text
        except ValueError:
            pass
    return iso(fallback_epoch)


def parse_reading(reading, now):
    """Check one decoded JSON message. Returns (sensor_id, values, timestamp). Raises ValueError."""
    if not isinstance(reading, dict):
        raise ValueError("the message is not a JSON object")
    sensor_id = reading.get("sensor_id")
    if not isinstance(sensor_id, str) or not sensor_id.strip():
        raise ValueError("missing sensor_id")
    values = {}
    for metric in METRICS:
        raw = reading.get(metric)
        try:
            number = None if raw is None or isinstance(raw, bool) else float(raw)
        except (TypeError, ValueError):
            number = None
        # nan / inf can never be a real measurement: ignore them.
        values[metric] = number if number is not None and math.isfinite(number) else None
    if all(v is None for v in values.values()):
        raise ValueError("no usable measurement in the message")
    return sensor_id.strip(), values, parse_timestamp(reading.get("timestamp"), now)


class AlertEngine:
    def __init__(self, settings, clock):
        self.settings = settings
        self.clock = clock                # function returning the current time in seconds
        self.trackers = {}                # (sensor_id, ...) -> Tracker
        self.last_seen = {}               # sensor_id -> time of its last reading
        self.offline = set()              # sensors currently reported as inactive

    # ------------------------------------------------------------------ readings
    def process(self, reading, thresholds, now=None):
        """Handle one reading. Returns the list of alert events to publish (often empty)."""
        now = self.clock() if now is None else now
        s = self.settings
        sensor_id, values, stamp = parse_reading(reading, now)
        events = []

        # A sensor that talks again is no longer inactive (a reading that is already old,
        # for example a backlog stored late, does not count as "talking again").
        seen = epoch_of(stamp)
        self.last_seen[sensor_id] = max(self.last_seen.get(sensor_id, 0.0), seen)
        if sensor_id in self.offline and now - seen <= s.offline_seconds:
            self.offline.discard(sensor_id)
            events.append(self._event(
                "resolved", "offline", "warning", sensor_id, "connectivity", "no_data",
                0, s.offline_seconds, stamp, now, values=values))

        temperature, humidity = values["temperature"], values["humidity"]

        # 1) Fire. Checked first: it is the most important alert.
        fire_active = False
        if temperature is not None:
            # Safety first: a missing humidity (the ingestion service leaves out a value its AI
            # judged anomalous, and a fast drop of humidity IS judged anomalous) never blocks the
            # fire alarm. Only a humidity that is present and above the limit does.
            dry_air = humidity is None or humidity <= s.fire_humidity_pct
            fire_now = temperature >= s.fire_temperature_c and (dry_air or not s.fire_require_low_humidity)
            tracker = self._tracker(sensor_id, "fire")
            verdict = tracker.update(
                fire_now, now, s.fire_confirm_readings, s.resolve_readings, s.fire_repeat_seconds)
            fire_active = tracker.firing
            if verdict:
                events.append(self._event(
                    "resolved" if verdict == "resolved" else "firing", "fire", "critical",
                    sensor_id, "fire", "fire", temperature, s.fire_temperature_c, stamp, now,
                    values=values, reminder=(verdict == "repeat"),
                    details={
                        "fire_temperature_c": s.fire_temperature_c,
                        "fire_humidity_pct": s.fire_humidity_pct if s.fire_require_low_humidity else None,
                    }))

        # 2) Thresholds of the crop (from the REST API).
        for metric in METRICS:
            value, limits = values[metric], thresholds.get(metric)
            if value is None or not limits:
                continue
            for type_, is_bad, limit in (
                ("above_max", value > limits["max"], limits["max"]),
                ("below_min", value < limits["min"], limits["min"]),
            ):
                tracker = self._tracker(sensor_id, metric, type_)
                verdict = tracker.update(
                    is_bad, now, s.confirm_readings, s.resolve_readings, s.repeat_seconds)
                if not verdict:
                    continue
                # During a fire the heat / dry air alerts say nothing new: not announced, and
                # forgotten, so that if the problem is still there after the fire it is
                # announced normally (and no "back to normal" is sent for an alert nobody saw).
                if fire_active and metric in ("temperature", "humidity"):
                    tracker.reset()
                    continue
                events.append(self._event(
                    "resolved" if verdict == "resolved" else "firing", "threshold", "warning",
                    sensor_id, metric, type_, value, limit, stamp, now,
                    values=values, reminder=(verdict == "repeat")))
        return events

    # ------------------------------------------------------------- inactive sensors
    def note_sensor(self, sensor_id, last_seen_epoch):
        """Tell the engine that a sensor exists and when it was last seen (no alert is created).
        Used at start-up, so a sensor that was already silent before the start is detected too."""
        self.last_seen[sensor_id] = max(self.last_seen.get(sensor_id, 0.0), last_seen_epoch)

    def check_offline(self, now=None):
        """Called regularly. Returns "sensor inactive" alerts. `last_seen` is the time of the
        last measurement stored in InfluxDB, not the time this service received something."""
        now = self.clock() if now is None else now
        limit = self.settings.offline_seconds
        s_forget = self.settings.forget_seconds
        events = []
        if limit <= 0:
            return events
        for sensor_id, seen in self.last_seen.items():
            silent = now - seen
            if silent > s_forget:
                continue   # removed sensor: nobody wants an alert for it
            if silent > limit and sensor_id not in self.offline:
                self.offline.add(sensor_id)
                events.append(self._event(
                    "firing", "offline", "warning", sensor_id, "connectivity", "no_data",
                    round(silent), limit, iso(now), now))
        return events

    # ------------------------------------------------------------------- helpers
    def _tracker(self, *key):
        tracker = self.trackers.get(key)
        if tracker is None:
            tracker = self.trackers[key] = Tracker()
        return tracker

    @staticmethod
    def _event(status, kind, severity, sensor_id, metric, type_, value, threshold, stamp, now,
               values=None, reminder=False, details=None):
        return {
            "alert_id": uuid.uuid4().hex,
            "status": status,            # "firing" or "resolved"
            "kind": kind,                # "fire", "threshold" or "offline"
            "severity": severity,        # "critical" or "warning"
            "sensor_id": sensor_id,
            "metric": metric,            # temperature, humidity, soil_humidity, fire, connectivity
            "type": type_,               # above_max, below_min, fire, no_data
            "value": value,
            "threshold": threshold,
            "values": values or {},      # the whole reading (3 measurements)
            "details": details or {},
            "reminder": reminder,        # True: the alert is still active, this is a reminder
            "timestamp": stamp,          # when the sensor measured it
            "detected_at": iso(now),     # when the alert service decided
        }
