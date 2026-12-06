import io
import json
import unittest
import urllib.error
from unittest import mock

import weather

GEO = {"results": [{"name": "London", "country": "United Kingdom",
                    "latitude": 51.5, "longitude": -0.12}]}
CUR = {"current": {"temperature_2m": 12.3, "apparent_temperature": 10.1,
                   "relative_humidity_2m": 80, "wind_speed_10m": 15.0,
                   "weather_code": 61}}


def fake_urlopen(payloads):
    """Return a urlopen stand-in yielding payloads in order, recording URLs."""
    calls = []
    it = iter(payloads)

    def _open(url, timeout=None):
        calls.append(url)
        return io.StringIO(json.dumps(next(it)))
    _open.calls = calls
    return _open


class WeatherTests(unittest.TestCase):
    def test_geocode_ok(self):
        with mock.patch("urllib.request.urlopen", fake_urlopen([GEO])):
            p = weather.geocode("London")
        self.assertEqual(p["lat"], 51.5)
        self.assertEqual(p["country"], "United Kingdom")

    def test_geocode_not_found(self):
        with mock.patch("urllib.request.urlopen", fake_urlopen([{}])):
            with self.assertRaises(weather.WeatherError):
                weather.geocode("Nowhereville")

    def test_network_error(self):
        with mock.patch("urllib.request.urlopen",
                        side_effect=urllib.error.URLError("down")):
            with self.assertRaisesRegex(weather.WeatherError, "Network"):
                weather.geocode("London")

    def test_imperial_params(self):
        fo = fake_urlopen([CUR])
        with mock.patch("urllib.request.urlopen", fo):
            weather.fetch_current(1, 2, imperial=True)
        self.assertIn("fahrenheit", fo.calls[0])

    def test_missing_current(self):
        with mock.patch("urllib.request.urlopen", fake_urlopen([{}])):
            with self.assertRaises(weather.WeatherError):
                weather.fetch_current(1, 2)

    def test_format_summary(self):
        place = {"name": "London", "country": "UK"}
        out = weather.format_summary(place, CUR["current"])
        self.assertIn("London, UK: Light rain", out)
        self.assertIn("12.3°C", out)
        self.assertIn("15.0 km/h", out)

    def test_unknown_code(self):
        cur = dict(CUR["current"], weather_code=999)
        self.assertIn("Unknown", weather.format_summary(
            {"name": "X", "country": ""}, cur))

    def test_main_success(self):
        with mock.patch("urllib.request.urlopen", fake_urlopen([GEO, CUR])), \
             mock.patch("sys.stdout", new=io.StringIO()) as out:
            rc = weather.main(["London"])
        self.assertEqual(rc, 0)
        self.assertIn("Light rain", out.getvalue())

    def test_main_error(self):
        with mock.patch("urllib.request.urlopen", fake_urlopen([{}])), \
             mock.patch("sys.stderr", new=io.StringIO()) as err:
            rc = weather.main(["Atlantis"])
        self.assertEqual(rc, 1)
        self.assertIn("not found", err.getvalue())


if __name__ == "__main__":
    unittest.main()
