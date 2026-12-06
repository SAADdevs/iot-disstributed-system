# Alerts and notifications: design, test and demo

## Where this part fits

```
sensors / simulator ──▶ RabbitMQ "sensors" ──▶ ingestion (AI filter) ──▶ InfluxDB ──▶ REST API ──▶ clients
                                                                           │              │ thresholds
                                                                           ▼              ▼
                                                                      ALERT SERVICE ◀────┘
                                                                           │  (exchange "alerts")
                                                                           ▼
                                                              queue "notifications" ──▶ NOTIFICATION SERVICE ──▶ Telegram
                                                                           └─ on failure ─▶ queue "notifications.dead"
```

* **Synchronous** communication: alert service → REST API (HTTP, thresholds) and → InfluxDB (queries).
* **Asynchronous** communication: alert service → RabbitMQ → notification service.
* The alert service and the notification service do not know each other: they only share the message format.

## RabbitMQ contract (to agree with the team, Rule 6 of the project guide)

| Item | Name | Type / settings |
|---|---|---|
| Exchange | `alerts` | topic, durable. Routing keys: `alert.fire`, `alert.threshold`, `alert.offline` |
| Queue | `notifications` | durable, bound to `alerts` with `alert.#`, dead-letter exchange `alerts.dead` |
| Dead-letter exchange | `alerts.dead` | fanout, durable |
| Dead-letter queue | `notifications.dead` | durable |
| Messages | JSON, `delivery_mode=2` (persistent), publisher confirms | format: services/alert-service/README.md |

The queue `notifications` is declared by **both** services with identical arguments, so no alert is lost if the
notification service starts late. The existing names (`sensors`, `influx_ingest`) are not touched.

## Set up

1. `.env`: add the lines of `.env.example` (section "Alert service" and "Notification service").
2. Telegram bot: in Telegram talk to **@BotFather** → `/newbot` → copy the token into `TELEGRAM_BOT_TOKEN`.
   Open your bot and press **Start**. Talk to **@userinfobot** to get your id → `TELEGRAM_CHAT_ID`.
   (For a group: add the bot to the group; the group id is negative, e.g. `-1001234567890`.)
3. `docker compose up -d --build`
4. `python scripts/set_tomato_thresholds.py` (once; stored in the REST API volume).

## Demo (everything visible in Telegram)

```
python scripts/demo_alerts.py dry-soil     # "Soil too DRY"      after ~10 s   (2 readings + poll)
python scripts/demo_alerts.py normal       # "Back to normal"    after 3 good readings
python scripts/demo_alerts.py fire         # "FIRE ALERT"
python scripts/demo_alerts.py inactive     # "SENSOR INACTIVE"   after 2 minutes of silence
python scripts/demo_alerts.py --cleanup    # remove the fake sensor
```
Logs: `docker compose logs -f alert-service notification-service`.
RabbitMQ interface: http://localhost:15672 → Queues → `notifications`, `notifications.dead`.

## Failure demonstrations (for the professor)

| Scenario | Command | Expected |
|---|---|---|
| Notification service down | `docker compose stop notification-service`, trigger an alert, look at queue `notifications` (1 message), `docker compose start notification-service` | the alert is delivered after the restart |
| InfluxDB down | `docker compose stop influxdb` | alert service logs one warning, no false "inactive"; resumes after `start` |
| REST API down | `docker compose stop rest-api` | alerts keep working with the last thresholds |
| RabbitMQ down | `docker compose stop rabbitmq` then `start` | alert service reconnects, waiting alerts are sent |
| Telegram unreachable | disconnect the network / wrong `TELEGRAM_API_URL` | retries with growing pause, nothing lost |
| Wrong chat id | set a wrong `TELEGRAM_CHAT_ID` | message goes to `notifications.dead` |

## Tests

| Level | What | Command |
|---|---|---|
| Unit | rules, thresholds client, InfluxDB reading, Telegram client, messages, retry logic | `PYTHONPATH=src python -m unittest discover -s tests` in each service folder |
| Integration | both services with a real RabbitMQ, fake InfluxDB / REST API / Telegram: dry soil, fire, thresholds changed live, inactive sensor, notification service stopped, Telegram failing, refused message | `python tests/integration/e2e_alerts.py` (stop the alert and notification containers first) |

## Limits

* Alerts are computed from InfluxDB, so they see what the ingestion AI filter lets through (see the service README).
* The state of the alerts (what is "firing") is kept in memory: after a restart of the alert service an alert that
  is still true is announced again once.
* Fire detection is based on temperature and air humidity only (no smoke/flame sensor). Thresholds are meant for tomato plants; change them for another crop.
* The fire limit of 50 °C is the top of the DHT11 range: for a real device, lower it if needed (`FIRE_TEMPERATURE_C`).
