"""Wave mode and pulse type selects (wavemaker masters/independents only)."""
from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import JebaoEntity

WAVE_MODES = ["classic", "sine", "random", "constant"]
# App: PulseTide false = "Pulse", true = "Cross-flow"; only offered in Classic.
PULSE_TYPES = ["pulse", "cross_flow"]


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c = entry.runtime_data
    if c.client.schema.model.endswith("pump"):
        return
    async_add_entities([JebaoWaveMode(c, entry, "wave_mode"), JebaoPulseType(c, entry, "pulse_type")])


class _MasterOnly(JebaoEntity, SelectEntity):
    @property
    def available(self) -> bool:
        return super().available and self.data.get("Linkage") != "slave"


class JebaoWaveMode(_MasterOnly):
    _attr_options = WAVE_MODES
    _attr_icon = "mdi:waves"
    _requires = ("Mode",)

    @property
    def current_option(self) -> str | None:
        v = self.data.get("Mode")
        return v if v in WAVE_MODES else None

    async def async_select_option(self, option: str) -> None:
        await self._write(self._schedule_off_first() + [{"Mode": option}], {"Mode": option})


class JebaoPulseType(_MasterOnly):
    _attr_options = PULSE_TYPES
    _attr_icon = "mdi:pulse"
    _requires = ("PulseTide", "Mode")

    @property
    def available(self) -> bool:
        return super().available and self.data.get("Mode") == "classic"

    @property
    def current_option(self) -> str | None:
        return PULSE_TYPES[1] if self.data.get("PulseTide") else PULSE_TYPES[0]

    async def async_select_option(self, option: str) -> None:
        v = option == "cross_flow"
        await self._write(self._schedule_off_first() + [{"PulseTide": v}], {"PulseTide": v})
