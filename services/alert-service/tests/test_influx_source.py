import unittest
from datetime import datetime, timezone

from sources.influxdb_source import InfluxSource


class Record:
    def __init__(self, values, when):
        self.values, self._when = values, when

    def get_time(self):
        return self._when


class Table:
    def __init__(self, records):
        self.records = records


class FakeQueryApi:
    def __init__(self):
        self.tables, self.queries = [], []

    def query(self, flux):
        self.queries.append(flux)
        return self.tables


def at(sec):
    return datetime.fromtimestamp(1_800_000_000 + sec, timezone.utc)


def make():
    source = InfluxSource.__new__(InfluxSource)       # no real InfluxDB client needed
    source.bucket, source.measurement = "iot-bucket", "sensors"
    source.query_api, source.processed = FakeQueryApi(), {}
    return source


class InfluxSourceTest(unittest.TestCase):
    def test_new_readings_are_sorted_complete_and_not_returned_twice(self):
        s = make()
        s.query_api.tables = [Table([
            Record({"sensor_id": "b", "temperature": 21.0, "humidity": 50.0, "soil_humidity": 40.0}, at(2)),
            Record({"sensor_id": "a", "temperature": None, "humidity": 55.0, "soil_humidity": 60.0}, at(0)),
        ])]
        first = s.new_readings(30)
        self.assertEqual([r["sensor_id"] for r in first], ["a", "b"])
        self.assertIsNone(first[0]["temperature"])                      # value dropped by the AI filter
        self.assertEqual(first[1]["timestamp"], "2027-01-15T08:00:02Z")
        self.assertEqual(s.new_readings(30), [])                        # same rows again: nothing new
        s.query_api.tables[0].records.append(
            Record({"sensor_id": "a", "temperature": 22.0, "humidity": 55.0, "soil_humidity": 60.0}, at(2)))
        self.assertEqual([r["sensor_id"] for r in s.new_readings(30)], ["a"])

    def test_query_uses_bucket_measurement_fields_and_window(self):
        s = make()
        s.new_readings(30)
        flux = s.query_api.queries[0]
        for part in ('from(bucket: "iot-bucket")', 'r._measurement == "sensors"', "range(start: -45s)",
                     'r._field == "soil_humidity"', "pivot("):
            self.assertIn(part, flux)

    def test_last_seen_keeps_the_newest_time_per_sensor(self):
        s = make()
        s.query_api.tables = [Table([Record({"sensor_id": "a"}, at(5))]), Table([Record({"sensor_id": "b"}, at(9))])]
        self.assertEqual(s.last_seen(86400), {"a": at(5).timestamp(), "b": at(9).timestamp()})
        self.assertIn("range(start: -86400s)", s.query_api.queries[0])


if __name__ == "__main__":
    unittest.main()
