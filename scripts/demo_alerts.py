#!/usr/bin/env python3
"""Writes measurements of a fake sensor straight into InfluxDB, to SEE the alerts working
(the alert service reads InfluxDB, so this is exactly what it would see from a real sensor).

    python scripts/demo_alerts.py dry-soil            # soil too dry     -> "Soil too DRY" on Telegram
    python scripts/demo_alerts.py fire                # 90 C and 5 %     -> "FIRE ALERT"
    python scripts/demo_alerts.py hot | cold | wet-soil | dry-air | humid-air | normal
    python scripts/demo_alerts.py inactive            # sends 3 readings then nothing -> after
                                                      # SENSOR_OFFLINE_SECONDS: "SENSOR INACTIVE"
    python scripts/demo_alerts.py --cleanup           # removes the fake sensor from InfluxDB

Options: --sensor demo-01  --count 6  --interval 2  --url http://localhost:8086
Reads INFLUX_TOKEN, INFLUX_ORG, INFLUX_BUCKET, INFLUX_MEASUREMENT from the .env file at the root
of the project (or from the environment). Only the standard library is needed.

A reading with a missing field (humidity=None) simulates what the ingestion service does when its
AI filter rejects a value.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SCENARIOS = {   # temperature, humidity, soil_humidity
    "normal": (24.0, 60.0, 60.0),
    "dry-soil": (24.0, 60.0, 15.0),
    "wet-soil": (24.0, 60.0, 97.0),
    "hot": (38.0, 55.0, 60.0),
    "cold": (4.0, 70.0, 60.0),
    "dry-air": (24.0, 20.0, 60.0),
    "humid-air": (22.0, 96.0, 60.0),
    "fire": (90.0, 5.0, 45.0),
    "inactive": (24.0, 60.0, 60.0),
}


def read_env():
    values = dict(os.environ)
    env_file = Path(__file__).resolve().parents[1] / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                values.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    return values


def call(url, token, body, content_type):
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Authorization": f"Token {token}", "Content-Type": content_type})
    try:
        urllib.request.urlopen(request, timeout=10).read()
    except urllib.error.HTTPError as exc:
        sys.exit(f"InfluxDB answered HTTP {exc.code}: {exc.read().decode(errors='replace')[:200]}")
    except OSError as exc:
        sys.exit(f"Cannot reach InfluxDB ({exc}). Is the stack running? (docker compose ps)")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenario", nargs="?", choices=sorted(SCENARIOS))
    parser.add_argument("--sensor", default="demo-01")
    parser.add_argument("--count", type=int, default=6)
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--url", default="http://localhost:8086")
    parser.add_argument("--cleanup", action="store_true")
    args = parser.parse_args()
    if not args.scenario and not args.cleanup:
        parser.error("give a scenario or --cleanup")

    env = read_env()
    try:
        token, org, bucket = env["INFLUX_TOKEN"], env["INFLUX_ORG"], env["INFLUX_BUCKET"]
    except KeyError as missing:
        sys.exit(f"{missing} not found (.env file at the root of the project)")
    measurement = env.get("INFLUX_MEASUREMENT", "sensors")
    query = f"org={org}&bucket={bucket}"

    if args.cleanup:
        body = json.dumps({"start": "1970-01-01T00:00:00Z", "stop": "2100-01-01T00:00:00Z",
                           "predicate": f'sensor_id="{args.sensor}"'}).encode()
        call(f"{args.url}/api/v2/delete?{query}", token, body, "application/json")
        print(f"Removed the measurements of {args.sensor}")
        return

    temperature, humidity, soil = SCENARIOS[args.scenario]
    count = 3 if args.scenario == "inactive" else args.count
    for i in range(count):
        line = (f"{measurement},sensor_id={args.sensor} temperature={temperature},humidity={humidity},"
                f"soil_humidity={soil} {int(time.time())}")
        call(f"{args.url}/api/v2/write?{query}&precision=s", token, line.encode(), "text/plain; charset=utf-8")
        print(f"[{i + 1}/{count}] {args.sensor}: temperature={temperature} humidity={humidity} soil_humidity={soil}")
        if i < count - 1:
            time.sleep(args.interval)
    if args.scenario == "inactive":
        print("Now the sensor is silent. Wait SENSOR_OFFLINE_SECONDS (120 s by default) for the alert.")
    elif args.scenario != "normal":
        print("Wait a few seconds: the alert service needs 2 readings in a row to confirm.")
    print(f"When you are done:  python scripts/demo_alerts.py --cleanup --sensor {args.sensor}")


if __name__ == "__main__":
    main()
