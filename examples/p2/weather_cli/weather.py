#!/usr/bin/env python3
"""Fetch current weather for a city using the Open-Meteo API (no key needed)."""
import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

WMO_CODES = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Dense drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow",
    80: "Rain showers", 81: "Rain showers", 82: "Violent rain showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with heavy hail",
}


class WeatherError(Exception):
    pass


def _get_json(url, params, timeout=10):
    full = f"{url}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(full, timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.URLError as e:
        raise WeatherError(f"Network error: {getattr(e, 'reason', e)}")
    except (json.JSONDecodeError, OSError) as e:
        raise WeatherError(f"Failed to fetch data: {e}")


def geocode(city):
    data = _get_json(GEOCODE_URL, {"name": city, "count": 1, "format": "json"})
    results = data.get("results")
    if not results:
        raise WeatherError(f"City not found: {city}")
    r = results[0]
    return {"name": r["name"], "country": r.get("country", ""),
            "lat": r["latitude"], "lon": r["longitude"]}


def fetch_current(lat, lon, imperial=False):
    params = {
        "latitude": lat, "longitude": lon,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
                   "wind_speed_10m,weather_code",
    }
    if imperial:
        params.update(temperature_unit="fahrenheit", wind_speed_unit="mph")
    data = _get_json(FORECAST_URL, params)
    if "current" not in data:
        raise WeatherError("Unexpected API response: missing 'current'")
    return data["current"]


def format_summary(place, current, imperial=False):
    t, w = ("°F", "mph") if imperial else ("°C", "km/h")
    cond = WMO_CODES.get(current.get("weather_code"), "Unknown conditions")
    loc = place["name"] + (f", {place['country']}" if place["country"] else "")
    return (
        f"Weather in {loc}: {cond}\n"
        f"  Temperature: {current['temperature_2m']}{t} "
        f"(feels like {current['apparent_temperature']}{t})\n"
        f"  Humidity:    {current['relative_humidity_2m']}%\n"
        f"  Wind:        {current['wind_speed_10m']} {w}"
    )


def main(argv=None):
    p = argparse.ArgumentParser(description="Show current weather for a city.")
    p.add_argument("city", nargs="+", help="City name, e.g. London")
    p.add_argument("-i", "--imperial", action="store_true",
                   help="Use °F and mph instead of °C and km/h")
    args = p.parse_args(argv)
    try:
        place = geocode(" ".join(args.city))
        current = fetch_current(place["lat"], place["lon"], args.imperial)
        print(format_summary(place, current, args.imperial))
    except (WeatherError, KeyError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
