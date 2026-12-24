"""Speed / flow / frequency / feed-duration numbers."""
from __future__ import annotations

from dataclasses import dataclass

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import JebaoEntity


@dataclass(frozen=True)
class _Spec:
    key: str
    attr: str
    lo: int
    hi: int
    unit: str | None
    icon: str
    master_only: bool = False
    modes: tuple[str, ...] | None = None  # wave modes where the value applies
    category: EntityCategory | None = None


# Ranges follow the official app's sliders (not the wider schema limits).
PUMP = (
    _Spec("speed", "Motor_Speed", 30, 100, PERCENTAGE, "mdi:speedometer"),
    _Spec("feed_duration", "FeedTime", 1, 60, UnitOfTime.MINUTES, "mdi:timer-outline",
          category=EntityCategory.CONFIG),
)
WAVEMAKER = (
    _Spec("flow", "Flow", 30, 100, PERCENTAGE, "mdi:waves"),
    _Spec("frequency", "Frequency", 5, 100, None, "mdi:sine-wave", master_only=True,
          modes=("classic", "sine")),
    _Spec("feed_duration", "FeedTime", 1, 60, UnitOfTime.MINUTES, "mdi:timer-outline",
          master_only=True, category=EntityCategory.CONFIG),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c = entry.runtime_data
    specs = PUMP if c.client.schema.model.endswith("pump") else WAVEMAKER
    async_add_entities(JebaoNumber(c, entry, s) for s in specs)


class JebaoNumber(JebaoEntity, NumberEntity):
    _attr_mode = NumberMode.SLIDER
    _attr_native_step = 1

    def __init__(self, coordinator, entry, spec: _Spec) -> None:
        super().__init__(coordinator, entry, spec.key)
        self.spec = spec
        self._requires = (spec.attr,)
        self._attr_native_min_value = spec.lo
        self._attr_native_max_value = spec.hi
        self._attr_native_unit_of_measurement = spec.unit
        self._attr_icon = spec.icon
        self._attr_entity_category = spec.category
        if spec.category:
            self._attr_mode = NumberMode.BOX

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        if self.spec.master_only and self.data.get("Linkage") == "slave":
            return False
        return self.spec.modes is None or self.data.get("Mode") in self.spec.modes

    @property
    def native_value(self) -> int | None:
        return self.data.get(self.spec.attr)

    async def async_set_native_value(self, value: float) -> None:
        v = max(self.spec.lo, min(self.spec.hi, int(round(value))))
        writes = [{self.spec.attr: v}]
        if self.spec.key != "feed_duration":
            writes = self._schedule_off_first() + writes
        await self._write(writes, {self.spec.attr: v})
