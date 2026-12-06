"""Publishes alert events to RabbitMQ (exchange "alerts").

Alerts are first put in an in-memory outbox and then sent. If RabbitMQ is not reachable at
that moment, they stay in the outbox and are sent as soon as the connection is back.
The messages are persistent and RabbitMQ confirms each one (publisher confirms).
"""

import json
import logging
from collections import deque

import pika

from config import settings as names

log = logging.getLogger("alert.publisher")

OUTBOX_MAX = 1000   # oldest alerts are dropped beyond this (only possible after a very long outage)


def declare_alert_topology(channel):
    """Create what the notification service reads from. Declared here AND in the notification
    service with the same arguments, so the alerts are kept in the "notifications" queue even
    if the notification service is not started yet (or is stopped)."""
    channel.exchange_declare(exchange=names.ALERTS_EXCHANGE, exchange_type="topic", durable=True)
    channel.exchange_declare(exchange=names.DEAD_EXCHANGE, exchange_type="fanout", durable=True)
    channel.queue_declare(queue=names.DEAD_QUEUE, durable=True)
    channel.queue_bind(queue=names.DEAD_QUEUE, exchange=names.DEAD_EXCHANGE)
    channel.queue_declare(
        queue=names.NOTIFICATIONS_QUEUE, durable=True,
        arguments={"x-dead-letter-exchange": names.DEAD_EXCHANGE},
    )
    channel.queue_bind(queue=names.NOTIFICATIONS_QUEUE, exchange=names.ALERTS_EXCHANGE,
                       routing_key="alert.#")


def summary(event):
    what = event["metric"] if event["kind"] != "fire" else "FIRE"
    return (f"{event['status'].upper()} {event['kind']}/{what}/{event['type']} "
            f"sensor={event['sensor_id']} value={event['value']} threshold={event['threshold']}"
            f"{' (reminder)' if event.get('reminder') else ''}")


class AlertPublisher:
    def __init__(self):
        self.outbox = deque(maxlen=OUTBOX_MAX)
        self.channel = None

    def attach(self, channel):
        """Use a new RabbitMQ channel (called after every (re)connection)."""
        declare_alert_topology(channel)
        channel.confirm_delivery()
        self.channel = channel

    def add(self, events):
        self.outbox.extend(events)

    def flush(self):
        """Send every waiting alert. Network errors are not caught here: the caller reconnects,
        and what is still in the outbox is sent after the reconnection."""
        while self.outbox:
            event = self.outbox[0]
            try:
                self.channel.basic_publish(
                    exchange=names.ALERTS_EXCHANGE,
                    routing_key=f"alert.{event['kind']}",
                    body=json.dumps(event),
                    properties=pika.BasicProperties(content_type="application/json", delivery_mode=2),
                    mandatory=True,
                )
            except pika.exceptions.UnroutableError:
                # No queue is bound: it cannot happen once the topology is declared. Do not
                # block the other alerts because of it.
                log.error("Alert not routable, dropped: %s", summary(event))
            else:
                log.warning("ALERT SENT  %s", summary(event))
            self.outbox.popleft()
