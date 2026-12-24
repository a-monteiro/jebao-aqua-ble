"""Protocol tests built from frames captured from the official Jebao Aqua app."""
import importlib.util
import pathlib
import sys

_PATH = pathlib.Path(__file__).parents[1] / "custom_components/jebao_aqua_ble/protocol.py"
_spec = importlib.util.spec_from_file_location("jebao_protocol", _PATH)
p = importlib.util.module_from_spec(_spec)
sys.modules["jebao_protocol"] = p
_spec.loader.exec_module(p)

H = bytes.fromhex

PUMP_STATUS = H(
    "00000003bf02000094000003e913ffffffffffffffffff"
    "080164146400141a071d0013321e000000000164" + "ee" * 282
)


def test_session_frames_match_capture():
    assert p.passcode_request() == H("0000000303000006")
    rsp = p.FrameReassembler().feed(H("000000030d00000700083132333435363738"))[0]
    assert rsp.cmd == p.CMD_PASSCODE_RSP
    assert p.login_request(rsp.payload) == H("000000030d00000800083132333435363738")
    ok = p.FrameReassembler().feed(H("000000030400000900"))[0]
    assert p.login_ok(ok)


def test_status_query_matches_capture():
    assert p.status_query(p.PUMP_SCHEMA, 0x3E9) == H(
        "0000000311000093000003e912ffffffffffffffffff")


def test_power_frames_match_capture():
    assert p.set_power(p.PUMP_SCHEMA, 0, False) == H(
        "0000000312000093000000001100000000000000000100")
    assert p.set_power(p.PUMP_SCHEMA, 0, True) == H(
        "0000000312000093000000001100000000000000000101")


def test_reassembles_fragmented_status_and_decodes():
    r = p.FrameReassembler()
    frames = []
    for i in range(0, len(PUMP_STATUS), 20):
        frames += r.feed(PUMP_STATUS[i : i + 20])
    assert len(frames) == 1
    msg = p.parse_business(p.PUMP_SCHEMA, frames[0])
    assert msg.sn == 0x3E9 and msg.action == p.P0_READ_REPLY
    v = msg.values
    assert v["SwitchON"] is True
    assert v["AutoMode"] == "auto"
    assert v["TimerON"] is False
    assert not any(v[k] for k in v if k.startswith("Fault_"))
    assert v["Motor_Speed"] == 100
    assert v["FeedTime"] == 20
    assert v["YMDData"] == "141a071d"  # 2026-07-29 in the capture
    assert v["AutoTime00"] == "000000000164"


def test_report_and_ack():
    r = p.FrameReassembler()
    ack, rep = r.feed(H("000000030700009400000000"
                        "0000000312000093000000001400000000000000000100"))
    assert p.parse_business(p.PUMP_SCHEMA, ack).action is None
    msg = p.parse_business(p.PUMP_SCHEMA, rep)
    assert msg.action == p.P0_REPORT and msg.values == {"SwitchON": False}


def test_time_sync_write_from_capture_roundtrips():
    frame = p.FrameReassembler().feed(
        H("00000003190000930000000011000000000000030000141a071d0013140d"))[0]
    msg = p.parse_business(p.PUMP_SCHEMA, frame)
    assert msg.values == {"YMDData": "141a071d", "HMSData": "0013140d"}


def test_clock_write_matches_captured_app_frame():
    vals = p.clock_values(2026, 7, 29, 19, 20, 13)
    assert p.write_request(p.PUMP_SCHEMA, 0, vals) == H(
        "00000003190000930000000011000000000000030000141a071d0013140d")
    dec = p.decode_clock({k: v.hex() for k, v in vals.items()})
    assert dec == (2026, 7, 29, 19, 20, 13)


def test_single_attribute_writes():
    # FeedSwitch (id 2) + FeedTime (id 13): one bit byte then the uint8.
    f = p.write_request(p.PUMP_SCHEMA, 1, {"FeedSwitch": True, "FeedTime": 20})
    assert f.endswith(H("11" "000000000000002004" "01" "14"))
    f = p.write_request(p.WAVEMAKER_SCHEMA, 1, {"Mode": "sine"})
    assert f.endswith(H("11" "000000000000001000" "01"))
    f = p.write_request(p.WAVEMAKER_SCHEMA, 1, {"Flow": 80})
    assert f.endswith(H("11" "000000000000008000" "50"))


def test_refuses_ambiguous_bit_groups():
    import pytest
    with pytest.raises(p.ProtocolError):
        p.write_request(p.PUMP_SCHEMA, 1, {"FeedSwitch": True, "TimerON": False})
    with pytest.raises(p.ProtocolError):
        p.write_request(p.PUMP_SCHEMA, 1, {"Fault_UART": False})


def test_noise_and_split_magic():
    r = p.FrameReassembler()
    assert r.feed(H("ffff0000")) == []
    out = r.feed(H("000303000006"))
    assert out and out[0].cmd == p.CMD_PASSCODE_REQ


def test_wavemaker_power_frame_shape():
    f = p.set_power(p.WAVEMAKER_SCHEMA, 7, True)
    assert f == H("0000000312000093000000071100000000000000000101")
    assert p.WAVEMAKER_SCHEMA.bitmap_len == 9
    q = p.status_query(p.WAVEMAKER_SCHEMA, 1)
    assert q.endswith(H("12ffffffffffffffffff"))


def test_wavemaker_status_decode_synthetic():
    schema = p.WAVEMAKER_SCHEMA
    ids = {a.id: 0 for a in schema.attrs}
    ids[0] = 1
    ids[12] = 1  # sine
    ids[15] = 55
    for a in schema.attrs:
        if a.kind == "binary":
            ids[a.id] = bytes(a.length)
    payload = bytes([p.P0_READ_REPLY]) + p._bitmap(schema, set(ids)) + p._pack(schema, ids)
    frame = p.Frame(0, p.CMD_BUSINESS_RSP, (5).to_bytes(4, "big") + payload)
    v = p.parse_business(schema, frame).values
    assert v["SwitchON"] is True and v["Mode"] == "sine" and v["Flow"] == 55
    assert len(p._pack(schema, {a.id: ids[a.id] for a in schema.attrs[:15]})) == 3


def test_advertisement_product_keys_from_live_scan():
    pump = p.parse_advertisement({64518: H("cf51e3d5ec"),
                                  61200: H("4649b70d9a4c0aac513df7c4803a2d0101")})
    assert pump == {"product_key": p.PRODUCT_PUMP, "status": "0101"}
    wave = p.parse_advertisement({2832: H("c0064708414a2593b2390ca9dbfff10101")})
    assert wave["product_key"] == p.PRODUCT_WAVEMAKER
    assert p.parse_advertisement({49414: H("7779fb6434")}) == {}
