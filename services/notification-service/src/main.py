"""Notification service: sends the alerts published by the alert service to Telegram.

    RabbitMQ queue "notifications" --> NOTIFICATION SERVICE --> Telegram Bot API --> farmer's phone

Without TELEGRAM_BOT_TOKEN it runs in dry-run mode (messages are only printed in the log),
so the whole system can be tested before a bot exists. See README.md.
"""

import logging
import signal

import pika

from config.settings import load_settings
from consumers.alert_consumer import AlertConsumer
from telegram.client import DryRunSender, TelegramClient, TelegramError
from telegram.formatter import startup_text

log = logging.getLogger("notification")


def stop_on_sigterm(signum, frame):
    raise KeyboardInterrupt   # `docker stop` sends SIGTERM: leave the loop cleanly


def check_telegram(sender, settings):
    """Fail fast on a wrong token; only warn if Telegram cannot be reached right now."""
    try:
        bot = sender.get_me()
        log.info("Telegram bot @%s is ready, chats: %s", bot.get("username"), ", ".join(settings.telegram_chat_ids))
    except TelegramError as exc:
        if exc.permanent:
            raise SystemExit(f"Telegram refused the bot token ({exc}). Check TELEGRAM_BOT_TOKEN.")
        log.warning("Telegram is not reachable now (%s). Alerts will wait in the queue.", exc)
        return
    if settings.startup_message:
        for chat in settings.telegram_chat_ids:
            try:
                sender.send(chat, startup_text(settings.language))
            except TelegramError as exc:
                log.error("Cannot write to chat %s: %s (did you press START in the bot conversation?)", chat, exc)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("pika").setLevel(logging.CRITICAL)
    signal.signal(signal.SIGTERM, stop_on_sigterm)

    settings = load_settings()
    if settings.telegram_token:
        sender = TelegramClient(settings.telegram_token, settings.telegram_api_url, settings.telegram_timeout)
        chats = settings.telegram_chat_ids
        check_telegram(sender, settings)
    else:
        log.warning("TELEGRAM_BOT_TOKEN is empty: DRY-RUN mode, nothing is sent to Telegram")
        sender, chats = DryRunSender(), ("dry-run",)

    consumer = AlertConsumer(sender, chats, settings.language, settings.max_backoff_seconds)
    params = pika.ConnectionParameters(
        host=settings.rabbit_host,
        port=settings.rabbit_port,
        virtual_host=settings.rabbit_vhost,
        credentials=pika.PlainCredentials(settings.rabbit_user, settings.rabbit_password),
        heartbeat=60,
        connection_attempts=1,
        socket_timeout=5,
        blocked_connection_timeout=30,
    )
    consumer.run_forever(params)


if __name__ == "__main__":
    main()
