"""Reads the sensor measurements from InfluxDB (the database filled by the ingestion service).

Two Flux queries, written like the ones of the REST API (same bucket, same measurement,
same tag sensor_id, same fields):

  * last_seen():      the time of the last measurement of every sensor (to find inactive sensors)
  * new_readings():   the measurements stored since the last call, oldest first

A point of InfluxDB can miss a field: the ingestion service does not store a value that its AI
model judged to be an anomaly (the other values of the same reading are stored). A missing
field comes back as None and the engine simply does not use it.

Every method raises when InfluxDB cannot be reached: the monitor catches it and tries again
at the next cycle.
"""

import logging
from datetime import datetime, timezone

from influxdb_client import InfluxDBClient

log = logging.getLogger("alert.influx")

FIELDS = ("temperature", "humidity", "soil_humidity")
FIELD_FILTER = " or ".join(f'r._field == "{name}"' for name in FIELDS)
# Extra seconds read before the last poll, so a point stored a little late is not missed.
OVERLAP_SECONDS = 15


def to_stamp(value):
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class InfluxSource:
    def __init__(self, url, token, org, bucket, measurement, timeout_ms=5000):
        self.bucket = bucket
        self.measurement = measurement
        self.client = InfluxDBClient(url=url, token=token, org=org, timeout=timeout_ms)
        self.query_api = self.client.query_api()
        self.processed = {}   # sensor_id -> time (epoch) of the newest reading already given out

    def close(self):
        self.client.close()

    # ---------------------------------------------------------------- last_seen
    def last_seen(self, lookback_seconds):
        """{sensor_id: epoch of its last measurement}, for the sensors seen in the look-back period."""
        flux = f'''
            from(bucket: "{self.bucket}")
              |> range(start: -{int(lookback_seconds)}s)
              |> filter(fn: (r) => r._measurement == "{self.measurement}")
              |> filter(fn: (r) => {FIELD_FILTER})
              |> group(columns: ["sensor_id"])
              |> last()
        '''
        result = {}
        for table in self.query_api.query(flux):
            for record in table.records:
                sensor_id = record.values.get("sensor_id")
                when = record.get_time()
                if sensor_id and when:
                    result[sensor_id] = max(result.get(sensor_id, 0.0), when.timestamp())
        return result

    # ------------------------------------------------------------ new_readings
    def new_readings(self, window_seconds):
        """The measurements of the last `window_seconds` that were not returned before,
        oldest first. Each one is a dict like the message of a sensor:
        {"sensor_id", "timestamp", "temperature", "humidity", "soil_humidity"}."""
        flux = f'''
            from(bucket: "{self.bucket}")
              |> range(start: -{int(window_seconds + OVERLAP_SECONDS)}s)
              |> filter(fn: (r) => r._measurement == "{self.measurement}")
              |> filter(fn: (r) => {FIELD_FILTER})
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
              |> group()
              |> sort(columns: ["_time"])
        '''
        readings = []
        for table in self.query_api.query(flux):
            for record in table.records:
                values = record.values
                sensor_id = values.get("sensor_id")
                when = record.get_time()
                if not sensor_id or when is None:
                    continue
                epoch = when.timestamp()
                if epoch <= self.processed.get(sensor_id, 0.0):
                    continue   # already handled (the windows overlap on purpose)
                readings.append((epoch, {
                    "sensor_id": sensor_id,
                    "timestamp": to_stamp(when),
                    **{name: values.get(name) for name in FIELDS},
                }))
        readings.sort(key=lambda item: item[0])
        for epoch, reading in readings:
            self.processed[reading["sensor_id"]] = max(self.processed.get(reading["sensor_id"], 0.0), epoch)
        return [reading for _, reading in readings]
