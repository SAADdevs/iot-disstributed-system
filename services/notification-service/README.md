# Notification service

Sends the alerts to **Telegram**.

```
RabbitMQ queue "notifications" ──▶ NOTIFICATION SERVICE ──▶ Telegram Bot API ──▶ your phone
```

## Messages

Each alert becomes a short message, in English (`NOTIFY_LANGUAGE=en`) or French (`fr`), with advice for tomatoes:

```
🔥🔥 FIRE ALERT 🔥🔥
Sensor: esp32-01
Temperature: 91 °C (fire limit: 50 °C)
Air humidity: 4 % (dry air limit: 25 %)
Soil humidity: 43.7 %
Time: 2026-12-06 09:23:40 UTC
🚨 Possible fire! Go and check the field immediately. If it is confirmed, call the emergency services.
```
```
⚠️ Soil too DRY
Sensor: esp32-02
Soil humidity: 31.5 % (minimum allowed: 40 %)
Time: 2026-12-06 09:30:02 UTC
👉 The plants need water: irrigate now.
```
Also: "back to normal", "SENSOR INACTIVE", "Sensor back online", "Fire alert closed", reminders.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | empty | token from @BotFather. **Empty = dry-run**: the messages are written in the log only |
| `TELEGRAM_CHAT_ID` | empty | one chat id, or several separated by commas |
| `NOTIFY_LANGUAGE` | `en` | `en` or `fr` |
| `NOTIFY_STARTUP_MESSAGE` | `true` | sends "service started" at start-up (shows at once that the bot works) |
| `NOTIFY_MAX_BACKOFF_SECONDS` | 30 | longest pause between two retries |
| `TELEGRAM_API_URL`, `TELEGRAM_TIMEOUT_SECONDS` | official URL, 10 | (tests use a fake server) |
| `RABBITMQ_HOST/PORT/USERNAME/PASSWORD/VHOST` | | RabbitMQ |

**Never commit the token.** It lives in `.env`, which is ignored by Git.

## Reliability

* An alert is removed from the queue **only after Telegram accepted it**.
* Telegram down, network problem, HTTP 429/5xx: the alert stays in the queue, retry after 1, 2, 4 … 30 s (Telegram's `retry_after` is respected).
* A wrong chat id or an unreadable alert can never succeed: it goes to the dead-letter queue `notifications.dead` (visible in the RabbitMQ interface) and does not block the next alerts.
* With several chats, a chat that already got the alert is not messaged again when another chat has a problem.
* If this service is stopped, the alerts wait in the queue (created by the alert service) and arrive when it restarts.
* A wrong bot token stops the service at start-up with a clear message (instead of silently losing alerts).

## Tests

`cd services/notification-service && PYTHONPATH=src python -m unittest discover -s tests`
