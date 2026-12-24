"""Config flow for Jebao Aqua BLE."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_ADDRESS, CONF_NAME

from .const import CONF_MODEL, DOMAIN, MODELS
from .protocol import PRODUCT_PUMP, PRODUCT_WAVEMAKER, parse_advertisement

_KEY_MODEL = {PRODUCT_PUMP: "pump", PRODUCT_WAVEMAKER: "wavemaker"}


def _guess_model(info: BluetoothServiceInfoBleak) -> str | None:
    return _KEY_MODEL.get(parse_advertisement(info.manufacturer_data).get("product_key"))


def _is_gagent(info: BluetoothServiceInfoBleak) -> bool:
    return (info.name or "").startswith("XPG-GAgent")


class JebaoAquaBleConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._discovery: BluetoothServiceInfoBleak | None = None

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        await self.async_set_unique_id(discovery_info.address.upper())
        self._abort_if_unique_id_configured()
        self._discovery = discovery_info
        self.context["title_placeholders"] = {"name": discovery_info.name or discovery_info.address}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._discovery is not None
        if user_input is not None:
            return self._create(self._discovery.address, user_input)
        guess = _guess_model(self._discovery) or "pump"
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=self._discovery.name or "Jebao"): str,
                    vol.Required(CONF_MODEL, default=guess): vol.In(MODELS),
                }
            ),
            description_placeholders={"address": self._discovery.address},
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper()
            if len(address.split(":")) != 6:
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                return self._create(address, user_input)
        configured = self._async_current_ids(include_ignore=False)
        found = {
            i.address.upper(): f"{i.name} ({i.address}) {_guess_model(i) or ''}".strip()
            for i in bluetooth.async_discovered_service_info(self.hass, connectable=True)
            if _is_gagent(i) and i.address.upper() not in configured
        }
        address_field: Any = vol.In(found) if found else str
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): address_field,
                    vol.Required(CONF_NAME, default="Jebao"): str,
                    vol.Required(CONF_MODEL, default="pump"): vol.In(MODELS),
                }
            ),
            errors=errors,
        )

    def _create(self, address: str, user_input: dict[str, Any]) -> ConfigFlowResult:
        return self.async_create_entry(
            title=user_input[CONF_NAME],
            data={
                CONF_ADDRESS: address.upper(),
                CONF_NAME: user_input[CONF_NAME],
                CONF_MODEL: user_input[CONF_MODEL],
            },
        )
