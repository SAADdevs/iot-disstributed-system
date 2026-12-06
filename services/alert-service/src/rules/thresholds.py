"""The thresholds of the crop, read from the REST API (GET /api/thresholds).

The REST API is the single place where thresholds are stored and changed (PUT /api/thresholds),
so the dashboard, GET /api/alerts and this service always use the same numbers.

The service must keep working when the REST API is down: it uses the last thresholds it
knew, or the DEFAULT_THRESHOLDS below (a range suited to TOMATO plants) if it never reached
the API. It asks again every THRESHOLDS_REFRESH_SECONDS, so a PUT is taken into account
without restarting anything.
"""

import copy
import json
import logging
import math
import time
import urllib.request

from rules.engine import METRICS

log = logging.getLogger("alert.thresholds")

# Tomato plants: below 12 C growth stops and the plant suffers from the cold, above 32 C the
# flowers drop and fruits do not set. Air: under 40 % the plant dries out, over 90 % fungal
# diseases (mildew, late blight) spread. Soil: under 40 % the plant needs water, over 90 % the
# roots rot. Change them with PUT /api/thresholds (see scripts/set_tomato_thresholds.py).
DEFAULT_THRESHOLDS = {
    "temperature": {"min": 12.0, "max": 32.0},
    "humidity": {"min": 40.0, "max": 90.0},
    "soil_humidity": {"min": 40.0, "max": 90.0},
}


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def parse_thresholds(data, fallback):
    """Keep every valid metric of the API answer, take the fallback for the others."""
    result = copy.deepcopy(fallback)
    if not isinstance(data, dict):
        raise ValueError("the answer is not a JSON object")
    for metric in METRICS:
        entry = data.get(metric)
        if (
            isinstance(entry, dict)
            and _number(entry.get("min")) and _number(entry.get("max"))
            and entry["min"] <= entry["max"]
        ):
            result[metric] = {"min": float(entry["min"]), "max": float(entry["max"])}
        else:
            log.warning("Invalid threshold for %s in the API answer, keeping %s", metric, result[metric])
    return result


def http_get_json(url, timeout):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


class ThresholdsClient:
    def __init__(self, base_url, refresh_seconds, timeout=3.0, fetch=http_get_json, clock=time.monotonic):
        self.url = base_url.rstrip("/") + "/api/thresholds"
        self.refresh_seconds = refresh_seconds
        self.timeout = timeout
        self.fetch = fetch
        self.clock = clock
        self.current = copy.deepcopy(DEFAULT_THRESHOLDS)
        self.failing = False
        self.next_try = 0.0   # first call fetches immediately

    def get(self):
        """The thresholds to use now. Never raises, never blocks more than `timeout` seconds."""
        now = self.clock()
        if now >= self.next_try:
            try:
                fresh = parse_thresholds(self.fetch(self.url, self.timeout), self.current)
            except Exception as exc:  # noqa: BLE001 - any problem means "keep the old thresholds"
                if not self.failing:
                    log.warning(
                        "Cannot read %s (%s: %s). Using the last known thresholds: %s",
                        self.url, type(exc).__name__, exc, self.current)
                self.failing = True
                self.next_try = now + min(self.refresh_seconds, 10)   # try again soon
            else:
                if self.failing:
                    log.info("REST API reachable again")
                if fresh != self.current or self.next_try == 0.0:
                    log.info("Thresholds in use: %s", fresh)
                self.current = fresh
                self.failing = False
                self.next_try = now + self.refresh_seconds
        return self.current
