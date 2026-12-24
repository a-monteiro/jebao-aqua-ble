"""24-hour program encoding, validation and the set_schedule action."""
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("pytest_homeassistant_custom_component")
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.jebao_aqua_ble import protocol as p

W, P, B = p.WAVEMAKER_SCHEMA, p.PUMP_SCHEMA, p.Block
CLIENT = "custom_components.jebao_aqua_ble.client.JebaoBleClient."


def hexed(values):
    return {k: v.hex() for k, v in values.items()}


def test_captured_factory_program_decodes():
    v = {"AutoTime00": "000000000164"} | {f"AutoTime{i:02d}": "ee" * 6 for i in range(1, 48)}
    assert p.decode_program(P, v) == [B(0, 1440, "auto", 100)]


def test_round_trip_and_wire_layout():
    blocks = p.normalise_program(
        W, [B(1320, 480, "constant", 50), B(480, 1320, "classic", 85, 40, True)]
    )
    v = p.program_values(W, blocks)
    assert len(v) == 48
    assert [v[f"AutoTime{i:02d}"].hex() for i in range(4)] == [
        "0000080004320000", "0800160001552801", "1600180004320000", "ee" * 8,
    ]
    assert p.decode_program(W, hexed(v)) == blocks
    frame = p.FrameReassembler().feed(p.write_request(W, 7, v))[0]
    assert p.parse_business(W, frame).values == hexed(v)


@pytest.mark.parametrize(
    ("blocks", "message"),
    [
        ([B(0, 600, "auto", 80)], "nothing set from 10:00 to 00:00"),
        ([B(60, 0, "auto", 80)], "nothing set from 00:00 to 01:00"),
        ([B(0, 600, "auto", 80), B(660, 0, "auto", 80)], "nothing set from 10:00 to 11:00"),
        ([B(0, 0, "auto", 80), B(60, 120, "auto", 90)], "overlap"),
        ([B(60, 60, "auto", 80)], "no length"),
        ([B(0, 0, "auto", 10)], "level must be"),
        ([B(0, 0, "random", 80)], "unsupported"),
        ([B(0, 0, "feed", 10)], "unsupported"),
        ([B(i * 20, i * 20 + 20, "auto", 50) for i in range(72)], "at most 48"),
    ],
)
def test_bad_programs_are_refused(blocks, message):
    with pytest.raises(p.ProtocolError, match=message):
        p.normalise_program(P, blocks)


def test_explicit_stop_is_allowed():
    out = p.normalise_program(P, [B(0, 600, "stop", 80), B(600, 0, "auto", 80)])
    assert out[0] == B(0, 600, "stop")


def test_active_block_across_midnight():
    night, day = B(1320, 480, "auto", 50), B(480, 1320, "auto", 90)
    assert p.active_block([night, day], 30) is night
    assert p.active_block([night, day], 480) is day
    assert p.active_block([day], 30) is None


@pytest.fixture(autouse=True)
def _custom(enable_custom_integrations):
    yield


async def setup(hass, status, model="wavemaker"):
    hass.config.components.update({"bluetooth", "bluetooth_adapters"})
    entry = MockConfigEntry(
        domain="jebao_aqua_ble", title="Wave",
        data={"address": "AA:BB:CC:DD:EE:FF", "name": "Wave", "model": model},
    )
    entry.add_to_hass(hass)
    with patch(CLIENT + "async_read_status", AsyncMock(return_value=status)), patch(
        "homeassistant.setup.async_process_deps_reqs", AsyncMock()
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)


def status(**over):
    empty = {f"AutoTime{i:02d}": "ee" * 8 for i in range(48)}
    return {"SwitchON": True, "TimerON": False, "Linkage": "master", "Mode": "random",
            "FeedSwitch": False, "FeedTime": 20} | empty | over


DAY_NIGHT = [
    {"start": "08:00", "end": "22:00", "mode": "random", "level": 85},
    {"start": "22:00:00", "end": "08:00:00", "mode": "constant", "level": 50},
]


async def set_schedule(hass, **data):
    """Run the action with a pump that stores exactly what it is sent."""
    sent = []

    async def write(self, writes, expect=None):
        for w in writes:
            p.write_request(self.schema, 1, w)  # must be encodable
        sent.extend(writes)
        return status(**expect)

    with patch(CLIENT + "async_write", write):
        await hass.services.async_call(
            "jebao_aqua_ble", "set_schedule",
            {"entity_id": "switch.wave_program", "blocks": DAY_NIGHT} | data, blocking=True,
        )
        await hass.async_block_till_done()
    return sent


async def test_set_schedule_keeps_program_off(hass):
    await setup(hass, status())
    sent = await set_schedule(hass)
    assert len(sent) == 1 and len(sent[0]) == 48
    state = hass.states.get("switch.wave_program")
    assert state.state == "off"
    assert [b["start"] for b in state.attributes["blocks"]] == ["00:00", "08:00", "22:00"]


async def test_set_and_start(hass):
    await setup(hass, status())
    sent = await set_schedule(hass, start_program=True)
    assert "HMSData" in sent[1] and sent[-1] == {"TimerON": True}
    assert hass.states.get("switch.wave_program").state == "on"


async def test_update_running_and_stop(hass):
    await setup(hass, status(TimerON=True))
    assert (await set_schedule(hass))[-1] == {"TimerON": True}
    assert (await set_schedule(hass, start_program=False))[-1] == {"TimerON": False}


async def test_gap_is_refused_without_writing(hass):
    await setup(hass, status())
    with pytest.raises(ServiceValidationError, match="would stop the pump"):
        await set_schedule(hass, blocks=DAY_NIGHT[:1])


async def test_empty_program_cannot_be_started(hass):
    await setup(hass, status())
    with pytest.raises(ServiceValidationError, match="no schedule"):
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": "switch.wave_program"}, blocking=True
        )


async def test_slave_follows_master(hass):
    await setup(hass, status(Linkage="slave"))
    assert hass.states.get("switch.wave_program").state == "unavailable"
