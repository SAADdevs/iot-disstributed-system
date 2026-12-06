#!/usr/bin/env python3
"""Sets the alert thresholds of the REST API to values suited to a TOMATO crop.

    python scripts/set_tomato_thresholds.py                 # REST API on http://localhost:3000
    python scripts/set_tomato_thresholds.py http://other:3000

Only the standard library is needed. The thresholds are stored by the REST API in its Docker
volume (they survive a restart). The alert service reads them again every 30 seconds.
Edit TOMATO below to change the values, or call PUT /api/thresholds yourself (docs/rest-api.md).
"""

import json
import sys
import urllib.request

TOMATO = {
    "temperature": {"min": 12, "max": 32},     # C   under 12 growth stops, over 32 flowers drop
    "humidity": {"min": 40, "max": 90},        # %   air: under 40 too dry, over 90 fungal diseases
    "soil_humidity": {"min": 40, "max": 90},   # %   soil: under 40 irrigate, over 90 roots rot
}

base = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:3000").rstrip("/")
request = urllib.request.Request(
    f"{base}/api/thresholds", data=json.dumps(TOMATO).encode(), method="PUT",
    headers={"Content-Type": "application/json"})
try:
    with urllib.request.urlopen(request, timeout=10) as response:
        print("Thresholds now:", json.dumps(json.loads(response.read()), indent=2))
except Exception as exc:  # noqa: BLE001
    sys.exit(f"Could not update {base}/api/thresholds: {exc}\nIs the stack running? (docker compose ps)")
