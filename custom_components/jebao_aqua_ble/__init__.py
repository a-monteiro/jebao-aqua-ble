"""Jebao Aqua BLE (Gizwits) local integration."""
from __future__ import annotations

import asyncio

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, CONF_NAME, Platform
from homeassistant.core import HomeAssistant

from .client import JebaoBleClient
from .const import CONF_MODEL, DOMAIN
from .coordinator import JebaoCoordinator
from .protocol import MODEL_SCHEMAS

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    domain_data = hass.data.setdefault(DOMAIN, {})
    lock = domain_data.setdefault("lock", asyncio.Lock())
    client = JebaoBleClient(
        hass, entry.data[CONF_ADDRESS], MODEL_SCHEMAS[entry.data[CONF_MODEL]], lock
    )
    coordinator = JebaoCoordinator(hass, client, entry.data.get(CONF_NAME, entry.title))
    # Do not block startup on a weak BLE link; entities go unavailable until
    # the first successful poll.
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_create_background_task(
        hass, coordinator.async_refresh(), f"{DOMAIN} first refresh"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        await entry.runtime_data.async_shutdown()
    return ok
