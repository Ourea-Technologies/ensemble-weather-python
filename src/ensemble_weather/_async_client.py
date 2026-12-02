"""The asynchronous client."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, TypeVar

import httpx

from ._core import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT,
    MAX_REDIRECTS,
    BBox,
    BodyBuffer,
    Call,
    Core,
    LatLon,
    LocationArg,
    MembersArg,
    RawResponse,
    Retry,
    StrList,
    UnitsArg,
    _coordinates,
    _location_path,
)
from ._query import Query

if TYPE_CHECKING:
    import datetime as dt
    from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
    from types import TracebackType

    from ._cache import Cache
    from ._core import Prepared
    from .enums import AlertClass, ExploreMetric, LocationType, StationStatus, TemplateVariant
    from .probabilities import Chance, Total
    from .types import (
        AlertOutlineCollection,
        AlertsResponse,
        AttributionRegistry,
        AvalancheZoneCollection,
        CompositionResponse,
        CurrentResponse,
        ExploreItem,
        ExploreResponse,
        ForecastResponse,
        LocationsResponse,
        LocationSummary,
        NearbyLocationsResponse,
        NearbyPointResponse,
        PublicCatalogLocation,
        PublicCatalogLocationDetail,
        PublicCatalogLocationPage,
        PublicCatalogStation,
        PublicCatalogStationDetail,
        PublicCatalogStationPage,
        RateLimit,
        Response,
        RunsResponse,
        SearchLocationsResponse,
        SeasonResponse,
        SnowpackPlumeResponse,
        SnowpackResponse,
        SnowTrendResponse,
    )

__all__ = ["AsyncClient"]

R = TypeVar("R", bound="Response")


class AsyncClient:
    """An asynchronous (asyncio) client for the Ourea probabilistic weather API.

    It has the same methods as :class:`~ensemble_weather.Client`, as
    coroutines. Use it as an async context manager::

        async with AsyncClient() as client:
            forecast = await client.forecast("or/mt-hood-meadows")

    Args:
        api_key: Your API key. Defaults to the ``OUREA_API_KEY`` environment
            variable; with neither, calls are anonymous (Free tier), which is
            valid. The key is sent only as ``X-API-Key``, only to the base
            URL's host, and never to the open routes (search, catalog detail,
            attribution) unless ``send_key_on_open_routes`` is set, so those
            share the edge cache with everyone.
        base_url: The API's base URL. Defaults to ``OUREA_BASE_URL``, else
            ``https://api.oureawx.com``.
        units: The default unit system for every request that accepts one.
        timeout: Seconds per attempt.
        max_retries: Retries after the first attempt (0 disables retrying).
            Connection errors, 429, 502, 503 and 504 are retried.
        cache: ``True`` (default) for an in-memory ETag cache, ``False`` to
            disable caching, or your own :class:`~ensemble_weather.Cache`.
        send_key_on_open_routes: Send the key on the open routes too, so
            every request is attributed to it (and none is edge-cached).
        user_agent: Your app's product token, appended to the SDK's own.
        transport: An ``httpx`` transport, for tests and proxies. TLS
            verification is always on with the default transport, and the SDK
            has no option to turn it off.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        units: UnitsArg = "metric",
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        cache: Cache | bool = True,
        send_key_on_open_routes: bool = False,
        user_agent: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """Create a client; see the class docstring for the arguments."""
        self._core = Core(
            api_key=api_key,
            base_url=base_url,
            units=units,
            timeout=timeout,
            max_retries=max_retries,
            cache=cache,
            send_key_on_open_routes=send_key_on_open_routes,
            app_user_agent=user_agent,
        )
        self._http = httpx.AsyncClient(transport=transport, timeout=timeout, follow_redirects=False)
        self._sleep: Callable[[float], Awaitable[None]] = asyncio.sleep

    # -- lifecycle -----------------------------------------------------------------

    async def __aenter__(self) -> AsyncClient:  # noqa: PYI034 - Self needs Python 3.11
        """Enter the context: the client itself."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the client's connections."""
        await self.aclose()

    async def aclose(self) -> None:
        """Close the client's connections."""
        await self._http.aclose()

    def __repr__(self) -> str:
        """Describe the client without revealing the key."""
        return f"AsyncClient({self._core.describe()})"

    @property
    def rate_limit(self) -> RateLimit | None:
        """The rate-limit state of the last response, if it reported one."""
        return self._core.rate_limit

    @property
    def cache(self) -> Cache | None:
        """The ETag cache in use, or ``None`` when caching is disabled."""
        return self._core.cache

    # -- transport -------------------------------------------------------------------

    async def _run(self, call: Call[R]) -> R:
        prepared = self._core.prepare(call)
        fresh = self._core.fresh_from_cache(call, prepared)
        if fresh is not None:
            return fresh
        attempt = 0
        while True:
            attempt += 1
            try:
                response = await self._send(prepared)
            except httpx.TransportError as exc:
                retry = self._core.connection_retry(exc, attempt)
                if retry is None:
                    raise self._core.connection_error(exc) from exc
                await self._sleep(retry.delay)
                continue
            outcome = self._core.handle(call, prepared, response, attempt)
            if isinstance(outcome, Retry):
                await self._sleep(outcome.delay)
                continue
            return outcome

    async def _send(self, prepared: Prepared) -> RawResponse:
        url, headers = prepared.url, prepared.headers
        for hop in range(MAX_REDIRECTS + 1):
            request = self._http.build_request("GET", url, headers=headers)
            response = await self._http.send(request, stream=True)
            try:
                if self._core.is_redirect(response.status_code, response.headers) and (
                    hop < MAX_REDIRECTS
                ):
                    url, headers = self._core.redirect(
                        prepared, url, response.headers, response.status_code
                    )
                    continue
                buffer = BodyBuffer(response.headers.get("content-length"))
                async for chunk in response.aiter_bytes():
                    buffer.add(chunk)
                return RawResponse(response.status_code, response.headers, buffer.getvalue())
            finally:
                await response.aclose()
        raise AssertionError("unreachable")  # pragma: no cover

    # -- forecasts -------------------------------------------------------------------

    async def forecast(
        self,
        location: LocationArg,
        slug: str | None = None,
        *,
        prob: Sequence[Chance] | None = None,
        totals: Sequence[Total] | None = None,
        units: UnitsArg | None = None,
        max_hours: int | None = None,
        include_past: bool | None = None,
        models: bool | None = None,
        members: MembersArg | None = None,
        elevations: StrList | None = None,
        daily: bool | None = None,
        max_days: int | None = None,
        hourly: bool | None = None,
        run: dt.datetime | str | None = None,
        sources: StrList | None = None,
        exclude_sources: StrList | None = None,
        nowcast: bool | None = None,
        diagnostics: StrList | None = None,
        include: StrList | None = None,
        feels_like: StrList | None = None,
    ) -> ForecastResponse:
        """The forecast for a named location (``getLocationForecast``). Anonymous OK.

        Args:
            location: ``"or/mt-hood-meadows"``, a state code with ``slug``, or
                any object with ``state`` and ``slug`` (a search hit, a
                ``LocationRef``).
            slug: The location slug, when ``location`` is just the state.
            prob: Probability terms (:class:`~ensemble_weather.Chance`),
                answered in :attr:`ForecastResponse.probabilities` in this order.
            totals: Window totals (:class:`~ensemble_weather.Total`), answered
                in :attr:`ForecastResponse.window_totals` in this order.
            units: This request's unit system (default: the client's).
            max_hours: Hours of hourly series (6-360, default 24).
            include_past: Start the hourly series at the run's init.
            models: Per-model breakdowns (Pro).
            members: Individual member values: ``True``, or ``"plume"``
                for the plume view (columns in ``forecast.plume``).
            elevations: ``"all"`` or names of the location's extra elevations.
            daily: Include the daily summaries (default true).
            max_days: The number of daily rows (default: the tier's horizon).
            hourly: Include the hourly series (default true).
            run: A specific model init, for historical queries (Pro).
            sources: Observation sources the nowcast may use.
            exclude_sources: Observation sources the nowcast must not use.
            nowcast: Blend in the latest observations (default true).
            diagnostics: Opt-in diagnostics: ``provenance``.
            include: Opt-in variables: ``skin_temperature``, ``mslp``.
            feels_like: The feels-like index (``nws``, the default and only one).

        Raises:
            NotFoundError: The location does not exist.
            UsageError: An argument is invalid; nothing was sent.
        """
        call = self._core.location_forecast(
            location,
            slug,
            elevations,
            units=units,
            prob=prob,
            totals=totals,
            max_hours=max_hours,
            include_past=include_past,
            models=models,
            members=members,
            daily=daily,
            max_days=max_days,
            hourly=hourly,
            run=run,
            sources=sources,
            exclude_sources=exclude_sources,
            nowcast=nowcast,
            diagnostics=diagnostics,
            include=include,
            feels_like=feels_like,
        )
        return await self._run(call)

    async def get_point_forecast(
        self,
        lat: float,
        lon: float,
        *,
        elevation_m: float | None = None,
        prob: Sequence[Chance] | None = None,
        totals: Sequence[Total] | None = None,
        units: UnitsArg | None = None,
        max_hours: int | None = None,
        include_past: bool | None = None,
        models: bool | None = None,
        members: MembersArg | None = None,
        daily: bool | None = None,
        max_days: int | None = None,
        hourly: bool | None = None,
        run: dt.datetime | str | None = None,
        sources: StrList | None = None,
        exclude_sources: StrList | None = None,
        nowcast: bool | None = None,
        diagnostics: StrList | None = None,
        include: StrList | None = None,
        feels_like: StrList | None = None,
    ) -> ForecastResponse:
        """The forecast at coordinates (``getPointForecast``). Needs an API key.

        A Free key gets 1,000 of these per UTC calendar month, then
        ``429 MONTHLY_QUOTA_EXCEEDED`` until the month turns; a Pro key is
        unmetered. With no key the API answers ``PRO_REQUIRED``.

        ``elevation_m`` forecasts at that elevation instead of the terrain's.
        Coordinates are sent exactly as given. The other arguments are as for
        :meth:`forecast`.

        Raises:
            PermissionDeniedError: No key (``PRO_REQUIRED``), or a Pro-only
                option on a Free key.
            RateLimitError: ``MONTHLY_QUOTA_EXCEEDED``: the Free key's month
                is used up; ``retry_after`` is the seconds until it resets.
            OutsideCoverageError: The point is outside the forecast domain.
        """
        call = self._core.point_forecast(
            lat,
            lon,
            elevation_m,
            units=units,
            prob=prob,
            totals=totals,
            max_hours=max_hours,
            include_past=include_past,
            models=models,
            members=members,
            daily=daily,
            max_days=max_days,
            hourly=hourly,
            run=run,
            sources=sources,
            exclude_sources=exclude_sources,
            nowcast=nowcast,
            diagnostics=diagnostics,
            include=include,
            feels_like=feels_like,
        )
        return await self._run(call)

    # -- current conditions and alerts ------------------------------------------------

    async def current(
        self,
        location: LocationArg,
        slug: str | None = None,
        *,
        units: UnitsArg | None = None,
        sources: StrList | None = None,
        exclude_sources: StrList | None = None,
        include_nowcast_hours: bool = False,
    ) -> CurrentResponse:
        """Current conditions at a named location (``getCurrentConditions``)."""
        path = _location_path(location, slug) + "/current"
        return await self._run(
            self._core.current(
                path,
                Query(),
                operation="getCurrentConditions",
                units=units,
                sources=sources,
                exclude_sources=exclude_sources,
                include_nowcast_hours=include_nowcast_hours,
            )
        )

    async def get_point_current(
        self,
        lat: float,
        lon: float,
        *,
        elevation_m: float | None = None,
        units: UnitsArg | None = None,
        sources: StrList | None = None,
        exclude_sources: StrList | None = None,
        include_nowcast_hours: bool = False,
    ) -> CurrentResponse:
        """Current conditions at coordinates (``getCurrentByCoordinates``). Pro."""
        query = _coordinates(lat, lon)
        query.add("elevation_m", elevation_m)
        return await self._run(
            self._core.current(
                "/api/v1/current",
                query,
                operation="getCurrentByCoordinates",
                units=units,
                sources=sources,
                exclude_sources=exclude_sources,
                include_nowcast_hours=include_nowcast_hours,
            )
        )

    async def alerts(self, location: LocationArg, slug: str | None = None) -> AlertsResponse:
        """Active alerts at a named location (``getLocationAlerts``)."""
        path = _location_path(location, slug) + "/alerts"
        return await self._run(self._core.alerts(path, Query(), "getLocationAlerts"))

    async def get_point_alerts(self, lat: float, lon: float) -> AlertsResponse:
        """Active alerts at coordinates (``getAlertsByCoordinates``). Pro."""
        query = _coordinates(lat, lon)
        return await self._run(self._core.alerts("/api/v1/alerts", query, "getAlertsByCoordinates"))

    # -- places ----------------------------------------------------------------------

    async def nearby(
        self,
        location: LocationArg,
        slug: str | None = None,
        *,
        limit: int | None = None,
        radius_km: float | None = None,
        units: UnitsArg | None = None,
    ) -> NearbyLocationsResponse:
        """Locations near a named location (``getNearbyLocations``)."""
        return await self._run(
            self._core.nearby_location(
                location, slug, limit=limit, radius_km=radius_km, units=units
            )
        )

    async def get_point_nearby(
        self,
        lat: float,
        lon: float,
        *,
        limit: int | None = None,
        radius_km: float | None = None,
        units: UnitsArg | None = None,
    ) -> NearbyPointResponse:
        """Locations near coordinates (``getNearbyByCoordinates``)."""
        return await self._run(
            self._core.nearby_point(lat, lon, limit=limit, radius_km=radius_km, units=units)
        )

    async def search(
        self,
        q: str,
        *,
        state: str | None = None,
        county: str | None = None,
        location_type: LocationType | str | None = None,
        limit: int | None = None,
        sort: ExploreMetric | str | None = None,
        order: str | None = None,
        near: LatLon | None = None,
        radius_km: float | None = None,
        units: UnitsArg | None = None,
    ) -> SearchLocationsResponse:
        """Search locations by name (``searchLocations``). Sent without the key.

        Args:
            q: The query (at least 2 characters).
            state: Only this state.
            county: Only this county.
            location_type: Only this location type.
            limit: The number of hits (default 20).
            sort: ``"relevance"`` (default) or an
                :class:`~ensemble_weather.enums.ExploreMetric`; with a metric,
                each hit carries ``explore``.
            order: ``"desc"`` (default) or ``"asc"``, for a metric sort.
            near: ``(lat, lon)``: only hits within ``radius_km`` of it.
            radius_km: The radius around ``near`` (default 100).
            units: The units of ``explore`` values (default: the client's).
        """
        return await self._run(
            self._core.search(
                q,
                state=state,
                county=county,
                location_type=location_type,
                limit=limit,
                sort=sort,
                order=order,
                near=near,
                radius_km=radius_km,
                units=units,
            )
        )

    async def list_locations(
        self,
        state: str | None = None,
        *,
        location_type: LocationType | str | None = None,
        units: UnitsArg | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> LocationsResponse:
        """One page of locations, in one state or all (``getLocations`` / ``getAllLocations``).

        Pass the page's ``next_cursor`` back as ``cursor`` for the next page,
        or use :meth:`iter_locations`.
        """
        return await self._run(
            self._core.locations(
                state, location_type=location_type, units=units, limit=limit, cursor=cursor
            )
        )

    async def iter_locations(
        self,
        state: str | None = None,
        *,
        location_type: LocationType | str | None = None,
        units: UnitsArg | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[LocationSummary]:
        """Every location, fetching pages lazily as the iterator advances."""
        cursor: str | None = None
        while True:
            page = await self.list_locations(
                state, location_type=location_type, units=units, limit=limit, cursor=cursor
            )
            for item in page.items:
                yield item
            if not page.next_cursor:
                return
            cursor = page.next_cursor

    # -- catalog ---------------------------------------------------------------------

    async def list_catalog_locations(
        self,
        *,
        admin1: str | None = None,
        country: str | None = None,
        location_type: LocationType | str | None = None,
        template: TemplateVariant | str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> PublicCatalogLocationPage:
        """One page of the location catalog (``listCatalogLocations``)."""
        return await self._run(
            self._core.catalog_locations(
                admin1=admin1,
                country=country,
                location_type=location_type,
                template=template,
                limit=limit,
                cursor=cursor,
            )
        )

    async def iter_catalog_locations(
        self,
        *,
        admin1: str | None = None,
        country: str | None = None,
        location_type: LocationType | str | None = None,
        template: TemplateVariant | str | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[PublicCatalogLocation]:
        """Every catalog location, following ``next_cursor`` lazily."""
        cursor: str | None = None
        while True:
            page = await self.list_catalog_locations(
                admin1=admin1,
                country=country,
                location_type=location_type,
                template=template,
                limit=limit,
                cursor=cursor,
            )
            for item in page.items:
                yield item
            if not page.next_cursor:
                return
            cursor = page.next_cursor

    async def catalog_location(
        self, slug: str, *, include: StrList | None = None, locale: str | None = None
    ) -> PublicCatalogLocationDetail:
        """One catalog location (``getCatalogLocation``). Sent without the key."""
        return await self._run(self._core.catalog_location(slug, include=include, locale=locale))

    async def list_catalog_stations(
        self,
        *,
        admin1: str | None = None,
        country: str | None = None,
        network: StrList | None = None,
        capabilities: StrList | None = None,
        status: StationStatus | str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
    ) -> PublicCatalogStationPage:
        """One page of the station catalog (``listCatalogStations``).

        ``capabilities`` are all required (sent as one ``capability`` list).
        ``network`` and ``status`` take the snake_case names
        (:class:`~ensemble_weather.enums.StationNetwork`,
        :class:`~ensemble_weather.enums.StationStatus`).
        """
        return await self._run(
            self._core.catalog_stations(
                admin1=admin1,
                country=country,
                network=network,
                capabilities=capabilities,
                status=status,
                limit=limit,
                cursor=cursor,
            )
        )

    async def iter_catalog_stations(
        self,
        *,
        admin1: str | None = None,
        country: str | None = None,
        network: StrList | None = None,
        capabilities: StrList | None = None,
        status: StationStatus | str | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[PublicCatalogStation]:
        """Every catalog station, following ``next_cursor`` lazily."""
        cursor: str | None = None
        while True:
            page = await self.list_catalog_stations(
                admin1=admin1,
                country=country,
                network=network,
                capabilities=capabilities,
                status=status,
                limit=limit,
                cursor=cursor,
            )
            for item in page.items:
                yield item
            if not page.next_cursor:
                return
            cursor = page.next_cursor

    async def catalog_station(
        self, slug: str, *, include: StrList | None = None, locale: str | None = None
    ) -> PublicCatalogStationDetail:
        """One catalog station (``getCatalogStation``). Sent without the key."""
        return await self._run(self._core.catalog_station(slug, include=include, locale=locale))

    # -- explore, season, snow trend and snowpack -------------------------------------

    async def explore(
        self,
        metric: ExploreMetric | str,
        *,
        order: str | None = None,
        location_type: LocationType | str | None = None,
        state: str | None = None,
        near: LatLon | None = None,
        radius_km: float | None = None,
        elevation_min: float | None = None,
        elevation_max: float | None = None,
        points: str | None = None,
        limit: int | None = None,
        cursor: str | None = None,
        units: UnitsArg | None = None,
    ) -> ExploreResponse:
        """One page of places ranked by a metric (``explore``).

        Args:
            metric: What to rank by (:class:`~ensemble_weather.enums.ExploreMetric`),
                for example ``"snow_5d"`` or ``"base_depth"``.
            order: ``"desc"`` (default, the most first) or ``"asc"``.
            location_type: Only places of this type.
            state: Only places in this state (code or name).
            near: ``(lat, lon)``: only places within ``radius_km`` of it.
            radius_km: The radius around ``near`` (default 100, at most 1000).
            elevation_min: The lowest point elevation, in the response's height unit.
            elevation_max: The highest point elevation, in the response's height unit.
            points: ``"primary"`` (default, each place's own point) or ``"all"``
                (each named elevation too).
            limit: Rows per page (1-100, default 25).
            cursor: A previous page's ``next_cursor``; or use :meth:`iter_explore`.
            units: This request's unit system (default: the client's).
        """
        return await self._run(
            self._core.explore(
                metric,
                order=order,
                location_type=location_type,
                state=state,
                near=near,
                radius_km=radius_km,
                elevation_min=elevation_min,
                elevation_max=elevation_max,
                points=points,
                limit=limit,
                cursor=cursor,
                units=units,
            )
        )

    async def iter_explore(
        self,
        metric: ExploreMetric | str,
        *,
        order: str | None = None,
        location_type: LocationType | str | None = None,
        state: str | None = None,
        near: LatLon | None = None,
        radius_km: float | None = None,
        elevation_min: float | None = None,
        elevation_max: float | None = None,
        points: str | None = None,
        limit: int | None = None,
        units: UnitsArg | None = None,
    ) -> AsyncIterator[ExploreItem]:
        """Every ranked place, following ``next_cursor`` lazily (see :meth:`explore`)."""
        cursor: str | None = None
        while True:
            page = await self.explore(
                metric,
                order=order,
                location_type=location_type,
                state=state,
                near=near,
                radius_km=radius_km,
                elevation_min=elevation_min,
                elevation_max=elevation_max,
                points=points,
                limit=limit,
                cursor=cursor,
                units=units,
            )
            for item in page.items:
                yield item
            if not page.next_cursor:
                return
            cursor = page.next_cursor

    async def season(
        self,
        location: LocationArg,
        slug: str | None = None,
        *,
        water_year: int | None = None,
        include_daily: bool = False,
        units: UnitsArg | None = None,
    ) -> SeasonResponse:
        """Observed season-to-date precipitation and snowfall (``getLocationSeason``).

        Args:
            location: ``"or/mt-hood-meadows"``, a state code with ``slug``, or
                any object with ``state`` and ``slug``.
            slug: The location slug, when ``location`` is just the state.
            water_year: The water year (October to September) named by the
                year it ends in; default: the current one.
            include_daily: Also return the day-by-day record (``daily``).
            units: This request's unit system (default: the client's).
        """
        return await self._run(
            self._core.season(
                location, slug, water_year=water_year, include_daily=include_daily, units=units
            )
        )

    async def snow_trend(
        self,
        location: LocationArg,
        slug: str | None = None,
        *,
        elevation: str | None = None,
        units: UnitsArg | None = None,
    ) -> SnowTrendResponse:
        """Each recent run's daily snowfall, as a grid (``getLocationSnowTrend``). Plus or Pro.

        Read down a column to see a storm firm up or fade as the runs come in.
        With a Pro key the body also carries one grid per model. Anonymous and
        Free callers get :class:`~ensemble_weather.PermissionDeniedError`
        (``PLUS_REQUIRED``).

        Args:
            location: The location (see :meth:`forecast`).
            slug: The location slug, when ``location`` is just the state.
            elevation: One of the location's named elevations (default: its primary).
            units: This request's unit system (default: the client's).
        """
        return await self._run(
            self._core.snow_trend(location, slug, elevation=elevation, units=units)
        )

    async def snowpack(
        self, location: LocationArg, slug: str | None = None, *, units: UnitsArg | None = None
    ) -> SnowpackResponse:
        """The snowpack forecast of a location's spots (``getLocationSnowpack``, beta)."""
        return await self._run(self._core.snowpack(location, slug, units=units))

    async def snowpack_plume(
        self, location: LocationArg, slug: str | None = None, *, units: UnitsArg | None = None
    ) -> SnowpackPlumeResponse:
        """The snow-depth plume of a location (``getLocationSnowpackPlume``, beta)."""
        return await self._run(self._core.snowpack_plume(location, slug, units=units))

    # -- map layers and the blend's composition ----------------------------------------

    async def alert_outlines(
        self,
        *,
        classes: Sequence[AlertClass | str] | None = None,
        bbox: BBox | None = None,
    ) -> AlertOutlineCollection:
        """The active winter and wind alerts' outlines, as GeoJSON (``getAlertOutlines``).

        Args:
            classes: Only these classes (``"winter"``, ``"wind"``); default: every class.
            bbox: ``(west, south, east, north)``: only alerts whose bounding box
                touches it. Features are served whole, not clipped.
        """
        return await self._run(self._core.alert_outlines(classes=classes, bbox=bbox))

    async def avalanche_zones(self) -> AvalancheZoneCollection:
        """Every avalanche center's forecast zones with today's rating (``getAvalancheZones``)."""
        return await self._run(self._core.avalanche_zones())

    async def composition(self) -> CompositionResponse:
        """The blend's served models and members (``getComposition``). Sent without the key."""
        return await self._run(self._core.composition())

    # -- runs and attribution ---------------------------------------------------------

    async def runs(self, *, limit: int | None = None, cursor: str | None = None) -> RunsResponse:
        """The served model run and recent runs (``getAvailableRuns``).

        Pass the page's ``next_cursor`` back as ``cursor`` for the next page.
        """
        return await self._run(self._core.runs(limit=limit, cursor=cursor))

    async def attribution(self) -> AttributionRegistry:
        """Every data provider and its licence (``getAttribution``). Sent without the key."""
        return await self._run(self._core.attribution())
