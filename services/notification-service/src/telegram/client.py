"""Sends messages with the Telegram Bot API (HTTPS, no extra library).

Errors are sorted in two classes, because the service reacts differently:

    transient   network problem, timeout, HTTP 429 (too many messages) or 5xx
                -> the alert stays in the queue and is sent again later
    permanent   HTTP 4xx (wrong token, wrong chat id, bot blocked by the user...)
                -> sending again would never work: the alert goes to the dead-letter queue

The bot token is part of the URL, so it is never written in the logs.
"""

import json
import logging
import urllib.error
import urllib.request

log = logging.getLogger("notification.telegram")


class TelegramError(Exception):
    def __init__(self, message, permanent, retry_after=None):
        super().__init__(message)
        self.permanent = permanent
        self.retry_after = retry_after   # seconds asked by Telegram (HTTP 429), or None


class TelegramClient:
    def __init__(self, token, api_url="https://api.telegram.org", timeout=10.0, urlopen=urllib.request.urlopen):
        self._token = token
        self.api_url = api_url
        self.timeout = timeout
        self.urlopen = urlopen

    def _call(self, method, payload=None):
        url = f"{self.api_url}/bot{self._token}/{method}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"},
            method="POST" if data is not None else "GET")
        try:
            with self.urlopen(request, timeout=self.timeout) as response:
                answer = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            description, retry_after = f"HTTP {exc.code}", None
            try:
                body = json.loads(exc.read().decode("utf-8"))
                description = f"HTTP {exc.code}: {body.get('description', '')}".strip()
                retry_after = (body.get("parameters") or {}).get("retry_after")
            except (ValueError, OSError):
                pass
            transient = exc.code == 429 or exc.code >= 500
            raise TelegramError(description, permanent=not transient, retry_after=retry_after)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            # URLError / timeout / connection refused / unreadable answer. exc.reason never holds the URL.
            reason = getattr(exc, "reason", None) or exc
            raise TelegramError(f"{type(exc).__name__}: {reason}", permanent=False)
        if not answer.get("ok"):
            raise TelegramError(f"Telegram refused: {answer.get('description', 'unknown error')}", permanent=True)
        return answer.get("result")

    def get_me(self):
        """The bot itself. Used at start-up to check that the token works."""
        return self._call("getMe")

    def send(self, chat_id, text):
        self._call("sendMessage", {"chat_id": chat_id, "text": text, "disable_web_page_preview": True})


class DryRunSender:
    """Used when TELEGRAM_BOT_TOKEN is empty: shows in the log what would be sent."""

    def get_me(self):
        return {"username": "dry-run"}

    def send(self, chat_id, text):
        log.warning("DRY-RUN (no TELEGRAM_BOT_TOKEN), message for chat %s:\n%s", chat_id, text)
