# Alert Service and Notification Service

Technical documentation of the **alerting part** of the IoT distributed monitoring platform.

| | |
|---|---|
| **Services** | `alert-service` (Python) and `notification-service` (Python) |
| **Purpose** | Detect problems in the tomato greenhouse and warn the farmer on Telegram |
| **Reads from** | InfluxDB (measurements) and the REST API (thresholds) |
| **Talks through** | RabbitMQ (alerts) and the Telegram Bot API (messages) |

---

## Table of contents

1. [Overview](#1-overview)
2. [Where this part fits in the system](#2-where-this-part-fits-in-the-system)
3. [How an alert travels, step by step](#3-how-an-alert-travels-step-by-step)
4. [Alert Service](#4-alert-service)
5. [Notification Service](#5-notification-service)
6. [RabbitMQ contract](#6-rabbitmq-contract)
7. [Fault tolerance](#7-fault-tolerance)
8. [Project structure](#8-project-structure)
9. [Installation and configuration](#9-installation-and-configuration)
10. [Demonstration](#10-demonstration)
11. [Tests](#11-tests)
12. [Design decisions](#12-design-decisions)
13. [Limitations and possible improvements](#13-limitations-and-possible-improvements)
14. [Glossary](#14-glossary)

---

## 1. Overview

### The problem

The platform collects temperature, air humidity and soil humidity from many sensors in a tomato
greenhouse. Storing and displaying these values is not enough: nobody watches a dashboard all day.
The system must **notice by itself** when something is wrong and **tell the farmer immediately**.

### The solution

Two small independent services, each with one responsibility:

| Service | Responsibility | One-line description |
|---|---|---|
| **Alert Service** | *Decide* | Reads the measurements, applies the rules, and publishes an alert when a rule is broken |
| **Notification Service** | *Tell* | Receives the alerts and sends them to the farmer on Telegram |

### What is detected

| Situation | Alert | Severity |
|---|---|---|
| Possible **fire** (very hot **and** very dry air) | 🔥 `FIRE ALERT` | critical |
| A value that is **not suited to tomato plants** (too hot, too cold, air too dry or too humid, soil too dry or too wet) | ⚠️ `Temperature too HIGH`, `Soil too DRY`, ... | warning |
| A sensor that **stopped sending data** | 📡 `SENSOR INACTIVE` | warning |

Every alert also has a "problem solved" message (✅ *Back to normal*, ✅ *Sensor back online*, ✅ *Fire alert closed*).

---

## 2. Where this part fits in the system

```
 ESP32 / Simulator
        │ publish
        ▼
 RabbitMQ  exchange "sensors"
        │
        ▼
 Ingestion Service ──(AI filter, validation)──▶ InfluxDB ──▶ REST API ──▶ users / Grafana
                                                   │            │
                                  reads measurements│            │ GET /api/thresholds
                                                   ▼            ▼
                                              ┌────────────────────┐
                                              │    ALERT SERVICE   │
                                              └─────────┬──────────┘
                                                        │ publish alert
                                                        ▼
                                        RabbitMQ  exchange "alerts"
                                                        │
                                                        ▼
                                          queue "notifications"
                                                        │ consume
                                                        ▼
                                          ┌──────────────────────────┐        ┌──────────┐
                                          │   NOTIFICATION SERVICE   │ ─────▶ │ Telegram │
                                          └──────────────────────────┘        └──────────┘
                                                        │ if a message can never be delivered
                                                        ▼
                                          queue "notifications.dead"
```

### Two kinds of communication

| Kind | Where | Why |
|---|---|---|
| **Synchronous** (request → wait for the answer) | Alert Service → InfluxDB (queries), Alert Service → REST API (`GET /api/thresholds`) | The service needs the answer to continue |
| **Asynchronous** (send and forget) | Alert Service → RabbitMQ → Notification Service | The alert service must not wait for Telegram; if Telegram is slow or down, the alert simply waits in the queue |

### Why two services instead of one?

* **Independence**: if Telegram is down, detection keeps working; if the alert service restarts, the pending notifications are still delivered.
* **Replaceability**: to send e-mails or SMS instead of Telegram, only the notification service changes.
* **Scaling**: each service can be restarted, updated or scaled alone (this is the point of the microservices architecture).

The two services **do not know each other**. They only share the format of the alert message and the names of the RabbitMQ objects ([section 6](#6-rabbitmq-contract)).

---

## 3. How an alert travels, step by step

Example: a fire starts near sensor `esp32-01`.

| # | What happens | Who |
|---|---|---|
| 1 | The sensor measures 91 °C and 4 % humidity and sends it to RabbitMQ | sensor / simulator |
| 2 | The ingestion service validates it and stores it in InfluxDB | ingestion service |
| 3 | Within 5 seconds, the alert service reads the new measurement from InfluxDB | alert service |
| 4 | The first bad reading is **not** an alert yet (it could be a wrong value) | alert service |
| 5 | The second bad reading in a row **confirms** the fire: an alert message is created | alert service |
| 6 | The alert is published to the RabbitMQ exchange `alerts` (persistent message, confirmed by the broker) | alert service |
| 7 | RabbitMQ routes it to the queue `notifications` | RabbitMQ |
| 8 | The notification service takes it, builds the text and calls the Telegram Bot API | notification service |
| 9 | Telegram answers "OK": **only now** the alert is removed from the queue | notification service |
| 10 | The farmer's phone shows the 🔥 message | Telegram |

Typical delay between the measurement and the phone notification: **5 to 10 seconds** (two readings to confirm
plus the polling interval).

What the farmer receives:

```
🔥🔥 FIRE ALERT 🔥🔥
Sensor: esp32-01
Temperature: 91 °C (fire limit: 50 °C)
Air humidity: 4 % (dry air limit: 25 %)
Soil humidity: 43.7 %
Time: 2026-12-06 09:23:40 UTC
🚨 Possible fire! Go and check the field immediately. If it is confirmed, call the emergency services.
```

---

## 4. Alert Service

### 4.1 Responsibilities

1. Read the new measurements of **all sensors** from InfluxDB (every 5 seconds).
2. Read the current thresholds from the REST API.
3. Apply the rules (fire, thresholds, inactive sensors).
4. Publish an alert event to RabbitMQ when a rule starts or stops being broken.

It never talks to Telegram, and it never writes to InfluxDB.

### 4.2 Where the data comes from

| Data | Source | How | Why this source |
|---|---|---|---|
| Measurements (`temperature`, `humidity`, `soil_humidity`) | **InfluxDB** | Flux queries every `POLL_INTERVAL_SECONDS` (5 s) | InfluxDB is the single place where validated measurements are stored; it also keeps the history, so inactive sensors can be detected |
| Thresholds (`min` / `max` of each metric) | **REST API** `GET /api/thresholds` | refreshed every 30 s | The REST API is the only place where thresholds are stored and changed (`PUT /api/thresholds`). The alert service never has its own copy, so the dashboard, the REST API alerts and Telegram always use the same numbers |

Changing a threshold with `PUT /api/thresholds` is taken into account **within 30 seconds, without restarting anything**.

### 4.3 Detection rules

#### Rule 1: fire (critical)

```
temperature >= FIRE_TEMPERATURE_C (50 °C)   AND   air humidity <= FIRE_HUMIDITY_PCT (25 %)
```

* A fire means *very hot* **and** *very dry* air. High temperature alone can be a hot summer day.
* If the humidity value is **missing** for that reading, the alarm is **not blocked** (safety first, see [section 12](#12-design-decisions)).
* If the humidity is present and above the limit, there is no fire alert (but the normal temperature alert still applies).
* It can be switched to "temperature only" with `FIRE_REQUIRE_LOW_HUMIDITY=false`.
* During a fire, the "temperature too high" and "air too dry" alerts of the same sensor are **not sent**: the fire alert already says everything.

#### Rule 2: values not suited to tomato plants (warning)

Every measurement is compared with the thresholds of the REST API. The tomato profile
(`python scripts/set_tomato_thresholds.py`) is:

| Metric | Minimum | Maximum | Why |
|---|---|---|---|
| Temperature | 12 °C | 32 °C | Below 12 °C growth stops and the plants suffer from the cold. Above 32 °C the flowers drop and the fruits do not set |
| Air humidity | 40 % | 90 % | Below 40 % the plants dry out. Above 90 % fungal diseases (mildew, late blight) spread |
| Soil humidity | 40 % | 90 % | Below 40 % the plants need water. Above 90 % the roots rot |

The same defaults are used by the alert service if the REST API has never been reachable. Each alert contains
the direction (`above_max` or `below_min`), and the Telegram message includes **advice for tomatoes**, for example:

* temperature too high → *"Heat stress: tomato flowers drop and fruits do not set. Ventilate, shade and irrigate."*
* soil too dry → *"The plants need water: irrigate now."*

#### Rule 3: inactive sensor (warning)

```
now - (time of the last measurement of the sensor in InfluxDB)  >  SENSOR_OFFLINE_SECONDS (120 s)
```

* The time comes from **InfluxDB**, not from the moment the service received something. So a sensor that was
  already silent *before* the alert service started is detected too, and the information survives a restart.
* The alert is sent **once**. When the sensor sends data again, a "Sensor back online" message is sent.
* A sensor silent for more than `SENSOR_FORGET_SECONDS` (24 h) is considered removed and is ignored.
* If **InfluxDB itself** is unreachable, the checks are paused: sensors are *not* reported as inactive because of a
  database problem.

### 4.4 Life of an alert: no false alarm, no spam

A naive system would send a message at every bad reading. With one reading every 2 seconds, that is 30 messages
per minute. The alert service uses a small state machine **per sensor and per condition**:

```
            N bad readings in a row                 M good readings in a row
   OK ───────────────────────────────▶ FIRING ───────────────────────────────▶ OK
        (alert sent)                    │   ▲          (✅ "back to normal" sent)
                                        │   │
                                        └───┘  reminder every R seconds while still bad
```

| Parameter | Default | Role |
|---|---|---|
| `ALERT_CONFIRM_READINGS` | 2 | Bad readings **in a row** needed before an alert. One isolated wrong value is ignored |
| `ALERT_RESOLVE_READINGS` | 3 | Good readings in a row needed before "back to normal" (avoids flip-flopping around a limit) |
| `ALERT_REPEAT_SECONDS` | 600 | A problem that lasts gets a **reminder** every 10 minutes, never more often |
| `FIRE_CONFIRM_READINGS` | 2 | Same as above, for a fire |
| `FIRE_REPEAT_SECONDS` | 60 | A fire is reminded every minute |

Example (soil humidity, limit 40 %, one reading every 2 s):

| Time | Reading | State | Message sent |
|---|---|---|---|
| 0 s | 55 | OK | – |
| 2 s | **30** | OK (1 bad) | – |
| 4 s | **28** | **FIRING** | ⚠️ *Soil too DRY* |
| 6 s … 600 s | 28, 29, 27 ... | FIRING | – (no spam) |
| 604 s | 27 | FIRING | 🔁 reminder |
| 610 s | 55 | FIRING (1 good) | – |
| 612 s | 56 | FIRING (2 good) | – |
| 614 s | 57 | **OK** | ✅ *Back to normal: Soil humidity* |

Every sensor is followed **separately**, and new sensors are discovered automatically.

### 4.5 Alert message (published to RabbitMQ)

JSON, persistent. The same format is used for the three kinds of alert.

```json
{
  "alert_id": "f3b1c0d4e5a64f2b8c1d9a7e6b5c4d3e",
  "status": "firing",
  "kind": "fire",
  "severity": "critical",
  "sensor_id": "esp32-01",
  "metric": "fire",
  "type": "fire",
  "value": 91.0,
  "threshold": 50.0,
  "values": { "temperature": 91.0, "humidity": 4.0, "soil_humidity": 43.7 },
  "details": { "fire_temperature_c": 50.0, "fire_humidity_pct": 25.0 },
  "reminder": false,
  "timestamp": "2026-12-06T09:23:40Z",
  "detected_at": "2026-12-06T09:23:46Z"
}
```

| Field | Values | Meaning |
|---|---|---|
| `alert_id` | unique id | identifies the alert (used to avoid sending duplicates) |
| `status` | `firing` / `resolved` | the problem starts / is over |
| `kind` | `fire` / `threshold` / `offline` | which rule |
| `severity` | `critical` / `warning` | importance |
| `metric` | `temperature`, `humidity`, `soil_humidity`, `fire`, `connectivity` | what is concerned |
| `type` | `above_max`, `below_min`, `fire`, `no_data` | direction of the problem |
| `value` / `threshold` | numbers | the measured value / the limit that was crossed (for `offline`: seconds of silence / limit) |
| `values` | object | the three measurements of the reading |
| `reminder` | boolean | `true` if the problem is still active (reminder) |
| `timestamp` | ISO 8601 UTC | when the sensor measured it |
| `detected_at` | ISO 8601 UTC | when the alert service decided |

The fields `sensor_id`, `metric`, `type`, `value`, `threshold`, `timestamp` are the same as in the REST API
`/api/alerts` responses.

### 4.6 Configuration

All settings are environment variables (see `.env.example`).

| Variable | Default | Meaning |
|---|---|---|
| `INFLUXDB_URL`, `INFLUXDB_TOKEN`, `INFLUXDB_ORG`, `INFLUXDB_BUCKET`, `INFLUXDB_MEASUREMENT` | – | where the measurements are (set by `docker-compose.yml`) |
| `REST_API_URL` | `http://rest-api:3000` | where the thresholds are |
| `RABBITMQ_HOST`, `RABBITMQ_PORT`, `RABBITMQ_USERNAME`, `RABBITMQ_PASSWORD`, `RABBITMQ_VHOST` | – | RabbitMQ connection |
| `POLL_INTERVAL_SECONDS` (`ALERT_POLL_INTERVAL_SECONDS` in `.env`) | 5 | how often InfluxDB is read |
| `THRESHOLDS_REFRESH_SECONDS` | 30 | how often the thresholds are read again |
| `ALERT_CONFIRM_READINGS`, `ALERT_RESOLVE_READINGS`, `ALERT_REPEAT_SECONDS` | 2, 3, 600 | life of an alert |
| `FIRE_TEMPERATURE_C`, `FIRE_HUMIDITY_PCT`, `FIRE_REQUIRE_LOW_HUMIDITY` | 50, 25, true | fire rule |
| `FIRE_CONFIRM_READINGS`, `FIRE_REPEAT_SECONDS` | 2, 60 | fire confirmation and reminder |
| `SENSOR_OFFLINE_SECONDS` | 120 | silence before "inactive" (0 disables the rule) |
| `SENSOR_FORGET_SECONDS` | 86400 | silence after which a sensor is considered removed |

Invalid values stop the service at start-up with a clear message (for example `ALERT_CONFIRM_READINGS must be at least 1`).

---

## 5. Notification Service

### 5.1 Responsibilities

1. Read the alerts from the RabbitMQ queue `notifications`.
2. Turn each alert into a clear message (English or French, with advice for tomato plants).
3. Send it to Telegram and **make sure it was really delivered**.

### 5.2 The messages

Language: `NOTIFY_LANGUAGE=en` or `fr`.

| Alert | Message (English) |
|---|---|
| Fire | 🔥🔥 FIRE ALERT 🔥🔥 + sensor, temperature, humidity, soil, time, action to take |
| Threshold | ⚠️ *Soil too DRY* / *Temperature too HIGH* / *Air too HUMID* ... + value, limit, advice |
| Back to normal | ✅ *Back to normal: Soil humidity* + current value |
| Sensor inactive | 📡 *SENSOR INACTIVE* + "No data for 2 min 10 s (limit: 2 min 0 s)" + advice |
| Sensor back | ✅ *Sensor back online* |
| Fire over | ✅ *Fire alert closed* + "check the field to be sure the fire is out" |
| Reminder | same message + 🔁 *Reminder: this problem is still active.* |

Example in French (`NOTIFY_LANGUAGE=fr`):

```
⚠️ Sol trop SEC
Capteur: esp32-02
Humidité du sol : 31.5 % (minimum autorisé : 40 %)
Heure: 2026-12-06 09:30:02 UTC
👉 Les plants ont besoin d'eau : irriguez maintenant.
```

### 5.3 Reliability: an alert must never be lost

| Situation | What the service does |
|---|---|
| Normal case | Sends the message, and **only after Telegram answered "OK"** acknowledges the alert (removes it from the queue) |
| Telegram is down, network problem, timeout, HTTP 5xx | The alert **stays in the queue** and is retried with a growing pause: 1 s, 2 s, 4 s ... up to 30 s |
| Telegram says "too many messages" (HTTP 429) | Waits the time Telegram asks for (maximum 30 s), then retries |
| The alert can **never** succeed (wrong chat id, bot blocked by the user, unreadable alert) | Sent to the **dead-letter queue** `notifications.dead`: it does not block the next alerts, and it stays visible for inspection |
| Several chats configured, one of them fails | Only the failing chat is retried: the others do **not** receive the message twice |
| The notification service is stopped | Alerts wait in the queue and are delivered when it restarts |
| Wrong bot token | The service stops at start-up with a clear message, instead of silently losing alerts |
| No bot token configured | **Dry-run** mode: messages are only printed in the log (useful to test before creating a bot) |

The bot token is part of the Telegram URL, so it is **never written in the logs**.

### 5.4 Configuration

| Variable | Default | Meaning |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | empty | token given by @BotFather. **Empty = dry-run** |
| `TELEGRAM_CHAT_ID` | empty | chat id(s), separated by commas for several recipients |
| `NOTIFY_LANGUAGE` | `en` | `en` or `fr` |
| `NOTIFY_STARTUP_MESSAGE` | `true` | sends "Notification service started" at start-up (shows at once that the bot works) |
| `NOTIFY_MAX_BACKOFF_SECONDS` | 30 | longest pause between two retries |
| `TELEGRAM_API_URL`, `TELEGRAM_TIMEOUT_SECONDS` | official URL, 10 | (the tests use a fake Telegram server) |
| `RABBITMQ_*` | – | RabbitMQ connection |

**Never commit the token.** It lives in `.env`, which is excluded from Git (project Rule 5).

---

## 6. RabbitMQ contract

These names must be the same in both services (project Rule 6: *document communication interfaces*).
The existing objects of the project (`sensors`, `influx_ingest`) are **not modified**.

| Object | Name | Settings |
|---|---|---|
| Exchange | `alerts` | type `topic`, durable. Routing keys: `alert.fire`, `alert.threshold`, `alert.offline` |
| Queue | `notifications` | durable, bound to `alerts` with the pattern `alert.#`, dead-letter exchange `alerts.dead` |
| Dead-letter exchange | `alerts.dead` | type `fanout`, durable |
| Dead-letter queue | `notifications.dead` | durable |
| Messages | JSON | persistent (`delivery_mode=2`), publisher confirms, `mandatory` |

Details:

* **Durable + persistent**: alerts survive a RabbitMQ restart.
* **Publisher confirms**: the alert service knows that RabbitMQ really stored the alert.
* **Manual acknowledgement** (notification service): the alert is removed only after Telegram accepted it.
* The queue `notifications` is declared by **both** services with identical arguments. Thanks to this, alerts are kept in the queue even if the notification service starts late or is stopped.

---

## 7. Fault tolerance

What happens when a component fails (these scenarios are also used for the demonstration in [section 10](#10-demonstration)):

| What fails | Alert Service | Notification Service | Result |
|---|---|---|---|
| **InfluxDB** | One warning in the log, checks paused, nothing reported as "inactive", resumes by itself | – | No false alarm; detection resumes automatically |
| **REST API** | Uses the last known thresholds (or the tomato defaults), retries every 10 s | – | Alerts keep working |
| **RabbitMQ** | Alerts wait in memory (up to 1000) and are sent after the automatic reconnection | Reconnects automatically | No alert lost |
| **Notification Service** | Keeps publishing | – | Alerts wait in the queue and are delivered after restart |
| **Telegram** | – | Retries with growing pause, alert stays in the queue | Delivered when Telegram is back |
| **Wrong chat id** | – | Message goes to `notifications.dead` | Next alerts are not blocked |
| **Alert Service restarts** | State is rebuilt from InfluxDB (known sensors, last seen times) | – | A problem that is still true is announced once again |

Both services are started with `restart: unless-stopped`, wait for RabbitMQ (and InfluxDB) to be healthy,
run as a non-root user, and stop cleanly on `docker stop` (SIGTERM).

---

## 8. Project structure

```
services/
├── alert-service/
│   ├── Dockerfile  requirements.txt  .dockerignore  README.md
│   ├── src/
│   │   ├── main.py                       start-up and wiring
│   │   ├── monitor.py                    main loop: read InfluxDB → apply rules → publish
│   │   ├── config/settings.py            environment variables, validation
│   │   ├── sources/influxdb_source.py    the two Flux queries (last seen, new readings)
│   │   ├── rules/engine.py               the rules and the life of an alert (pure logic)
│   │   ├── rules/thresholds.py           thresholds read from the REST API, with fallback
│   │   └── producers/alert_publisher.py  publishes alerts to RabbitMQ (outbox, confirms)
│   └── tests/                            unit tests
└── notification-service/
    ├── Dockerfile  requirements.txt  .dockerignore  README.md
    ├── src/
    │   ├── main.py                       start-up, token check, dry-run mode
    │   ├── config/settings.py            environment variables, validation
    │   ├── consumers/alert_consumer.py   reads the queue, retry, dead-letter logic
    │   └── telegram/
    │       ├── client.py                 Telegram Bot API (transient / permanent errors)
    │       └── formatter.py              alert → message text (en / fr)
    └── tests/                            unit tests
scripts/
├── set_tomato_thresholds.py              sets the tomato thresholds in the REST API
└── demo_alerts.py                        writes fake measurements to InfluxDB to trigger alerts
tests/integration/e2e_alerts.py           end-to-end test with a real RabbitMQ
docs/alerts-and-notifications.md          this document
```

The engine (`rules/engine.py`) contains **only logic**: no network, no RabbitMQ, no database. That is why it can be
tested completely with simple unit tests.

---

## 9. Installation and configuration

### Prerequisites

Docker Desktop (running), Git, Python 3 (only for the helper scripts and the tests).

### Steps

1. **Environment file**: copy the sections "Alert service" and "Notification service" of `.env.example` into `.env`.
2. **Telegram bot** (optional at first, without it the messages only appear in the log):
   1. In Telegram, talk to **@BotFather**, send `/newbot`, choose a name and a username ending with `bot`, and copy the **token**.
   2. Open your new bot and press **Start** (without it the bot cannot write to you).
   3. Talk to **@userinfobot** to get your **chat id**.
   4. Put them in `.env`:
      ```env
      TELEGRAM_BOT_TOKEN=123456789:ABC...
      TELEGRAM_CHAT_ID=987654321
      NOTIFY_LANGUAGE=en
      ```
      For a group: add the bot to the group; the group id is negative (for example `-1001234567890`).
3. **Start everything**:
   ```bash
   docker compose up -d --build
   docker compose ps
   ```
   Expected containers: `iot-influxdb`, `iot-rabbitmq`, `iot-ingestion`, `iot-simulator`, `iot-rest-api`, `iot-alert`, `iot-notification`.
4. **Tomato thresholds** (once; stored in the REST API volume):
   ```bash
   python scripts/set_tomato_thresholds.py
   ```
5. **Check the logs**:
   ```bash
   docker compose logs alert-service --tail 20
   docker compose logs notification-service --tail 20
   ```
   Expected lines: `Watching 3 sensor(s) found in InfluxDB`, `Connected to RabbitMQ`, `Thresholds in use`, and (with a token) `Telegram bot @... is ready`.

---

## 10. Demonstration

### Triggering alerts

`scripts/demo_alerts.py` writes the measurements of a fake sensor (`demo-01`) straight into InfluxDB. The alert
service reads InfluxDB, so it sees exactly what it would see from a real sensor.

```bash
python scripts/demo_alerts.py dry-soil     # ⚠️ Soil too DRY            after about 10 s
python scripts/demo_alerts.py normal       # ✅ Back to normal          after 3 good readings
python scripts/demo_alerts.py fire         # 🔥 FIRE ALERT
python scripts/demo_alerts.py inactive     # 📡 SENSOR INACTIVE         after 2 minutes of silence
python scripts/demo_alerts.py --cleanup    # removes the fake sensor from InfluxDB
```

Other scenarios: `hot`, `cold`, `wet-soil`, `dry-air`, `humid-air`.
For a clean demo, wait for the message of the previous step before starting the next one, and run `--cleanup` at the end.

Where to look:

* Telegram (the messages themselves)
* `docker compose logs -f alert-service notification-service`
* RabbitMQ interface: <http://localhost:15672> → *Queues* → `notifications` and `notifications.dead`

> The simulator also produces real alerts (for example soil humidity drifting below 40 %), because its values are
> close to the tomato limits. This is expected: it shows the system working on live data.

### Failure demonstrations

| Scenario | Command | Expected |
|---|---|---|
| Notification service down | `docker compose stop notification-service`, trigger an alert, look at the queue `notifications` (1 message), then `docker compose start notification-service` | the alert is delivered after the restart |
| InfluxDB down | `docker compose stop influxdb`, then `docker compose start influxdb` | one warning in the alert log, no false "inactive", resumes by itself |
| REST API down | `docker compose stop rest-api` | alerts keep working with the last thresholds |
| RabbitMQ down | `docker compose stop rabbitmq`, then `docker compose start rabbitmq` | the alert service reconnects, waiting alerts are sent |
| Telegram unreachable | disconnect the network | retries with a growing pause, nothing is lost |
| Wrong chat id | set a wrong `TELEGRAM_CHAT_ID` and restart | the message goes to `notifications.dead` |

---

## 11. Tests

### Unit tests (49)

| Service | Tests | What is checked |
|---|---|---|
| alert-service | 30 | rules (normal values, isolated spike ignored, confirmation, reminders, resolution, each metric and direction, independent sensors, missing values, invalid messages); fire (confirmation, critical severity, humidity rule, missing humidity, suppression of redundant alerts, reminders, resolution); inactive sensors (once only, back online, old readings, startup detection, removed sensors); thresholds client (API values, refresh, API down, invalid data); InfluxDB reading (sorting, duplicates, missing fields, queries) |
| notification-service | 19 | message format for each kind of alert in English and French; Telegram client (request, permanent and transient errors, token never exposed); consumer (acknowledgement, retry with growing pause, `retry_after`, dead-letter, several chats without duplicates) |

```bash
cd services/alert-service        # or services/notification-service
pip install -r requirements.txt
PYTHONPATH=src python -m unittest discover -s tests          # Windows PowerShell: $env:PYTHONPATH="src"
```

### Integration test (11 scenarios, real RabbitMQ)

`tests/integration/e2e_alerts.py` starts the **two real services** against a **real RabbitMQ**, and replaces the other systems with small fake servers (InfluxDB, REST API, Telegram). It then checks, step by step:

1. start-up message sent
2. normal values produce **no** alert
3. dry soil produces **one** alert (no spam)
4. soil back to normal produces "back to normal"
5. fire is detected and closed; no redundant "too high / too dry" alert
6. fire is detected even when the humidity is missing from InfluxDB
7. thresholds changed in the REST API are used **while running**
8. an inactive sensor is reported once and "back online" is reported
9. **notification service stopped**: the alert waits in RabbitMQ and is delivered after restart
10. **Telegram failing twice**: retried, delivered once
11. **Telegram refusing a message**: goes to the dead-letter queue, next alerts still delivered

```bash
pip install pika influxdb-client
docker compose stop alert-service notification-service    # they use the same queues
python tests/integration/e2e_alerts.py                    # ends with: ALL CHECKS PASSED
docker compose start alert-service notification-service
```

---

## 12. Design decisions

| Decision | Reason |
|---|---|
| **Read InfluxDB instead of consuming the sensor messages** | InfluxDB holds the validated data and the history. It lets the service detect sensors that were silent before it started, and keeps alerts consistent with what the REST API and Grafana show |
| **Thresholds stay in the REST API** | One source of truth: change them once, everything follows |
| **Confirm an alert after 2 readings** | A sensor can send one wrong value; an isolated spike must not wake the farmer |
| **Resolve after 3 good readings** | Avoids a stream of "alert / back to normal" messages when a value moves around a limit |
| **Reminders instead of repetition** | A long problem is reminded every 10 minutes (every minute for a fire), not at every reading |
| **A missing humidity does not block the fire alarm** | The ingestion service does not store a value its AI model judged anomalous, and a fast drop of humidity (which is what a fire does) is judged anomalous. Missing data must never silence a fire alarm |
| **Fire hides the "hot / dry" alerts of the same sensor** | One clear message instead of three overlapping ones. The hidden alerts are forgotten, so if the problem is still there after the fire, it is announced normally |
| **Alert state kept in memory** | Simple and enough for this project (see limitations) |
| **Acknowledge only after Telegram accepted the message** | "At least once" delivery: a crash or a Telegram outage never loses an alert |
| **Separate permanent and transient Telegram errors** | Retrying a wrong chat id forever would block all following alerts |
| **Dead-letter queue** | Messages that cannot be delivered are kept for inspection instead of being lost or looping forever |
| **Standard library for HTTP** | No extra dependency for Telegram or the REST API; smaller images |
| **Dry-run mode** | The whole system can be tested before a Telegram bot exists |

---

## 13. Limitations and possible improvements

**Limitations**

* **The alert service only sees what the ingestion service stores.** The AI filter of the ingestion service rejects values it judges anomalous. In practice:
  * an isolated wrong value never reaches InfluxDB, so it cannot cause a false alarm;
  * a *sudden* fire (24 °C → 90 °C) is stored from the **third** reading on (checked with the project's models), so the alert comes a few seconds later;
  * a *gradual* fire is stored, but a fast humidity drop is partly filtered (this is why the fire rule works without humidity).
* If the ingestion service stops, sensors look silent and "inactive" alerts appear (correct from a monitoring point of view: no data arrives).
* The state of the alerts (what is "firing") is kept **in memory**: after a restart of the alert service, a problem that is still true is announced once more.
* The sensor time is compared with the clock of the server: sensors and server must have correct clocks (the ESP32 should use NTP).
* Fire detection uses temperature and air humidity only (no smoke or flame sensor). The fire limit of 50 °C is the top of the DHT11 range; lower it with `FIRE_TEMPERATURE_C` for a real device.
* Thresholds are designed for tomato plants; change them for another crop with `PUT /api/thresholds`.

**Possible improvements**

* Store the alert state in a database to survive restarts without repeating.
* Add other channels (e-mail, SMS) as new consumers of the same queue/exchange.
* Different thresholds per sensor or per greenhouse zone.
* Quiet hours and escalation (for example call someone if a fire alert is not acknowledged).
* Send alert counters to Grafana.

---

## 14. Glossary

| Term | Meaning |
|---|---|
| **Alert** | A message saying that something is wrong (or that it is solved) |
| **Threshold** | A limit (minimum or maximum) of a measurement for the crop |
| **Polling** | Asking a source regularly ("anything new?") instead of waiting to be called |
| **Message broker (RabbitMQ)** | A central "mailbox" through which services exchange messages |
| **Exchange / Queue / Routing key** | The exchange receives messages and routes them, by routing key, to queues where they wait for a consumer |
| **Producer / Consumer** | The program that sends messages / the program that receives them |
| **Durable / persistent** | Queues and messages that survive a RabbitMQ restart |
| **Acknowledgement (ack)** | The consumer tells RabbitMQ "I handled it, you can delete it" |
| **Publisher confirm** | RabbitMQ tells the producer "I stored your message" |
| **Dead-letter queue** | A queue that receives the messages that cannot be delivered, so they can be inspected |
| **Backoff** | A pause that grows between retries (1 s, 2 s, 4 s ...) |
| **Dry-run** | A mode where actions are only printed, not performed |
| **Flux** | The query language of InfluxDB |
| **DHT11** | The temperature and air humidity sensor used with the ESP32 |