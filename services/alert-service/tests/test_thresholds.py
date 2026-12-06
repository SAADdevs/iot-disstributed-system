import unittest

from rules.thresholds import DEFAULT_THRESHOLDS, ThresholdsClient

API = {"temperature": {"min": 10, "max": 30}, "humidity": {"min": 50, "max": 80}, "soil_humidity": {"min": 30, "max": 95}}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ThresholdsClientTest(unittest.TestCase):
    def test_uses_the_api_values_and_refreshes_on_schedule(self):
        clock, calls = Clock(), []

        def fetch(url, timeout):
            calls.append(url)
            return API

        client = ThresholdsClient("http://rest-api:3000/", 30, fetch=fetch, clock=clock)
        self.assertEqual(client.get()["temperature"], {"min": 10.0, "max": 30.0})
        client.get()
        self.assertEqual(calls, ["http://rest-api:3000/api/thresholds"])
        clock.t += 31
        client.get()
        self.assertEqual(len(calls), 2)

    def test_api_down_at_start_uses_tomato_defaults_then_recovers(self):
        clock, state = Clock(), {"up": False}

        def fetch(url, timeout):
            if not state["up"]:
                raise ConnectionError("refused")
            return API

        client = ThresholdsClient("http://x", 30, fetch=fetch, clock=clock)
        self.assertEqual(client.get(), DEFAULT_THRESHOLDS)
        state["up"] = True
        clock.t += 11                      # retried quickly (10 s), not after 30 s
        self.assertEqual(client.get()["humidity"]["min"], 50.0)

    def test_api_goes_down_keeps_last_known(self):
        clock, state = Clock(), {"up": True}

        def fetch(url, timeout):
            if not state["up"]:
                raise TimeoutError()
            return API

        client = ThresholdsClient("http://x", 30, fetch=fetch, clock=clock)
        client.get()
        state["up"] = False
        clock.t += 40
        self.assertEqual(client.get()["temperature"]["max"], 30.0)

    def test_invalid_entries_fall_back_per_metric(self):
        bad = {"temperature": {"min": 40, "max": 10}, "humidity": {"min": "a", "max": 80},
               "soil_humidity": {"min": 20, "max": 99}}
        client = ThresholdsClient("http://x", 30, fetch=lambda u, t: bad, clock=Clock())
        got = client.get()
        self.assertEqual(got["temperature"], DEFAULT_THRESHOLDS["temperature"])
        self.assertEqual(got["humidity"], DEFAULT_THRESHOLDS["humidity"])
        self.assertEqual(got["soil_humidity"], {"min": 20.0, "max": 99.0})

    def test_garbage_answer_is_handled(self):
        client = ThresholdsClient("http://x", 30, fetch=lambda u, t: "oops", clock=Clock())
        self.assertEqual(client.get(), DEFAULT_THRESHOLDS)


if __name__ == "__main__":
    unittest.main()
