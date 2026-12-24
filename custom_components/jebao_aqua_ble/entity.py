"""Shared entity base for Jebao Aqua BLE."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .client import JebaoError
from .const import CONF_MODEL, DOMAIN
from .coordinator import JebaoCoordinator


class JebaoEntity(CoordinatorEntity[JebaoCoordinator]):
    _attr_has_entity_name = True
    # Attributes this entity needs in the status; unavailable without them.
    _requires: tuple[str, ...] = ()

    def __init__(self, coordinator: JebaoCoordinator, entry: ConfigEntry, key: str) -> None:
        super().__init__(coordinator)
        address = entry.data[CONF_ADDRESS].upper()
        self.model: str = entry.data[CONF_MODEL]
        self._attr_translation_key = key
        self._attr_unique_id = f"{address}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, address)},
            connections={(CONNECTION_BLUETOOTH, address)},
            name=entry.data.get(CONF_NAME, entry.title),
            manufacturer="Jebao",
            model=coordinator.client.schema.model,
            model_id=self.model,
        )

    @property
    def data(self) -> dict[str, Any]:
        return self.coordinator.data or {}

    @property
    def available(self) -> bool:
        return (
            super().available
            and bool(self.coordinator.data)
            and all(k in self.data for k in self._requires)
        )

    async def _write(
        self, writes: list[dict[str, Any]], expect: dict[str, Any] | None = None
    ) -> None:
        try:
            status = await self.coordinator.client.async_write(writes, expect)
        except JebaoError as err:
            raise HomeAssistantError(f"{self.entity_id}: {err}") from err
        self.coordinator.publish(status)

    def _schedule_off_first(self) -> list[dict[str, Any]]:
        """The app turns the program (TimerON) off before any manual change."""
        return [{"TimerON": False}] if self.data.get("TimerON") else []
