"""Sync device clock (same frame as the app's sendLocalTime)."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import JebaoEntity
from .protocol import clock_values


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities([JebaoSyncClock(entry.runtime_data, entry, "sync_clock")])


class JebaoSyncClock(JebaoEntity, ButtonEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:clock-check-outline"

    async def async_press(self) -> None:
        now = dt_util.now()
        vals = clock_values(now.year, now.month, now.day, now.hour, now.minute, now.second)
        await self._write([vals], {"YMDData": vals["YMDData"].hex()})
