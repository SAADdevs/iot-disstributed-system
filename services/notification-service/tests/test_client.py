import io
import json
import unittest
import urllib.error

from telegram.client import TelegramClient, TelegramError

TOKEN = "123456:SECRET-TOKEN"


class FakeResponse:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def http_error(code, body):
    return urllib.error.HTTPError("https://x/bot/y", code, "err", {}, io.BytesIO(json.dumps(body).encode()))


def client(behaviour):
    sent = []

    def fake_urlopen(request, timeout):
        sent.append(request)
        if isinstance(behaviour, Exception):
            raise behaviour
        return FakeResponse(behaviour)

    return TelegramClient(TOKEN, "https://api.telegram.org", 5, urlopen=fake_urlopen), sent


class TelegramClientTest(unittest.TestCase):
    def test_send_builds_the_right_request(self):
        c, sent = client({"ok": True, "result": {}})
        c.send("42", "hello 🔥")
        req = sent[0]
        self.assertEqual(req.full_url, f"https://api.telegram.org/bot{TOKEN}/sendMessage")
        self.assertEqual(json.loads(req.data)["chat_id"], "42")
        self.assertEqual(json.loads(req.data)["text"], "hello 🔥")

    def test_get_me(self):
        c, _ = client({"ok": True, "result": {"username": "farm_bot"}})
        self.assertEqual(c.get_me()["username"], "farm_bot")

    def test_wrong_token_or_chat_is_permanent(self):
        for code in (400, 401, 403, 404):
            c, _ = client(http_error(code, {"ok": False, "description": "Unauthorized"}))
            with self.assertRaises(TelegramError) as ctx:
                c.send("1", "x")
            self.assertTrue(ctx.exception.permanent, code)

    def test_rate_limit_and_server_errors_are_transient(self):
        c, _ = client(http_error(429, {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 7}}))
        with self.assertRaises(TelegramError) as ctx:
            c.send("1", "x")
        self.assertFalse(ctx.exception.permanent)
        self.assertEqual(ctx.exception.retry_after, 7)
        c, _ = client(http_error(502, {}))
        with self.assertRaises(TelegramError) as ctx:
            c.send("1", "x")
        self.assertFalse(ctx.exception.permanent)

    def test_network_problems_are_transient_and_never_show_the_token(self):
        for exc in (urllib.error.URLError("Name or service not known"), TimeoutError("timed out"), ConnectionResetError("reset")):
            c, _ = client(exc)
            with self.assertRaises(TelegramError) as ctx:
                c.send("1", "x")
            self.assertFalse(ctx.exception.permanent)
            self.assertNotIn("SECRET", str(ctx.exception))

    def test_ok_false_is_permanent(self):
        c, _ = client({"ok": False, "description": "chat not found"})
        with self.assertRaises(TelegramError) as ctx:
            c.send("1", "x")
        self.assertTrue(ctx.exception.permanent)


if __name__ == "__main__":
    unittest.main()
