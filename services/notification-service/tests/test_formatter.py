import unittest

from telegram.formatter import format_alert, number

BASE = {"alert_id": "1", "sensor_id": "esp32-03", "timestamp": "2026-12-06T09:23:40Z", "reminder": False,
        "values": {"temperature": 91.0, "humidity": 4.0, "soil_humidity": 43.7}, "details": {}}


def alert(**kw):
    return {**BASE, **kw}


class FormatterTest(unittest.TestCase):
    def test_fire(self):
        text = format_alert(alert(status="firing", kind="fire", severity="critical", metric="fire", type="fire",
                                  value=91.0, threshold=50.0,
                                  details={"fire_temperature_c": 50.0, "fire_humidity_pct": 25.0}), "en")
        for part in ("FIRE ALERT", "esp32-03", "91 °C (fire limit: 50 °C)", "Air humidity: 4 % (dry air limit: 25 %)",
                     "Soil humidity: 43.7 %", "2026-12-06 09:23:40 UTC", "emergency"):
            self.assertIn(part, text)

    def test_fire_in_french_and_without_humidity_rule(self):
        text = format_alert(alert(status="firing", kind="fire", metric="fire", type="fire", value=91.0, threshold=50.0,
                                  details={"fire_humidity_pct": None}), "fr")
        self.assertIn("ALERTE INCENDIE", text)
        self.assertIn("Humidité de l'air : 4 %", text)
        self.assertNotIn("seuil d'air sec", text)

    def test_threshold_alerts_have_a_tomato_advice_for_every_case(self):
        for metric in ("temperature", "humidity", "soil_humidity"):
            for type_ in ("above_max", "below_min"):
                for lang in ("en", "fr"):
                    text = format_alert(alert(status="firing", kind="threshold", metric=metric, type=type_,
                                              value=36.24, threshold=32.0), lang)
                    self.assertIn("⚠️", text)
                    self.assertIn("👉", text)
                    self.assertIn("36.2", text)
                    self.assertIn("32", text)

    def test_reminder_resolved_offline_online(self):
        t = format_alert(alert(status="firing", kind="threshold", metric="soil_humidity", type="below_min",
                               value=30, threshold=40, reminder=True), "en")
        self.assertIn("Reminder", t)
        r = format_alert(alert(status="resolved", kind="threshold", metric="soil_humidity", type="below_min",
                               value=55, threshold=40), "en")
        self.assertIn("Back to normal: Soil humidity", r)
        off = format_alert(alert(status="firing", kind="offline", metric="connectivity", type="no_data",
                                 value=130, threshold=120), "en")
        self.assertIn("SENSOR INACTIVE", off)
        self.assertIn("2 min 10 s", off)
        on = format_alert(alert(status="resolved", kind="offline", metric="connectivity", type="no_data",
                                value=0, threshold=120), "fr")
        self.assertIn("de nouveau en ligne", on)

    def test_missing_fields_never_crash(self):
        for a in ({}, {"kind": "fire"}, {"kind": "threshold", "status": "firing"}, {"kind": "offline"}, {"kind": "???"}):
            for lang in ("en", "fr"):
                self.assertIsInstance(format_alert(a, lang), str)

    def test_number(self):
        self.assertEqual((number(12.0), number(36.24), number(None), number("x")), ("12", "36.2", "?", "?"))


if __name__ == "__main__":
    unittest.main()
