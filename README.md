# ensemble-weather

Official Python SDK for the [Ourea](https://oureawx.com) probabilistic weather API.

[![CI](https://github.com/Ourea-Technologies/ensemble-weather-python/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Ourea-Technologies/ensemble-weather-python/actions/workflows/ci.yml)
[![Security](https://github.com/Ourea-Technologies/ensemble-weather-python/actions/workflows/security.yml/badge.svg?branch=main)](https://github.com/Ourea-Technologies/ensemble-weather-python/actions/workflows/security.yml)
[![PyPI](https://img.shields.io/pypi/v/ensemble-weather)](https://pypi.org/project/ensemble-weather/)
[![Python versions](https://img.shields.io/pypi/pyversions/ensemble-weather)](https://pypi.org/project/ensemble-weather/)
[![Licence: BSD-2-Clause](https://img.shields.io/badge/licence-BSD--2--Clause-blue)](LICENSE)
[![Docs](https://readthedocs.org/projects/ensemble-weather/badge/?version=latest)](https://ensemble-weather.readthedocs.io)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/Ourea-Technologies/ensemble-weather-python/badge)](https://scorecard.dev/viewer/?uri=github.com/Ourea-Technologies/ensemble-weather-python)

## Install

```sh
pip install ensemble-weather
```

## Quickstart

A forecast at any coordinates in the forecast domain (CONUS), with a free
API key. Create an account at https://oureawx.com/register, then make a key
at https://oureawx.com/account, and export it:

```sh
export OUREA_API_KEY=ow_...
```

```python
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
for hour in forecast.series.timeseries:
    wind = hour.ensemble.wind_speed
    print(f"{hour.valid_time:%a %H:%M} UTC  median wind {wind.median} m/s, p90 {wind.p90} m/s")
```

This is [`examples/point_forecast.py`](examples/point_forecast.py); CI runs it.
A free key gets **1,000 forecasts by coordinates per UTC calendar month**.
Past that, the call raises `RateLimitError` with `code ==
"MONTHLY_QUOTA_EXCEEDED"` (a `429`) until 00:00 UTC on the 1st; its
`retry_after` is the seconds until then. A Pro key is unmetered.

### No key: named locations

No signup and no key: forecasts for named locations (ski areas, passes,
towns) are open to anonymous calls at the Free tier.

```python
from ensemble_weather import Chance, Client

with Client() as client:  # no key: anonymous calls use the Free tier
    forecast = client.forecast(
        "or/mt-hood-meadows",
        units="imperial",
        prob=[Chance.at_least("snowfall", 6, "in")],  # window: the next 24 h
    )

print(forecast.location.name)
for hour in forecast.series.timeseries[:24]:
    temp = hour.ensemble.temperature
    print(f"{hour.valid_time:%a %H:%M} UTC  {temp.p10} to {temp.p90} °F (p10-p90)")

snow = forecast.probabilities[0]
chance = "not available" if snow.value is None else f"{snow.value:.0%}"
print(f"Chance of at least 6 in of snow in the next 24 h: {chance} ({snow.members} members)")
```

This is [`examples/quickstart.py`](examples/quickstart.py); CI runs it.

## Authentication

Pass a key to the constructor, or set `OUREA_API_KEY`:

```sh
export OUREA_API_KEY=ow_...   # or: Client("ow_...")
```

- **Anonymous** (no key): forecasts, current conditions and alerts for named
  locations at the Free tier (10-day horizon, latest run, the members'
  plume view), plus search and the catalog.
- **Free key**: the same, with your own rate-limit budget, plus 1,000
  forecasts by coordinates (`get_point_forecast`) per UTC calendar month,
  shared by the account's keys. Past that, `429 MONTHLY_QUOTA_EXCEEDED`
  until the month turns. A key on a Plus or Founder account is a Free key.
- **Pro key**: the 15-day horizon, unmetered forecasts by coordinates,
  current conditions and alerts at coordinates (`get_point_current`,
  `get_point_alerts`), every member variable, per-model breakdowns and
  historical runs.

Get a key: create an account at https://oureawx.com/register, then make a
key at https://oureawx.com/account. See [pricing](https://oureawx.com/pricing). The key is sent only as
`X-API-Key`, only to the API's own host, and never on the open routes
(search, catalog detail, attribution), so those share the edge cache with
everyone; pass `send_key_on_open_routes=True` to attribute every request to
your key. The key never appears in logs, errors or `repr`.

## Probabilities, not single numbers

Every forecast value is a distribution (`Quantiles`) computed by the server
from the full ensemble. Ask for a **chance** of crossing a threshold:

```python
from ensemble_weather import Chance, Client, Total, Window

client = Client()
terms = [
    Chance.at_least("snowfall", 12, "in", window=72),  # P(0-72 h snowfall >= 12 in)
    Chance.at_most("temperature", 32, "degF", window=Window(6, 18), aggregation="all"),
]
forecast = client.forecast("or/mt-hood-meadows", prob=terms)
for p in forecast.probabilities:  # in your order, each with its reference class
    print(p.variable, p.op, p.threshold, p.window, p.aggregation, p.value, p.members)
```

For a **storm total**, ask for the window total's distribution:

```python
forecast = client.forecast("or/mt-hood-meadows", totals=[Total("snowfall", 72)])
storm = forecast.window_totals[0].quantiles  # None (see null_reason) when not covered
```

Read **quantiles** directly; `median` is the p50, not "the forecast":

```python
temp = forecast.series.timeseries[0].ensemble.temperature
print(temp.p10, temp.median, temp.p90, temp.range(25, 75))
```

The SDK never sums, averages or interpolates quantiles, and never derives a
probability from them: the sum of hourly medians is not the median total.
A threshold you give in another unit is converted exactly into the
request's units before sending; response values are never converted. More in
[Probabilities](https://docs.oureawx.com/concepts/probabilities).

## Names that differ from the API's JSON

A JSON field that repeats a word of the type holding it would read twice in
Python (`forecast.forecast`, `current.current`, `probability.probability`),
so the SDK names it differently. There is one table for every Ourea SDK
(ensemble-weather-spec BEHAVIOR.md 3.0). The decoder maps the names, and
`to_dict()` writes the JSON names back. Every other field keeps its JSON
name, and the GeoJSON routes (`alert_outlines`, `avalanche_zones`) are
passed through untouched: an avalanche zone's `properties.forecast_url`
stays `forecast_url`.

| Type | JSON field | SDK attribute |
|---|---|---|
| `ForecastResponse` | `forecast` | `series` |
| `ForecastResponse` | `elevation_forecasts` | `elevations` |
| `CurrentResponse` | `current` | `now` |
| `CurrentConditions` | `condition` | `code` |
| `CurrentConditions` | `condition_text` | `text` |
| `CurrentConditions` | `condition_icon` | `icon` |
| `CurrentStation` | `station_id` | `id` |
| `ProbabilityResult` | `probability` | `value` |
| `ProbabilityThresholds` | `daily_precipitation_probability` | `daily_precipitation` |
| `ProbabilityThresholds` | `daily_precipitation_occurrence_probability` | `daily_precipitation_occurrence` |
| `ProbabilityThresholds` | `daily_snow_probability` | `daily_snow` |
| `WindowTotal` | `window_start_hours` | `start_hours` |
| `WindowTotal` | `window_end_hours` | `end_hours` |
| `MemberGroup` | `members` | `items` |
| `MemberForecast` | `member_id` | `id` |
| `MemberPlume` | `members` | `pool` |
| `AlertsResponse` | `alerts` | `items` |
| `AlertsResponse` | `alert_count` | `count` |
| `LocationsResponse` | `locations` | `items` |
| `NearbyLocationsResponse` | `location` | `origin` |
| `NearbyLocationsResponse` | `locations` | `items` |
| `NearbyPointResponse` | `locations` | `items` |
| `RunsResponse` | `runs` | `items` |
| `ElevationForecast` | `elevation` | `height` |
| `ElevationSummary` | `elevation` | `height` |
| `SnowTrendResponseElevation` | `elevation` | `height` |
| `PublicCatalogElevation` | `elevation_m` | `height_m` |
| `PublicCatalogStation` | `source_station_id` | `source_id` |
| `PublicCatalogStation` | `station_status` | `status` |
| `PublicCatalogStation` | `station_url` | `url` |
| `PublicCatalogNearbyStation` | `station_status` | `status` |
| `CatalogTemplateSummary` | `template_variant` | `variant` |
| `CatalogResolvedEntry` | `resolved_locale` | `locale` |
| `SensorObservation` | `observation_time` | `observed_at` |
| `PassHour` | `snow_level_above_pass` | `snow_level_margin` |
| `PassStatusSegment` | `status` | `state` |
| `PassStatusSegment` | `status_text` | `text` |
| `AvalancheForecast` | `forecast_url` | `url` |
| `SeasonTotal` | `total` | `amount` |
| `SnowTrendDay` | `snow` | `amount` |

## Every route

| Method (`Client` and `AsyncClient`) | Route | Access |
|---|---|---|
| `forecast`, `get_point_forecast` | a named location's forecast; one at coordinates | anonymous; Pro |
| `current`, `get_point_current` | current conditions (a mountain pass also gets `pass_`) | anonymous; Pro |
| `alerts`, `get_point_alerts` | active alerts | anonymous; Pro |
| `nearby`, `get_point_nearby` | nearby locations | anonymous |
| `search` | search by name, optionally `sort` by a metric and `near` a point | anonymous |
| `explore`, `iter_explore` | places ranked by a metric (`snow_5d`, `base_depth`, `season_precip`, ...) | anonymous |
| `season` | observed season-to-date precipitation and snowfall | anonymous |
| `snow_trend` | each recent run's daily snowfall, run by run | Plus or Pro |
| `snowpack`, `snowpack_plume` | the modelled snowpack and its snow-depth plume (beta) | anonymous |
| `alert_outlines`, `avalanche_zones` | GeoJSON for maps: alert outlines, avalanche zones and ratings | anonymous |
| `list_locations`, `iter_locations` | every location, paged | anonymous |
| `list_catalog_locations`, `catalog_location`, `list_catalog_stations`, `catalog_station` | the catalog | anonymous |
| `runs`, `composition`, `attribution` | served runs, the blend's models and members, data credits | anonymous |

`members="plume"` on a forecast returns the plume view: columns in
`forecast.plume`, ready to draw.

## More examples

| Example | Shows |
|---|---|
| [`point_forecast.py`](examples/point_forecast.py) | the quickstart above: a forecast at coordinates and an elevation (free key from `OUREA_API_KEY`) |
| [`quickstart.py`](examples/quickstart.py) | a named location, anonymous (no key) |
| [`chance_of_snow.py`](examples/chance_of_snow.py) | several `prob` terms in one call, with windows and member counts |
| [`storm_total.py`](examples/storm_total.py) | `totals` window distributions for precipitation and snowfall |
| [`search_and_catalog.py`](examples/search_and_catalog.py) | search, then page through the catalog with the cursor |
| [`current_and_alerts.py`](examples/current_and_alerts.py) | current conditions and active alerts for a location |
| [`error_handling.py`](examples/error_handling.py) | `PRO_REQUIRED` on a Pro-only option (`models=True`), recognising `MONTHLY_QUOTA_EXCEEDED`, an out-of-coverage error; reading rate-limit state |
| [`units.py`](examples/units.py) | the same forecast in metric and imperial |
| [`async_forecast.py`](examples/async_forecast.py) | `AsyncClient` with `asyncio.gather` |
| [`snow_report.py`](examples/snow_report.py) | `explore` rankings, a season to date, and the run-by-run snow trend |

## Errors, retries and rate limits

Every error derives from `OureaError`. HTTP errors are `APIError`s with
`status`, `code` (the API's string, verbatim), `message`, `request_id` and
`doc_url`, in one subclass per category: `AuthenticationError`, `PermissionDeniedError`,
`NotFoundError`, `InvalidRequestError`, `OutsideCoverageError`,
`RateLimitError` (with `retry_after`) and `UnavailableError`. With no
response at all you get `APIConnectionError`; a call refused before sending
(an invalid term, say) raises `UsageError`, which is also a `ValueError`.

```python
from ensemble_weather import OutsideCoverageError

try:
    client.get_point_forecast(45.0, 10.0)
except OutsideCoverageError as err:
    print(err.code, err.message)
```

Connection errors, 429, 502, 503 and 504 are retried up to `max_retries`
(default 2) with full-jitter backoff, honouring `Retry-After` (on 429, 503
and 504) up to 60 s. A longer `Retry-After`, such as the one on
`MONTHLY_QUOTA_EXCEEDED`, is raised at once rather than waited out.
Nothing else is retried. The rate-limit state the server reported is on
`result.rate_limit` and `client.rate_limit` (`limit`, `remaining`, `reset`,
`policy`); the SDK never hard-codes limits.

Responses are cached locally by `ETag` (in memory, 256 entries / 32 MiB) and
revalidated on every call, so an unchanged forecast costs a `304`. Pass
`cache=False` to disable it, or your own `Cache` to share one.

## Documentation

- Guides: https://docs.oureawx.com
- This SDK's guide: https://docs.oureawx.com/python
- API reference: https://ensemble-weather.readthedocs.io
- The OpenAPI contract: [ensemble-weather-spec](https://github.com/Ourea-Technologies/ensemble-weather-spec/blob/main/openapi/v1/openapi.yaml)
  (a pinned copy is in [`spec/`](spec/))

This SDK targets API contract **v1**.

## Supported versions

CPython 3.10, 3.11, 3.12, 3.13 and 3.14, tested in CI. The one runtime
dependency is [httpx](https://www.python-httpx.org/); pandas is an optional
extra (`pip install "ensemble-weather[pandas]"`) for `to_dataframe()`.

## Contributing, security, licence

- Contributing: [CONTRIBUTING.md](CONTRIBUTING.md).
- Security: report privately, as [SECURITY.md](SECURITY.md) describes.
- Licence: [BSD-2-Clause](LICENSE), Copyright (c) 2026 Ourea Technologies.
