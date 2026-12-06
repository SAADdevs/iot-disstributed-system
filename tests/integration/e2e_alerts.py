#!/usr/bin/env python3
"""End-to-end test of the alert service + the notification service, with a REAL RabbitMQ.

The three other systems are replaced by small fake servers started by this script:

    fake InfluxDB   gives measurements that the script invents (like the ingestion service would store)
    fake REST API   gives the thresholds (GET /api/thresholds)
    fake Telegram   records every message that the notification service sends

Then the two real services are started as sub-processes and the script checks, step by step,
that the right Telegram messages arrive: dry soil, fire, thresholds changed live, inactive sensor,
notification service stopped (alerts must wait in RabbitMQ), Telegram failing (retry), and a
refused message (dead-letter queue).

Run (RabbitMQ must be reachable; stop the alert/notification containers first, they use the
same queues):

    pip install pika influxdb-client
    python tests/integration/e2e_alerts.py            # env: RABBITMQ_HOST, RABBITMQ_PORT, RABBITMQ_USERNAME,
                                                      #      RABBITMQ_PASSWORD, RABBITMQ_VHOST (default "/")

The script deletes the queues "notifications" and "notifications.dead" at the start and the end.
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pika

ROOT = Path(__file__).resolve().parents[2]
RABBIT = {
    "RABBITMQ_HOST": os.getenv("RABBITMQ_HOST", "localhost"),
    "RABBITMQ_PORT": os.getenv("RABBITMQ_PORT", "5672"),
    "RABBITMQ_USERNAME": os.getenv("RABBITMQ_USERNAME", "guest"),
    "RABBITMQ_PASSWORD": os.getenv("RABBITMQ_PASSWORD", "guest"),
    "RABBITMQ_VHOST": os.getenv("RABBITMQ_VHOST", "/"),
}
TOKEN = "111:E2E-TEST-TOKEN"
CHAT = "4242"

# --------------------------------------------------------------------------- fake systems
STATE = {
    "thresholds": {"temperature": {"min": 12, "max": 32}, "humidity": {"min": 40, "max": 90},
                   "soil_humidity": {"min": 40, "max": 90}},
    "points": [],            # (epoch, sensor, temperature, humidity, soil)
    "sensors": {},           # sensor -> {"temperature","humidity","soil"} while it is alive
    "telegram": [],          # (chat_id, text)
    "telegram_fail": [],     # next answers to give instead of success: HTTP codes
    "lock": threading.Lock(),
}


def csv_time(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


class Quiet(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class FakeInflux(Quiet):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        flux = json.loads(body)["query"] if body.startswith("{") else body
        seconds = int(re.search(r"range\(start: -(\d+)s\)", flux).group(1))
        now = time.time()
        with STATE["lock"]:
            points = [p for p in STATE["points"] if p[0] >= now - seconds]
        if "last()" in flux:     # one row per sensor: its newest point
            newest = {}
            for p in points:
                newest[p[1]] = max(newest.get(p[1], 0), p[0])
            lines = ["#datatype,string,long,dateTime:RFC3339,dateTime:RFC3339,dateTime:RFC3339,double,string,string,string,string",
                     "#group,false,false,true,true,false,false,true,true,true,false",
                     "#default,_result,,,,,,,,,",
                     ",result,table,_start,_stop,_time,_value,_field,_measurement,sensor_id,"]
            for i, (sid, epoch) in enumerate(sorted(newest.items())):
                lines.append(f",,{i},{csv_time(now - seconds)},{csv_time(now)},{csv_time(epoch)},1,temperature,sensors,{sid},")
        else:                    # pivoted readings, one table
            lines = ["#datatype,string,long,dateTime:RFC3339,dateTime:RFC3339,dateTime:RFC3339,string,string,double,double,double",
                     "#group,false,false,true,true,false,true,true,false,false,false",
                     "#default,_result,,,,,,,,,",
                     ",result,table,_start,_stop,_time,_measurement,sensor_id,temperature,humidity,soil_humidity"]
            for epoch, sid, t, h, s in sorted(points):
                cells = ["" if v is None else str(v) for v in (t, h, s)]
                lines.append(f",,0,{csv_time(now - seconds)},{csv_time(now)},{csv_time(epoch)},sensors,{sid},{','.join(cells)}")
        self.reply(200, "\r\n".join(lines) + "\r\n\r\n", "text/csv; charset=utf-8")


class FakeRestApi(Quiet):
    def do_GET(self):
        self.reply(200, STATE["thresholds"] if self.path == "/api/thresholds" else {"error": "Not Found"})


class FakeTelegram(Quiet):
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path != f"/bot{TOKEN}/sendMessage":
            return self.reply(404, {"ok": False, "error_code": 404, "description": "Not Found"})
        with STATE["lock"]:
            fail = STATE["telegram_fail"].pop(0) if STATE["telegram_fail"] else None
            if fail is None:
                STATE["telegram"].append((payload["chat_id"], payload["text"]))
        if fail:
            return self.reply(fail, {"ok": False, "error_code": fail, "description": "simulated failure"})
        self.reply(200, {"ok": True, "result": {}})

    def do_GET(self):
        ok = self.path == f"/bot{TOKEN}/getMe"
        self.reply(200 if ok else 404, {"ok": True, "result": {"username": "e2e_bot"}} if ok else {"ok": False})


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def feeder(stop):
    """Every second every living sensor stores one measurement (None = left out, like the AI filter does)."""
    while not stop.is_set():
        now = int(time.time())
        with STATE["lock"]:
            for sid, v in STATE["sensors"].items():
                STATE["points"].append((now, sid, v["temperature"], v["humidity"], v["soil"]))
            STATE["points"] = [p for p in STATE["points"] if p[0] > now - 600]
        stop.wait(1)


def set_sensor(sid, temperature=24.0, humidity=60.0, soil=60.0):
    with STATE["lock"]:
        STATE["sensors"][sid] = {"temperature": temperature, "humidity": humidity, "soil": soil}


# ------------------------------------------------------------------------------- helpers
def messages():
    with STATE["lock"]:
        return [text for _, text in STATE["telegram"]]


def wait_for(description, predicate, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            print(f"   ok  {description}")
            return
        time.sleep(0.3)
    print(f"   FAIL  {description}\n   messages so far:\n   " + "\n   ".join(m.replace("\n", " | ") for m in messages()))
    raise SystemExit(1)


def has(*words, sensor=None):
    return lambda: any(all(w in m for w in words) and (sensor is None or sensor in m) for m in messages())


def count(*words, sensor=None):
    return sum(1 for m in messages() if all(w in m for w in words) and (sensor is None or sensor in m))


def queue_size(name):
    conn = connect()
    try:
        return conn.channel().queue_declare(queue=name, passive=True).method.message_count
    finally:
        conn.close()


def connect():
    return pika.BlockingConnection(pika.ConnectionParameters(
        host=RABBIT["RABBITMQ_HOST"], port=int(RABBIT["RABBITMQ_PORT"]), virtual_host=RABBIT["RABBITMQ_VHOST"],
        credentials=pika.PlainCredentials(RABBIT["RABBITMQ_USERNAME"], RABBIT["RABBITMQ_PASSWORD"])))


def reset_queues():
    conn = connect()
    ch = conn.channel()
    for q in ("notifications", "notifications.dead"):
        ch.queue_delete(queue=q)
    conn.close()


def start(service, extra_env):
    env = {**os.environ, **RABBIT, **extra_env, "PYTHONUNBUFFERED": "1"}
    log = open(f"/tmp/e2e_{service}.log", "a")
    return subprocess.Popen([sys.executable, "-u", str(ROOT / "services" / service / "src" / "main.py")],
                            env=env, stdout=log, stderr=subprocess.STDOUT)


def main():
    stop = threading.Event()
    influx, influx_url = serve(FakeInflux)
    rest, rest_url = serve(FakeRestApi)
    telegram, telegram_url = serve(FakeTelegram)
    threading.Thread(target=feeder, args=(stop,), daemon=True).start()
    for name in ("alert-service", "notification-service"):
        open(f"/tmp/e2e_{name}.log", "w").close()
    reset_queues()

    alert_env = {
        "INFLUXDB_URL": influx_url, "INFLUXDB_TOKEN": "t", "INFLUXDB_ORG": "o", "INFLUXDB_BUCKET": "b",
        "REST_API_URL": rest_url, "THRESHOLDS_REFRESH_SECONDS": "2", "POLL_INTERVAL_SECONDS": "1",
        "SENSOR_OFFLINE_SECONDS": "6", "ALERT_REPEAT_SECONDS": "600",
    }
    notif_env = {"TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": CHAT, "TELEGRAM_API_URL": telegram_url,
                 "NOTIFY_MAX_BACKOFF_SECONDS": "2"}
    for sid in ("esp32-01", "esp32-02", "esp32-03", "esp32-04"):
        set_sensor(sid)
    time.sleep(2)

    notif = start("notification-service", notif_env)
    alert = start("alert-service", alert_env)
    try:
        print("1. start-up")
        wait_for("the bot says it started", has("Notification service started"))

        print("2. normal values for 8 s: no alert")
        time.sleep(8)
        wait_for("only the start-up message was sent", lambda: len(messages()) == 1)

        print("3. dry soil on esp32-01 (tomato needs >= 40 %)")
        set_sensor("esp32-01", soil=20.0)
        wait_for("Soil too DRY alert", has("Soil too DRY", "esp32-01", "20"))
        time.sleep(6)
        wait_for("sent only once (no spam)", lambda: count("Soil too DRY", sensor="esp32-01") == 1)

        print("4. soil watered again")
        set_sensor("esp32-01", soil=60.0)
        wait_for("back to normal message", has("Back to normal: Soil humidity", "esp32-01"))

        print("5. FIRE on esp32-02 (90 C, 5 % air humidity)")
        set_sensor("esp32-02", temperature=90.0, humidity=5.0)
        wait_for("FIRE ALERT", has("FIRE ALERT", "esp32-02", "90"))
        time.sleep(3)
        wait_for("no separate 'too HIGH' / 'too DRY' alert for the same fire",
                 lambda: count("Temperature too HIGH", sensor="esp32-02") + count("Air too DRY", sensor="esp32-02") == 0)
        set_sensor("esp32-02")
        wait_for("fire closed message", has("Fire alert closed", "esp32-02"))

        print("5b. FIRE on esp32-02 while the humidity is missing from InfluxDB (AI filter): still detected")
        set_sensor("esp32-02", temperature=62.0, humidity=None)
        wait_for("FIRE ALERT with temperature only", has("FIRE ALERT", "esp32-02", "62"))
        set_sensor("esp32-02")
        wait_for("fire closed again", lambda: count("Fire alert closed", sensor="esp32-02") == 2)

        print("6. thresholds changed in the REST API (max temperature 25) while running")
        STATE["thresholds"]["temperature"]["max"] = 25
        set_sensor("esp32-03", temperature=28.0)
        wait_for("Temperature too HIGH with the new limit (25)", has("Temperature too HIGH", "esp32-03", "28", "25"))
        STATE["thresholds"]["temperature"]["max"] = 32
        set_sensor("esp32-03")

        print("7. sensor esp32-04 stops sending")
        with STATE["lock"]:
            STATE["sensors"].pop("esp32-04")
        wait_for("SENSOR INACTIVE", has("SENSOR INACTIVE", "esp32-04"), timeout=30)
        time.sleep(4)
        wait_for("reported only once", lambda: count("SENSOR INACTIVE", sensor="esp32-04") == 1)
        set_sensor("esp32-04")
        wait_for("Sensor back online", has("Sensor back online", "esp32-04"))

        print("8. notification service stopped: the alert must wait in RabbitMQ")
        notif.terminate()
        notif.wait(10)
        set_sensor("esp32-01", soil=15.0)
        wait_for("the alert is waiting in queue 'notifications'", lambda: queue_size("notifications") == 1)
        notif = start("notification-service", {**notif_env, "NOTIFY_STARTUP_MESSAGE": "false"})
        wait_for("delivered after the restart", lambda: count("Soil too DRY", sensor="esp32-01") == 2)
        wait_for("queue empty again", lambda: queue_size("notifications") == 0)
        set_sensor("esp32-01")

        print("9. Telegram fails twice (HTTP 500), then works: the alert is retried, sent once")
        before = count("Air too DRY", sensor="esp32-03")
        STATE["telegram_fail"] = [500, 500]
        set_sensor("esp32-03", humidity=20.0)
        wait_for("alert finally delivered", lambda: count("Air too DRY", sensor="esp32-03") == before + 1, timeout=40)
        time.sleep(3)
        wait_for("not duplicated", lambda: count("Air too DRY", sensor="esp32-03") == before + 1)
        set_sensor("esp32-03")

        print("10. Telegram refuses a message (HTTP 400): it goes to the dead-letter queue, the next one still works")
        time.sleep(5)
        STATE["telegram_fail"] = [400]
        set_sensor("esp32-02", soil=10.0)
        wait_for("message in 'notifications.dead'", lambda: queue_size("notifications.dead") == 1)
        set_sensor("esp32-02", soil=60.0)
        set_sensor("esp32-04", temperature=2.0)
        wait_for("next alert delivered (queue not blocked)", has("Temperature too LOW", "esp32-04"))

        print("\nALL CHECKS PASSED")
    finally:
        for proc in (alert, notif):
            proc.terminate()
        stop.set()
        reset_queues()


if __name__ == "__main__":
    main()
