"""Catching errors by category or code, and reading the rate-limit state.

Runs with or without OUREA_API_KEY (a free API key, 1,000 coordinate
forecasts a month).
"""

from ensemble_weather import (
    APIError,
    Client,
    NotFoundError,
    OutsideCoverageError,
    PermissionDeniedError,
    RateLimitError,
)

with Client() as client:  # reads OUREA_API_KEY, if set
    # A Pro-only option: per-model breakdowns. A Free key or no key gets
    # 403 PRO_REQUIRED; a Pro key gets the forecast.
    try:
        client.forecast("or/mt-hood-meadows", models=True)
        print("models: served (a Pro key)")
    except PermissionDeniedError as err:
        print(f"needs Pro: {err.code}: {err.message}")

    # A forecast by coordinates. A free key has 1,000 a month; past that the
    # API answers 429 MONTHLY_QUOTA_EXCEEDED until 00:00 UTC on the 1st, and
    # Retry-After says how many seconds that is. With no key it is
    # PRO_REQUIRED, and may name a nearby location that needs no key.
    try:
        client.get_point_forecast(45.33, -121.67)
        print("coordinates: served")
    except RateLimitError as err:
        if err.code == "MONTHLY_QUOTA_EXCEEDED":
            print(f"monthly coordinate allowance used up; resets in {err.retry_after} s")
        else:
            print(f"rate limited; retry after {err.retry_after} s")
    except PermissionDeniedError as err:
        near = err.nearest_location
        if near is not None:
            print(f"no key: try {near.url} ({near.slug}, {near.distance_km} km away)")
        else:
            print(f"no key: {err.code}: {err.message}")

    # Coordinates outside the forecast domain (CONUS).
    try:
        client.get_point_forecast(45.0, 10.0)
    except OutsideCoverageError as err:
        print(f"outside coverage: {err.code}: {err.message}")
    except PermissionDeniedError as err:  # no key: PRO_REQUIRED comes first
        print(f"no key: {err.code}")

    # Any API error carries the status, the code (verbatim) and a request id.
    try:
        client.forecast("or/no-such-place")
    except NotFoundError as err:
        print(f"{err.status} {err.code}: {err.message} (request id {err.request_id})")
        print(f"see {err.doc_url}")
    except RateLimitError as err:
        print(f"rate limited; retry after {err.retry_after} s")
    except APIError as err:
        print(f"API error {err.status} {err.code}")

    # Rate-limit state is what the server reported on the last response. It
    # is absent on anonymous responses the edge may share between callers.
    forecast = client.forecast("or/mt-hood-meadows")
    limit = forecast.rate_limit or client.rate_limit
    if limit is None:
        print("rate limit: not reported on this (edge-cacheable) response")
    else:
        print(f"rate limit: {limit.remaining} of {limit.limit} left, resets in {limit.reset} s")
