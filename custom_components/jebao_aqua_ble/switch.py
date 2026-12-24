"""Power, feeding and Bluetooth pause switches for Jebao pumps and wavemakers."""
from __future__ import annotations

from datetime import time
from typing import Any

import voluptuous as vol

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, entity_platform
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import JebaoEntity
from .protocol import (
    MAX_FREQUENCY,
    MAX_LEVEL,
    MIN_FREQUENCY,
    MIN_LEVEL,
    Block,
    ProtocolError,
    active_block,
    active_faults,
    clock_values,
    decode_program,
    normalise_program,
    program_values,
    start_program_writes,
)

SERVICE_SET_SCHEDULE = "set_schedule"
_BLOCK = vol.Schema(
    {
        vol.Required("start"): cv.time,
        vol.Required("end"): cv.time,
        vol.Required("mode"): cv.string,
        vol.Optional("level", default=MAX_LEVEL): vol.All(
            vol.Coerce(int), vol.Range(MIN_LEVEL, MAX_LEVEL)
        ),
        vol.Optional("frequency", default=MAX_FREQUENCY): vol.All(
            vol.Coerce(int), vol.Range(MIN_FREQUENCY, MAX_FREQUENCY)
        ),
        vol.Optional("pulse_type", default="pulse"): vol.In(["pulse", "cross_flow"]),
    }
)

_ATTRS = ("Motor_Speed", "Mode", "Flow", "Frequency", "Linkage", "TimerON", "FeedSwitch")


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    c = entry.runtime_data
    async_add_entities(
        [
            JebaoPowerSwitch(c, entry, "power"),
            JebaoFeedSwitch(c, entry, "feeding"),
            JebaoPauseSwitch(c, entry, "pause_bluetooth"),
            JebaoProgramSwitch(c, entry, "program"),
        ]
    )
    entity_platform.async_get_current_platform().async_register_entity_service(
        SERVICE_SET_SCHEDULE,
        {
            vol.Required("blocks"): vol.All(cv.ensure_list, vol.Length(min=1), [_BLOCK]),
            vol.Optional("start_program"): cv.boolean,
        },
        "async_set_schedule",
    )


class JebaoPowerSwitch(JebaoEntity, SwitchEntity):
    _requires = ("SwitchON",)

    @property
    def is_on(self) -> bool | None:
        return self.data.get("SwitchON")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {k.lower(): self.data[k] for k in _ATTRS if k in self.data}
        attrs["faults"] = active_faults(self.data)
        if self.coordinator.last_ok:
            attrs["last_verified"] = self.coordinator.last_ok.isoformat()
        if self.coordinator.last_error:
            attrs["last_error"] = self.coordinator.last_error
        return attrs

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._write([{"SwitchON": True}], {"SwitchON": True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write([{"SwitchON": False}], {"SwitchON": False})


class JebaoFeedSwitch(JebaoEntity, SwitchEntity):
    """Device feed pause: stops for FeedTime minutes, then resumes by itself."""

    _requires = ("FeedSwitch", "FeedTime")

    @property
    def available(self) -> bool:
        # Verified live: a linked slave ACKs FeedSwitch but keeps it off; it
        # follows its master's pause instead.
        return super().available and self.data.get("Linkage") != "slave"

    @property
    def is_on(self) -> bool | None:
        return self.data.get("FeedSwitch")

    @property
    def icon(self) -> str:
        return "mdi:shaker" if self.is_on else "mdi:shaker-outline"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        ends = self.coordinator.feed_ends
        return {
            "duration_min": self.data.get("FeedTime"),
            "ends": ends.isoformat() if ends else None,
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        # As the app does: program off, then FeedSwitch with the stored duration.
        duration = int(self.data.get("FeedTime") or 1)
        await self._write(
            self._schedule_off_first() + [{"FeedSwitch": True, "FeedTime": duration}],
            {"FeedSwitch": True},
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write([{"FeedSwitch": False}], {"FeedSwitch": False})


class JebaoPauseSwitch(JebaoEntity, SwitchEntity):
    """Stop polling for a while so the Jebao app can connect."""

    @property
    def available(self) -> bool:
        return True  # needs no device data

    @property
    def is_on(self) -> bool:
        return self.coordinator.paused

    @property
    def icon(self) -> str:
        return "mdi:bluetooth-off" if self.is_on else "mdi:bluetooth"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        until = self.coordinator.paused_until
        return {"resumes": until.isoformat() if until else None}

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.coordinator.pause()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.coordinator.resume()


def _minutes(value: time) -> int:
    return value.hour * 60 + value.minute


class JebaoProgramSwitch(JebaoEntity, SwitchEntity):
    """The controller's own 24-hour program; it runs without Home Assistant."""

    _attr_icon = "mdi:calendar-clock"
    _requires = ("TimerON", "AutoTime00")
    _unrecorded_attributes = frozenset({"blocks"})

    @property
    def available(self) -> bool:
        # A linked slave follows its master's program.
        return super().available and self.data.get("Linkage") != "slave"

    @property
    def is_on(self) -> bool | None:
        return self.data.get("TimerON")

    @property
    def _blocks(self) -> list[Block]:
        return decode_program(self.coordinator.client.schema, self.data) or []

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"blocks": [b.as_dict() for b in self._blocks]}

    def _start(self, blocks: list[Block]) -> list[dict[str, Any]]:
        now = dt_util.now()
        # The program follows the controller's clock, so set that first.
        clock = clock_values(now.year, now.month, now.day, now.hour, now.minute, now.second)
        block = active_block(blocks, now.hour * 60 + now.minute)
        return [clock, *start_program_writes(self.coordinator.client.schema, block)]

    async def async_turn_on(self, **kwargs: Any) -> None:
        if not (blocks := self._blocks):
            raise ServiceValidationError(f"{self.entity_id}: no schedule is stored yet")
        await self._write(self._start(blocks), {"TimerON": True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._write([{"TimerON": False}], {"TimerON": False})

    async def async_set_schedule(
        self, blocks: list[dict[str, Any]], start_program: bool | None = None
    ) -> None:
        """Replace the stored schedule; by default the program stays on or off."""
        schema = self.coordinator.client.schema
        try:
            program = normalise_program(
                schema,
                [
                    Block(
                        _minutes(b["start"]),
                        _minutes(b["end"]),
                        b["mode"],
                        b["level"],
                        b["frequency"],
                        b["pulse_type"] == "cross_flow",
                    )
                    for b in blocks
                ],
            )
        except ProtocolError as err:
            raise ServiceValidationError(f"{self.entity_id}: {err}") from err
        values = program_values(schema, program)
        run = bool(self.is_on) if start_program is None else start_program
        writes: list[dict[str, Any]] = [values]
        if run:
            writes += self._start(program)
        elif self.is_on:
            writes.append({"TimerON": False})
        await self._write(writes, {k: v.hex() for k, v in values.items()} | {"TimerON": run})
