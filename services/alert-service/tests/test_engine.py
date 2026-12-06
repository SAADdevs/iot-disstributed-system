import unittest

from rules.engine import AlertEngine, EngineSettings, iso

T = {"temperature": {"min": 12, "max": 32}, "humidity": {"min": 40, "max": 90}, "soil_humidity": {"min": 40, "max": 90}}
T0 = 1_800_000_000.0


def reading(sensor="esp32-01", temp=24.0, hum=60.0, soil=60.0, at=T0):
    return {"sensor_id": sensor, "timestamp": iso(at), "temperature": temp, "humidity": hum, "soil_humidity": soil}


def make(**kw):
    return AlertEngine(EngineSettings(**kw), clock=lambda: T0)


class ThresholdAlerts(unittest.TestCase):
    def test_normal_values_give_no_alert(self):
        e = make()
        for i in range(10):
            self.assertEqual(e.process(reading(), T, now=T0 + i), [])

    def test_single_bad_reading_is_ignored(self):
        e = make()
        self.assertEqual(e.process(reading(temp=40), T, now=T0), [])
        self.assertEqual(e.process(reading(temp=24), T, now=T0 + 2), [])

    def test_alert_after_two_bad_readings_then_silence(self):
        e = make()
        e.process(reading(temp=36), T, now=T0)
        events = e.process(reading(temp=36.5), T, now=T0 + 2)
        self.assertEqual(len(events), 1)
        ev = events[0]
        self.assertEqual((ev["status"], ev["kind"], ev["severity"]), ("firing", "threshold", "warning"))
        self.assertEqual((ev["sensor_id"], ev["metric"], ev["type"], ev["value"], ev["threshold"]),
                         ("esp32-01", "temperature", "above_max", 36.5, 32))
        for i in range(3, 20):   # still too hot: no new message before the repeat period
            self.assertEqual(e.process(reading(temp=37), T, now=T0 + 2 * i), [])

    def test_below_min_and_each_metric(self):
        e = make(confirm_readings=1)
        types = {(ev["metric"], ev["type"]) for ev in e.process(reading(temp=5, hum=95, soil=10), T, now=T0)}
        self.assertEqual(types, {("temperature", "below_min"), ("humidity", "above_max"), ("soil_humidity", "below_min")})

    def test_reminder_only_after_repeat_period(self):
        e = make(repeat_seconds=600)
        e.process(reading(soil=10), T, now=T0)
        self.assertEqual(len(e.process(reading(soil=10), T, now=T0 + 2)), 1)
        self.assertEqual(e.process(reading(soil=10), T, now=T0 + 500), [])
        again = e.process(reading(soil=10), T, now=T0 + 603)
        self.assertEqual(len(again), 1)
        self.assertTrue(again[0]["reminder"])

    def test_resolved_after_three_good_readings(self):
        e = make()
        e.process(reading(soil=10), T, now=T0)
        e.process(reading(soil=10), T, now=T0 + 2)
        self.assertEqual(e.process(reading(soil=55), T, now=T0 + 4), [])
        self.assertEqual(e.process(reading(soil=55), T, now=T0 + 6), [])
        done = e.process(reading(soil=55), T, now=T0 + 8)
        self.assertEqual([ev["status"] for ev in done], ["resolved"])
        # and a new problem is reported again
        e.process(reading(soil=10), T, now=T0 + 10)
        self.assertEqual(len(e.process(reading(soil=10), T, now=T0 + 12)), 1)

    def test_a_good_reading_in_the_middle_restarts_the_count(self):
        e = make()
        e.process(reading(temp=40), T, now=T0)
        e.process(reading(temp=24), T, now=T0 + 2)
        self.assertEqual(e.process(reading(temp=40), T, now=T0 + 4), [])

    def test_sensors_are_independent(self):
        e = make()
        e.process(reading("a", soil=10), T, now=T0)
        e.process(reading("b", soil=60), T, now=T0)
        self.assertEqual(e.process(reading("b", soil=60), T, now=T0 + 2), [])
        self.assertEqual(e.process(reading("a", soil=10), T, now=T0 + 2)[0]["sensor_id"], "a")

    def test_missing_value_is_neither_good_nor_bad(self):
        # the ingestion service leaves out a value that the AI judged anomalous
        e = make()
        e.process(reading(temp=40), T, now=T0)
        e.process(reading(temp=None), T, now=T0 + 2)
        self.assertEqual(len(e.process(reading(temp=40), T, now=T0 + 4)), 1)

    def test_unusable_messages_raise(self):
        e = make()
        for bad in ("text", {"temperature": 20}, {"sensor_id": "x"}, {"sensor_id": "x", "temperature": "abc"},
                    {"sensor_id": "x", "temperature": float("nan")}):
            with self.assertRaises(ValueError):
                e.process(bad, T, now=T0)


