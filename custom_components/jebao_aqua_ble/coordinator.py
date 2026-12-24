"""Polling coordinator for one Jebao BLE controller."""
from __future__ import annotations

from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .client import JebaoBleClient, JebaoError
from .const import DOMAIN, PAUSE_DURATION, STALE_AFTER, UPDATE_INTERVAL

_LOGGER = logging.getLogger(__name__)


class JebaoCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, client: JebaoBleClient, name: str) -> None:
        super().__init__(
            hass, _LOGGER, name=f"{DOMAIN} {name}", update_interval=UPDATE_INTERVAL
        )
        self.client = client
        self.last_ok: datetime | None = None
        self.last_error: str | None = None
        # The device reports no remaining feed time: remember when FeedSwitch
        # was first seen on, and re-read just after the expected end.
        self.feed_started: datetime | None = None
        self._feed_refresh: CALLBACK_TYPE | None = None
        # While paused no scheduled connection is made; commands still connect.
        self.paused_until: datetime | None = None
        self._resumed_at: datetime | None = None
        self._pause_timer: CALLBACK_TYPE | None = None
        self._read_while_paused = False

    @property
    def feed_ends(self) -> datetime | None:
        data = self.data or {}
        if not data.get("FeedSwitch") or self.feed_started is None:
            return None
        return self.feed_started + timedelta(minutes=int(data.get("FeedTime") or 1))

    @property
    def paused(self) -> bool:
        return self.paused_until is not None

    @callback
    def pause(self) -> None:
        """Stop scheduled connections; polling resumes by itself."""
        self._cancel_pause_timer()
        self.paused_until = dt_util.utcnow() + PAUSE_DURATION

        @callback
        def _expire(_now: datetime) -> None:
            self._pause_timer = None
            self.resume()

        self._pause_timer = async_call_later(self.hass, PAUSE_DURATION, _expire)
        self.async_update_listeners()

    @callback
    def resume(self) -> None:
        self._cancel_pause_timer()
        if self.paused_until is None:
            return
        self.paused_until = None
        self._resumed_at = dt_util.utcnow()
        self.async_update_listeners()
        self.hass.async_create_task(self.async_request_refresh())

    def _cancel_pause_timer(self) -> None:
        if self._pause_timer:
            self._pause_timer()
            self._pause_timer = None

    def _keep_last_state(self) -> bool:
        """Whether a failed read may keep showing the last verified state."""
        if not self.data or not self.last_ok or not self.last_update_success:
            return False
        if self.paused:
            return True
        # The last read is old after a pause: count the grace from the resume.
        since = max(self.last_ok, self._resumed_at or self.last_ok)
        return dt_util.utcnow() - since < STALE_AFTER

    async def _async_update_data(self) -> dict[str, Any]:
        forced, self._read_while_paused = self._read_while_paused, False
        if self.paused and not forced:
            if self.data and self.last_update_success:
                return self.data
            raise UpdateFailed(self.last_error or "Bluetooth paused")
        try:
            data = await self.client.async_read_status()
        except JebaoError as err:
            self.last_error = str(err)
            if self._keep_last_state():
                _LOGGER.debug("Keeping last state after transient error: %s", err)
                return self.data
            raise UpdateFailed(str(err)) from err
        self._observe(data)
        return data

    @callback
    def publish(self, data: dict[str, Any]) -> None:
        """Publish a verified write read-back without a redundant refresh."""
        self._observe(data)
        self.async_set_updated_data(data)

    @callback
    def _observe(self, data: dict[str, Any]) -> None:
        self.last_ok = dt_util.utcnow()
        self.last_error = None
        feeding = bool(data.get("FeedSwitch"))
        if feeding and self.feed_started is None:
            self.feed_started = dt_util.utcnow()
            self._schedule_feed_refresh(int(data.get("FeedTime") or 1) * 60 + 10)
        elif not feeding:
            self.feed_started = None
            self._cancel_feed_refresh()

    def _schedule_feed_refresh(self, delay: float) -> None:
        self._cancel_feed_refresh()

        @callback
        def _fire(_now: datetime) -> None:
            self._feed_refresh = None
            # Read even when paused: the skimmer waits for the feed to end.
            self._read_while_paused = True
            self.hass.async_create_task(self.async_request_refresh())

        self._feed_refresh = async_call_later(self.hass, delay, _fire)

    def _cancel_feed_refresh(self) -> None:
        if self._feed_refresh:
            self._feed_refresh()
            self._feed_refresh = None

    async def async_shutdown(self) -> None:
        self._cancel_feed_refresh()
        self._cancel_pause_timer()
        await super().async_shutdown()
