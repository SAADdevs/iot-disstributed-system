# Alert service

Watches the measurements stored in **InfluxDB** and publishes an alert to **RabbitMQ** when something
is wrong with the **tomato** crop.

```
InfluxDB ──(measurements, every 5 s)──▶ ALERT SERVICE ──(alerts)──▶ RabbitMQ exchange "alerts" ──▶ notification-service
REST API ──(GET /api/thresholds)───────▶
```

## What it detects

| Alert | Rule | Severity |
|---|---|---|
| **Fire** | temperature ≥ `FIRE_TEMPERATURE_C` (50) **and** air humidity ≤ `FIRE_HUMIDITY_PCT` (25). A missing humidity does not block it. | critical |
| **Value not suited to tomatoes** | temperature, air humidity or soil humidity outside the `min`/`max` of `GET /api/thresholds` | warning |
| **Inactive sensor** | no measurement in InfluxDB for `SENSOR_OFFLINE_SECONDS` (120) | warning |

Tomato thresholds (set with `python scripts/set_tomato_thresholds.py`; also the built-in default when the REST API is down):

| Metric | min | max | Why |
|---|---|---|---|
| temperature | 12 °C | 32 °C | below: growth stops; above: flowers drop, fruits do not set |
| air humidity | 40 % | 90 % | below: plants dry out; above: mildew, late blight |
| soil humidity | 40 % | 90 % | below: irrigate; above: root rot |

Thresholds are **not** stored here: change them with `PUT /api/thresholds` and the service uses the new
values within 30 s (`THRESHOLDS_REFRESH_SECONDS`), no restart.

## Life of an alert (no spam, no false alarm)

* One bad reading is ignored (a sensor can send one wrong value). An alert starts after
  `ALERT_CONFIRM_READINGS` (2) bad readings **in a row**.
* While it lasts, a reminder is sent every `ALERT_REPEAT_SECONDS` (600 s), every `FIRE_REPEAT_SECONDS` (60 s) for a fire.
* It ends after `ALERT_RESOLVE_READINGS` (3) good readings in a row: a "back to normal" alert is sent.
* During a fire, the "temperature too high" and "air too dry" alerts of that sensor are not sent (the fire says it all).
* Every sensor is followed separately, new sensors are found automatically.

## Important: what the service can see

The ingestion service does **not** store a value that its AI model judges anomalous. So the alert service only
sees what is in InfluxDB:

* an isolated wrong value (the simulator produces some on purpose) never reaches InfluxDB: no false alarm;
* a **sudden** fire (24 °C → 90 °C) is stored from the 3rd reading on (the model learns "it stays at 90");
* a fast **drop of humidity** is also filtered, so the fire rule works with a missing humidity;
* if the ingestion service or InfluxDB stops, sensors look silent: the "inactive sensor" alert appears
  (InfluxDB itself unreachable: checks are paused, nothing is reported as inactive).

## Alert message (RabbitMQ, exchange `alerts`, routing key `alert.<kind>`, persistent JSON)

```json
{
  "alert_id": "f3b1…", "status": "firing", "kind": "fire", "severity": "critical",
  "sensor_id": "esp32-01", "metric": "fire", "type": "fire", "value": 91.0, "threshold": 50.0,
  "values": {"temperature": 91.0, "humidity": 4.0, "soil_humidity": 43.7},
  "details": {"fire_temperature_c": 50.0, "fire_humidity_pct": 25.0},
  "reminder": false, "timestamp": "2026-12-06T09:23:40Z", "detected_at": "2026-12-06T09:23:46Z"
}
```
`status`: `firing` | `resolved`. `kind`: `fire` | `threshold` | `offline`. `type`: `above_max`, `below_min`, `fire`, `no_data`.

## Settings (environment variables, see `.env.example`)

| Variable | Default | Meaning |
|---|---|---|
| `INFLUXDB_URL`, `INFLUXDB_TOKEN`, `INFLUXDB_ORG`, `INFLUXDB_BUCKET`, `INFLUXDB_MEASUREMENT` | – | where the measurements are |
| `REST_API_URL` | `http://rest-api:3000` | where the thresholds are |
| `RABBITMQ_HOST/PORT/USERNAME/PASSWORD/VHOST` | | RabbitMQ |
| `POLL_INTERVAL_SECONDS` | 5 | how often InfluxDB is read |
| `ALERT_CONFIRM_READINGS` / `ALERT_RESOLVE_READINGS` / `ALERT_REPEAT_SECONDS` | 2 / 3 / 600 | life of an alert |
| `FIRE_TEMPERATURE_C` / `FIRE_HUMIDITY_PCT` / `FIRE_REQUIRE_LOW_HUMIDITY` | 50 / 25 / true | fire rule (`false` = temperature alone) |
| `FIRE_CONFIRM_READINGS` / `FIRE_REPEAT_SECONDS` | 2 / 60 | fire confirmation and reminder |
| `SENSOR_OFFLINE_SECONDS` | 120 | 0 = no inactive-sensor alert |
| `SENSOR_FORGET_SECONDS` | 86400 | a sensor silent for longer is considered removed |

## Failures

| What fails | What happens |
|---|---|
| InfluxDB | one warning in the log, checks paused, resumes by itself |
| REST API | last known thresholds (or the tomato defaults) are used |
| RabbitMQ | alerts wait in memory (max 1000) and are sent after the reconnection |

## Files and tests

```
src/main.py                      wiring and start
src/monitor.py                   the loop: read InfluxDB → rules → publish
src/sources/influxdb_source.py   the two Flux queries (same style as the REST API)
src/rules/engine.py              the rules (pure logic)       src/rules/thresholds.py   thresholds from the REST API
src/producers/alert_publisher.py publication to RabbitMQ      src/config/settings.py    settings
tests/                           unit tests
```
`cd services/alert-service && pip install -r requirements.txt && PYTHONPATH=src python -m unittest discover -s tests`