class Fire(unittest.TestCase):
    def test_fire_needs_two_readings_and_is_critical(self):
        e = make()
        self.assertEqual(e.process(reading(temp=90, hum=5), T, now=T0), [])
        events = e.process(reading(temp=91, hum=4), T, now=T0 + 2)
        fire = [ev for ev in events if ev["kind"] == "fire"]
        self.assertEqual(len(fire), 1)
        self.assertEqual((fire[0]["severity"], fire[0]["status"], fire[0]["value"]), ("critical", "firing", 91))
        self.assertEqual(fire[0]["details"]["fire_humidity_pct"], 25)

    def test_heat_and_dry_alerts_are_not_sent_during_a_fire(self):
        e = make()
        e.process(reading(temp=90, hum=5), T, now=T0)
        events = e.process(reading(temp=91, hum=4), T, now=T0 + 2)
        self.assertEqual([ev["kind"] for ev in events], ["fire"])

    def test_missing_humidity_does_not_block_the_fire_alarm(self):
        # a fast humidity drop is filtered out of InfluxDB by the ingestion AI: only the temperature is there
        e = make()
        e.process(reading(temp=60, hum=None), T, now=T0)
        events = e.process(reading(temp=62, hum=None), T, now=T0 + 2)
        self.assertEqual([ev["kind"] for ev in events], ["fire"])
        self.assertIsNone(events[0]["values"]["humidity"])

    def test_hot_but_humid_is_not_a_fire(self):
        e = make()
        e.process(reading(temp=52, hum=60), T, now=T0)
        kinds = [ev["kind"] for ev in e.process(reading(temp=52, hum=60), T, now=T0 + 2)]
        self.assertEqual(kinds, ["threshold"])

    def test_temperature_only_mode(self):
        e = make(fire_require_low_humidity=False)
        e.process(reading(temp=52, hum=60), T, now=T0)
        kinds = {ev["kind"] for ev in e.process(reading(temp=52, hum=60), T, now=T0 + 2)}
        self.assertIn("fire", kinds)

    def test_fire_repeats_every_minute_and_resolves(self):
        e = make()
        e.process(reading(temp=90, hum=5), T, now=T0)
        e.process(reading(temp=90, hum=5), T, now=T0 + 2)
        self.assertEqual(e.process(reading(temp=90, hum=5), T, now=T0 + 30), [])
        again = e.process(reading(temp=90, hum=5), T, now=T0 + 63)
        self.assertEqual([(ev["kind"], ev["reminder"]) for ev in again], [("fire", True)])
        for i in range(2):
            self.assertEqual(e.process(reading(), T, now=T0 + 70 + i), [])
        done = e.process(reading(), T, now=T0 + 80)
        self.assertEqual([(ev["kind"], ev["status"]) for ev in done], [("fire", "resolved")])


    def test_problem_still_there_after_the_fire_is_announced_normally(self):
        e = make()
        e.process(reading(temp=90, hum=5), T, now=T0)
        e.process(reading(temp=90, hum=5), T, now=T0 + 2)
        # the fire is over but it is still too hot (40 C): fire resolved, then a normal heat alert
        kinds = []
        for i in range(6):
            kinds += [(ev["kind"], ev["status"]) for ev in e.process(reading(temp=40, hum=50), T, now=T0 + 10 + 2 * i)]
        self.assertEqual(kinds, [("fire", "resolved"), ("threshold", "firing")])


class InactiveSensors(unittest.TestCase):
    def test_silent_sensor_is_reported_once_and_resolved_when_it_returns(self):
        e = make(offline_seconds=120)
        e.process(reading("a", at=T0), T, now=T0)
        e.process(reading("b", at=T0), T, now=T0)
        self.assertEqual(e.check_offline(now=T0 + 100), [])
        e.process(reading("b", at=T0 + 100), T, now=T0 + 100)
        events = e.check_offline(now=T0 + 130)
        self.assertEqual([(ev["sensor_id"], ev["kind"], ev["status"]) for ev in events], [("a", "offline", "firing")])
        self.assertEqual(events[0]["value"], 130)
        self.assertEqual(e.check_offline(now=T0 + 200), [])                 # not repeated
        back = e.process(reading("a", at=T0 + 210), T, now=T0 + 211)
        self.assertEqual([(ev["kind"], ev["status"]) for ev in back], [("offline", "resolved")])

    def test_old_reading_does_not_bring_the_sensor_back(self):
        e = make(offline_seconds=120)
        e.process(reading("a", at=T0), T, now=T0)
        e.check_offline(now=T0 + 300)
        self.assertEqual(e.process(reading("a", at=T0 + 5), T, now=T0 + 301), [])
        self.assertIn("a", e.offline)

    def test_sensor_known_at_startup_is_checked(self):
        e = make(offline_seconds=120)
        e.note_sensor("old", T0 - 1000)
        self.assertEqual(len(e.check_offline(now=T0)), 1)

    def test_removed_sensor_is_forgotten(self):
        e = make(offline_seconds=120, forget_seconds=3600)
        e.note_sensor("gone", T0 - 7200)
        self.assertEqual(e.check_offline(now=T0), [])

    def test_disabled(self):
        e = make(offline_seconds=0)
        e.note_sensor("a", T0 - 1000)
        self.assertEqual(e.check_offline(now=T0), [])


if __name__ == "__main__":
    unittest.main()
