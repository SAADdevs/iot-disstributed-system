import json
import unittest

from consumers.alert_consumer import AlertConsumer
from telegram.client import TelegramError

ALERT = {"alert_id": "a1", "status": "firing", "kind": "threshold", "severity": "warning", "sensor_id": "esp32-01",
         "metric": "temperature", "type": "above_max", "value": 36.0, "threshold": 32, "timestamp": "2026-12-06T09:00:00Z"}


class Method:
    delivery_tag = 7


class Channel:
    def __init__(self):
        self.calls = []

    def basic_ack(self, tag):
        self.calls.append("ack")

    def basic_nack(self, tag, requeue):
        self.calls.append(f"nack requeue={requeue}")


class Sender:
    def __init__(self, script):
        self.script, self.sent = list(script), []

    def send(self, chat, text):
        step = self.script.pop(0) if self.script else None
        if step:
            raise step
        self.sent.append(chat)


def run(sender, chats=("1",), body=None, consumer=None):
    consumer = consumer or AlertConsumer(sender, chats, "en", 30, sleep=lambda s: consumer.slept.append(s))
    consumer.slept = getattr(consumer, "slept", [])
    ch = Channel()
    consumer.on_message(ch, Method(), None, json.dumps(ALERT) if body is None else body)
    return consumer, ch


class ConsumerTest(unittest.TestCase):
    def test_success_acks_after_sending(self):
        sender = Sender([])
        _, ch = run(sender)
        self.assertEqual((sender.sent, ch.calls), (["1"], ["ack"]))

    def test_transient_error_requeues_with_growing_pause_then_succeeds(self):
        sender = Sender([TelegramError("down", False), TelegramError("down", False), None])
        consumer = AlertConsumer(sender, ("1",), "en", 30, sleep=lambda s: slept.append(s))
        slept = []
        calls = []
        for _ in range(3):
            ch = Channel()
            consumer.on_message(ch, Method(), None, json.dumps(ALERT))
            calls.append(ch.calls)
        self.assertEqual(calls, [["nack requeue=True"], ["nack requeue=True"], ["ack"]])
        self.assertEqual(slept, [1.0, 2.0])

    def test_retry_after_of_telegram_is_respected_but_capped(self):
        slept = []
        consumer = AlertConsumer(Sender([TelegramError("429", False, retry_after=500)]), ("1",), "en", 30,
                                 sleep=slept.append)
        consumer.on_message(Channel(), Method(), None, json.dumps(ALERT))
        self.assertEqual(slept, [30.0])

    def test_permanent_error_goes_to_dead_letter(self):
        sender = Sender([TelegramError("chat not found", True)])
        _, ch = run(sender)
        self.assertEqual(ch.calls, ["nack requeue=False"])

    def test_unreadable_alert_goes_to_dead_letter(self):
        for body in ("not json", "[1,2]"):
            _, ch = run(Sender([]), body=body)
            self.assertEqual(ch.calls, ["nack requeue=False"])

    def test_two_chats_no_duplicate_when_the_second_fails_once(self):
        sender = Sender([None, TelegramError("down", False), None])   # chat A ok, chat B fails, retry: only B
        consumer = AlertConsumer(sender, ("A", "B"), "en", 30, sleep=lambda s: None)
        ch1, ch2 = Channel(), Channel()
        consumer.on_message(ch1, Method(), None, json.dumps(ALERT))
        consumer.on_message(ch2, Method(), None, json.dumps(ALERT))
        self.assertEqual(sender.sent, ["A", "B"])
        self.assertEqual((ch1.calls, ch2.calls), (["nack requeue=True"], ["ack"]))

    def test_one_chat_refused_but_another_received_is_acked(self):
        sender = Sender([TelegramError("blocked", True), None])
        _, ch = run(sender, chats=("A", "B"))
        self.assertEqual((sender.sent, ch.calls), (["B"], ["ack"]))


if __name__ == "__main__":
    unittest.main()
