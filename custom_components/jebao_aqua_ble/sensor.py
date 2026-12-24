"""Feeding end, linkage and device clock sensors."""
from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import JebaoEntity
from .protocol import decode_clock


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c = entry.runtime_data
    entities: list[SensorEntity] = [
        JebaoFeedEnds(c, entry, "feeding_ends"),
        JebaoClockOffset(c, entry, "clock_offset"),
    ]
    if not c.client.schema.model.endswith("pump"):
        entities.append(JebaoLinkage(c, entry, "linkage"))
    async_add_entities(entities)


class JebaoFeedEnds(JebaoEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:timer-sand"
    _requires = ("FeedSwitch",)

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.feed_ends


class JebaoLinkage(JebaoEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["independent", "master", "slave"]
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:link-variant"
    _requires = ("Linkage",)

    @property
    def native_value(self) -> str | None:
        v = self.data.get("Linkage")
        return v if v in self._attr_options else None


class JebaoClockOffset(JebaoEntity, SensorEntity):
    """Device clock minus HA local time at the last verified read (programs use it)."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.SECONDS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = True
    _attr_icon = "mdi:clock-alert-outline"
    _requires = ("YMDData", "HMSData")

    @property
    def native_value(self) -> int | None:
        parts = decode_clock(self.data)
        ref = self.coordinator.last_ok
        if not parts or ref is None:
            return None
        try:
            device = datetime(*parts, tzinfo=dt_util.get_default_time_zone())
        except ValueError:
            return None
        return int((device - ref).total_seconds())
