"""Pause Bluetooth behaviour, run against a real Home Assistant core."""
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.jebao_aqua_ble.client import JebaoError

READ = "custom_components.jebao_aqua_ble.client.JebaoBleClient.async_read_status"
WRITE = "custom_components.jebao_aqua_ble.client.JebaoBleClient.async_write"
DATA = {"SwitchON": True, "FeedSwitch": False, "FeedTime": 20, "Motor_Speed": 100}
PAUSE, POWER = "switch.jebao_pump_pause_bluetooth", "switch.jebao_pump_power"


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    yield


@pytest.fixture
async def pump(hass, freezer):
    hass.config.components.update({"bluetooth", "bluetooth_adapters"})
    entry = MockConfigEntry(
        domain="jebao_aqua_ble", title="Jebao Pump",
        data={"address": "AA:BB:CC:DD:EE:FF", "name": "Jebao Pump", "model": "pump"},
    )
    entry.add_to_hass(hass)
    with patch(READ, AsyncMock(return_value=dict(DATA))) as read, patch(
        "homeassistant.setup.async_process_deps_reqs", AsyncMock()
    ), patch("homeassistant.config_entries.async_process_deps_reqs", AsyncMock(), create=True):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)

        async def advance(seconds):
            for _ in range(int(seconds // 30)):
                freezer.tick(timedelta(seconds=30))
                async_fire_time_changed(hass, dt_util.utcnow())
                await hass.async_block_till_done(wait_background_tasks=True)

        yield entry, read, advance
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def call(hass, service, entity):
    await hass.services.async_call("switch", service, {"entity_id": entity}, blocking=True)
    await hass.async_block_till_done()


async def test_pause_stops_polls_then_resumes(hass, pump):
    _, read, advance = pump
    await advance(180)
    assert read.await_count >= 3
    await call(hass, "turn_on", PAUSE)
    assert hass.states.get(PAUSE).attributes["resumes"]
    n = read.await_count
    await advance(29 * 60)
    assert read.await_count == n
    assert hass.states.get(POWER).state == "on"
    await advance(120)
    assert hass.states.get(PAUSE).state == "off"
    assert read.await_count > n


async def test_manual_resume_reads_at_once(hass, pump):
    _, read, advance = pump
    await call(hass, "turn_on", PAUSE)
    await advance(600)
    n = read.await_count
    await call(hass, "turn_off", PAUSE)
    await advance(30)
    assert read.await_count > n


async def test_commands_work_while_paused(hass, pump):
    await call(hass, "turn_on", PAUSE)
    with patch(WRITE, AsyncMock(return_value=DATA | {"SwitchON": False})) as write:
        await call(hass, "turn_off", POWER)
    write.assert_awaited_once()
    assert hass.states.get(POWER).state == "off"
    assert hass.states.get(PAUSE).state == "on"


async def test_feed_end_is_read_while_paused(hass, pump):
    _, read, advance = pump
    with patch(WRITE, AsyncMock(return_value=DATA | {"FeedSwitch": True})):
        await call(hass, "turn_on", "switch.jebao_pump_feeding")
    await call(hass, "turn_on", PAUSE)
    n = read.await_count
    await advance(21 * 60)
    assert read.await_count == n + 1
    assert hass.states.get("switch.jebao_pump_feeding").state == "off"
    assert hass.states.get(PAUSE).state == "on"


async def test_grace_after_resume_then_unavailable(hass, pump):
    _, read, advance = pump
    await call(hass, "turn_on", PAUSE)
    await advance(20 * 60)
    read.side_effect = JebaoError("busy")
    await call(hass, "turn_off", PAUSE)
    await advance(120)
    assert hass.states.get(POWER).state == "on"
    await advance(360)
    assert hass.states.get(POWER).state == "unavailable"


async def test_pause_does_not_revive_lost_device(hass, pump):
    _, read, advance = pump
    read.side_effect = JebaoError("gone")
    await advance(480)
    assert hass.states.get(POWER).state == "unavailable"
    await call(hass, "turn_on", PAUSE)
    await advance(180)
    assert hass.states.get(POWER).state == "unavailable"
    assert hass.states.get(PAUSE).state == "on"


async def test_unload_while_paused(hass, pump):
    entry, read, advance = pump
    await call(hass, "turn_on", PAUSE)
    n = read.await_count
    assert await hass.config_entries.async_unload(entry.entry_id)
    await advance(35 * 60)
    assert read.await_count == n
