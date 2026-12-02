"""A forecast at coordinates and a chosen elevation, with a free API key.

A free API key gets 1,000 coordinate forecasts a month. Make one at
https://oureawx.com/account and export it as OUREA_API_KEY; without one this
example says so and exits 0.
"""

import os
import sys

from ensemble_weather import Client

api_key = os.environ.get("OUREA_API_KEY")  # free API key, 1,000 coordinate forecasts a month
if not api_key:
    print("point_forecast: set OUREA_API_KEY to your free API key to run this example.")
    sys.exit(0)

with Client(api_key) as client:
    forecast = client.get_point_forecast(45.3311, -121.6649, elevation_m=2000, max_hours=48)

point = forecast.point
if point is not None:
    print(f"Forecast at {point.lat}, {point.lon}, {point.elevation} m ({point.elevation_source})")
for hour in forecast.forecast.timeseries:
    wind = hour.ensemble.wind_speed
    print(f"{hour.valid_time:%a %H:%M} UTC  median wind {wind.median} m/s, p90 {wind.p90} m/s")
