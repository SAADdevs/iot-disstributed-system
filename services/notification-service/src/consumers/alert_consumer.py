"""Reads the alerts from RabbitMQ (queue "notifications") and sends them to Telegram.

Guarantees:
  * the alert is acknowledged ONLY after Telegram accepted the message (no alert lost if the
    service crashes or Telegram is down: it stays in the queue);
  * Telegram down / too many requests  -> the alert is put back in the queue, retry with a
    growing pause (1, 2, 4 ... NOTIFY_MAX_BACKOFF_SECONDS s);
  * a message that can never succeed (unreadable alert, wrong chat id) -> dead-letter queue
    "notifications.dead", so it cannot block the next alerts and can still be inspected;
  * with several chats, a chat that already received the alert is not messaged twice when
    another chat fails and the alert is retried.
"""

import json
import logging
import time
from collections import OrderedDict

import pika

from config import settings as names
from telegram.client import TelegramError
from telegram.formatter import format_alert

log = logging.getLogger("notification.consumer")

NETWORK_ERRORS = (pika.exceptions.AMQPError, OSError)
PROGRESS_MAX = 500   # how many alerts are remembered while they are being retried


def describe(exc):
    text = str(exc).strip()
    text = text.splitlines()[0][:200] if text else ""
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def declare_topology(channel):
    """Same declarations as the alert service (declaring twice is harmless if identical)."""
    channel.exchange_declare(exchange=names.ALERTS_EXCHANGE, exchange_type="topic", durable=True)
    channel.exchange_declare(exchange=names.DEAD_EXCHANGE, exchange_type="fanout", durable=True)
    channel.queue_declare(queue=names.DEAD_QUEUE, durable=True)
    channel.queue_bind(queue=names.DEAD_QUEUE, exchange=names.DEAD_EXCHANGE)
    channel.queue_declare(
        queue=names.NOTIFICATIONS_QUEUE, durable=True,
        arguments={"x-dead-letter-exchange": names.DEAD_EXCHANGE},
    )
    channel.queue_bind(queue=names.NOTIFICATIONS_QUEUE, exchange=names.ALERTS_EXCHANGE, routing_key="alert.#")


class AlertConsumer:
    def __init__(self, sender, chat_ids, language, max_backoff, sleep=time.sleep):
        self.sender = sender
        self.chat_ids = chat_ids
        self.language = language
        self.max_backoff = max_backoff
        self.sleep = sleep
        self.backoff = 1.0
        self.progress = OrderedDict()   # alert_id -> {"sent": set, "refused": set}

    def on_message(self, ch, method, properties, body):
        # 1) Understand the alert. An unreadable one can never succeed: dead-letter it.
        try:
            alert = json.loads(body)
            if not isinstance(alert, dict):
                raise ValueError("the alert is not a JSON object")
            text = format_alert(alert, self.language)
        except Exception as exc:  # noqa: BLE001 - whatever is wrong, retrying cannot fix it
            log.error("Unreadable alert %r (%s): sent to the dead-letter queue", body[:200], describe(exc))
            ch.basic_nack(method.delivery_tag, requeue=False)
            return

        # 2) Send it to every chat that does not have it yet.
        alert_id = str(alert.get("alert_id") or f"tag-{method.delivery_tag}")
        state = self.progress.setdefault(alert_id, {"sent": set(), "refused": set()})
        while len(self.progress) > PROGRESS_MAX:
            self.progress.popitem(last=False)
        for chat in self.chat_ids:
            if chat in state["sent"] or chat in state["refused"]:
                continue
            try:
                self.sender.send(chat, text)
            except TelegramError as exc:
                if exc.permanent:
                    state["refused"].add(chat)
                    log.error("Telegram refused the alert for chat %s: %s", chat, exc)
                    continue
                wait = min(float(exc.retry_after or self.backoff), self.max_backoff)
                log.warning("Telegram problem (%s). Alert kept in the queue, retrying in %.0fs", exc, wait)
                self.sleep(wait)
                self.backoff = min(self.backoff * 2, self.max_backoff)
                ch.basic_nack(method.delivery_tag, requeue=True)
                return
            state["sent"].add(chat)
            log.info("Alert sent to chat %s: %s %s %s", chat, alert.get("status"), alert.get("kind"), alert.get("sensor_id"))

        # 3) Done: acknowledge, or dead-letter if nobody could receive it.
        self.backoff = 1.0
        self.progress.pop(alert_id, None)
        if state["sent"]:
            ch.basic_ack(method.delivery_tag)
        else:
            log.error("Alert %s could not be delivered to any chat: dead-letter queue", alert_id)
            ch.basic_nack(method.delivery_tag, requeue=False)

    def run_forever(self, params):
        reported = False
        while True:
            connection = None
            try:
                connection = pika.BlockingConnection(params)
                channel = connection.channel()
                declare_topology(channel)
                channel.basic_qos(prefetch_count=1)   # one alert at a time, in order
                channel.basic_consume(queue=names.NOTIFICATIONS_QUEUE, on_message_callback=self.on_message, auto_ack=False)
                log.info("Connected to RabbitMQ, waiting for alerts on queue %r", names.NOTIFICATIONS_QUEUE)
                reported = False
                channel.start_consuming()
            except KeyboardInterrupt:
                log.info("Stopping (unacknowledged alerts stay in the queue)")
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
                except Exception:  # noqa: BLE001
                    pass
