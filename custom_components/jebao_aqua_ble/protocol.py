"""Pure Gizwits/GAgent BLE protocol helpers for Jebao Aqua controllers.

No Home Assistant imports: this module is unit-tested standalone.

Frame envelope (APK ``BluetoothChannelEngine`` + captured app traffic)::

    00 00 00 03 | varint(len(flag+cmd+payload)) | flag | cmd(2, BE) | payload

Session: ``0006`` -> ``0007`` (passcode) -> ``0008`` (passcode) -> ``0009 00``.
Business: ``0093`` (SN(4) + P0) -> ``0094`` (SN(4) + P0 reply).
P0 actions: ``0x11`` write, ``0x12`` read, ``0x13`` read reply, ``0x14`` report.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

MAGIC = b"\x00\x00\x00\x03"

CMD_PASSCODE_REQ = 0x0006
CMD_PASSCODE_RSP = 0x0007
CMD_LOGIN_REQ = 0x0008
CMD_LOGIN_RSP = 0x0009
CMD_BUSINESS = 0x0093
CMD_BUSINESS_RSP = 0x0094

P0_WRITE = 0x11
P0_READ = 0x12
P0_READ_REPLY = 0x13
P0_REPORT = 0x14

SERVICE_UUID = "0000abf0-0000-1000-8000-00805f9b34fb"
CHAR_UUID = "0000abf7-0000-1000-8000-00805f9b34fb"

PRODUCT_PUMP = "ef4649b70d9a4c0aac513df7c4803a2d"
PRODUCT_WAVEMAKER = "0bc0064708414a2593b2390ca9dbfff1"


class ProtocolError(Exception):
    """Malformed or unexpected protocol data."""


# ---------------------------------------------------------------- framing

def encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def build_frame(cmd: int, payload: bytes = b"", flag: int = 0) -> bytes:
    body = bytes([flag]) + cmd.to_bytes(2, "big") + payload
    return MAGIC + encode_varint(len(body)) + body


@dataclass(frozen=True)
class Frame:
    flag: int
    cmd: int
    payload: bytes


class FrameReassembler:
    """Collect notification fragments and yield complete frames."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> list[Frame]:
        self._buf.extend(data)
        frames: list[Frame] = []
        while True:
            start = self._buf.find(MAGIC)
            if start < 0:
                # keep a possible partial magic at the tail
                del self._buf[: max(0, len(self._buf) - 3)]
                return frames
            if start:
                del self._buf[:start]
            pos, length, shift = 4, 0, 0
            while True:
                if pos >= len(self._buf):
                    return frames
                b = self._buf[pos]
                pos += 1
                length |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
                if shift > 28:
                    raise ProtocolError("varint too long")
            if len(self._buf) < pos + length:
                return frames
            body = bytes(self._buf[pos : pos + length])
            del self._buf[: pos + length]
            if len(body) < 3:
                continue
            frames.append(Frame(body[0], int.from_bytes(body[1:3], "big"), body[3:]))


# ---------------------------------------------------------------- session

def passcode_request() -> bytes:
    return build_frame(CMD_PASSCODE_REQ)


def login_request(passcode_payload: bytes) -> bytes:
    """The 0007 payload (2-byte length + passcode) is echoed in 0008."""
    if len(passcode_payload) < 2:
        raise ProtocolError("empty passcode payload")
    n = int.from_bytes(passcode_payload[:2], "big")
    if len(passcode_payload) < 2 + n:
        raise ProtocolError("truncated passcode payload")
    return build_frame(CMD_LOGIN_REQ, passcode_payload[: 2 + n])


def login_ok(frame: Frame) -> bool:
    return frame.cmd == CMD_LOGIN_RSP and frame.payload[:1] == b"\x00"


# ---------------------------------------------------------------- schema

@dataclass(frozen=True)
class Attr:
    id: int
    name: str
    kind: str  # bool | enum | uint8 | binary
    length: int  # bits for bool/enum, bytes otherwise
    writable: bool = True


@dataclass(frozen=True)
class Schema:
    product_key: str
    model: str
    attrs: tuple[Attr, ...]
    enums: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def bitmap_len(self) -> int:
        return (len(self.attrs) + 7) // 8

    def attr(self, name: str) -> Attr:
        for a in self.attrs:
            if a.name == name:
                return a
        raise KeyError(name)


_FAULTS = (
    "Fault_Overcurrent", "Fault_Overvoltage", "Fault_OverTemp",
    "Fault_Undervoltage", "Fault_Lockedrotor", "Fault_no_liveload", "Fault_UART",
)


def _attrs(spec: list[tuple[str, str, int]]) -> tuple[Attr, ...]:
    return tuple(
        Attr(i, name, kind, ln, not name.startswith("Fault_"))
        for i, (name, kind, ln) in enumerate(spec)
    )


PUMP_SCHEMA = Schema(
    PRODUCT_PUMP,
    "Bluetooth aquarium pump",
    _attrs(
        [("SwitchON", "bool", 1), ("Mode", "bool", 1), ("FeedSwitch", "bool", 1)]
        + [(f, "bool", 1) for f in _FAULTS]
        + [("TimerON", "bool", 1), ("AutoMode", "enum", 2),
           ("Motor_Speed", "uint8", 1), ("FeedTime", "uint8", 1),
           ("AutoGears", "uint8", 1), ("AutoFeedTime", "uint8", 1),
           ("YMDData", "binary", 4), ("HMSData", "binary", 4)]
        + [(f"AutoTime{i:02d}", "binary", 6) for i in range(48)]
    ),
    {"AutoMode": ("stop", "auto", "feed")},
)

WAVEMAKER_SCHEMA = Schema(
    PRODUCT_WAVEMAKER,
    "Bluetooth wavemaker",
    _attrs(
        [("SwitchON", "bool", 1), ("PulseTide", "bool", 1), ("FeedSwitch", "bool", 1)]
        + [(f, "bool", 1) for f in _FAULTS]
        + [("TimerON", "bool", 1), ("AutoPulseTide", "bool", 1),
           ("Mode", "enum", 2), ("Linkage", "enum", 2), ("AutoMode", "enum", 3),
           ("Flow", "uint8", 1), ("Frequency", "uint8", 1), ("FeedTime", "uint8", 1),
           ("AutoFlow", "uint8", 1), ("AutoFreq", "uint8", 1), ("AutoFeedTime", "uint8", 1)]
        + [(f"AutoTime{i:02d}", "binary", 8) for i in range(48)]
        + [("YMDData", "binary", 4), ("HMSData", "binary", 4)]
    ),
    {
        "Mode": ("classic", "sine", "random", "constant"),
        "Linkage": ("independent", "master", "slave"),
        "AutoMode": ("stop", "classic", "sine", "random", "constant", "feed"),
    },
)

SCHEMAS = {s.product_key: s for s in (PUMP_SCHEMA, WAVEMAKER_SCHEMA)}
MODEL_SCHEMAS = {"pump": PUMP_SCHEMA, "wavemaker": WAVEMAKER_SCHEMA}


# ---------------------------------------------------------------- P0

def _bitmap(schema: Schema, ids: set[int]) -> bytes:
    value = 0
    for i in ids:
        value |= 1 << i
    return value.to_bytes(schema.bitmap_len, "big")


def _bitmap_ids(schema: Schema, data: bytes) -> list[int]:
    value = int.from_bytes(data, "big")
    return [a.id for a in schema.attrs if value >> a.id & 1]


def _pack(schema: Schema, values: dict[int, Any]) -> bytes:
    """Pack selected attrs in id order; consecutive bit attrs share bytes."""
    out = bytearray()
    group: list[tuple[Attr, int]] = []

    def flush() -> None:
        if not group:
            return
        total = sum(a.length for a, _ in group)
        acc, shift = 0, 0
        for a, v in group:
            acc |= (int(v) & ((1 << a.length) - 1)) << shift
            shift += a.length
        out.extend(acc.to_bytes((total + 7) // 8, "big"))
        group.clear()

    for a in schema.attrs:
        if a.id not in values:
            continue
        v = values[a.id]
        if a.kind in ("bool", "enum"):
            group.append((a, int(v)))
            continue
        flush()
        if a.kind == "uint8":
            out.append(int(v) & 0xFF)
        else:
            b = bytes(v)
            if len(b) != a.length:
                raise ProtocolError(f"{a.name} needs {a.length} bytes")
            out.extend(b)
    flush()
    return bytes(out)


def _unpack(schema: Schema, ids: list[int], data: bytes) -> dict[str, Any]:
    result: dict[str, Any] = {}
    pos = 0
    wanted = [schema.attrs[i] for i in ids]
    idx = 0
    while idx < len(wanted):
        a = wanted[idx]
        if a.kind in ("bool", "enum"):
            group = []
            while idx < len(wanted) and wanted[idx].kind in ("bool", "enum"):
                group.append(wanted[idx])
                idx += 1
            total = sum(g.length for g in group)
            nbytes = (total + 7) // 8
            if pos + nbytes > len(data):
                raise ProtocolError("status truncated in bit group")
            acc = int.from_bytes(data[pos : pos + nbytes], "big")
            pos += nbytes
            shift = 0
            for g in group:
                raw = acc >> shift & ((1 << g.length) - 1)
                shift += g.length
                if g.kind == "bool":
                    result[g.name] = bool(raw)
                else:
                    labels = schema.enums.get(g.name, ())
                    result[g.name] = labels[raw] if raw < len(labels) else raw
            continue
        n = a.length
        if pos + n > len(data):
            raise ProtocolError(f"status truncated at {a.name}")
        chunk = data[pos : pos + n]
        pos += n
        result[a.name] = chunk[0] if a.kind == "uint8" else chunk.hex()
        idx += 1
    return result


def status_query(schema: Schema, sn: int) -> bytes:
    # The app requests every attribute with an all-ones bitmap (captured).
    p0 = bytes([P0_READ]) + b"\xff" * schema.bitmap_len
    return build_frame(CMD_BUSINESS, sn.to_bytes(4, "big") + p0)


def write_request(schema: Schema, sn: int, values: dict[str, Any]) -> bytes:
    """Build a var_len write. At most one bool/enum attribute per frame.

    Captures only prove the bit layout for a lone bit attribute, so frames
    that would share a packed bit group are refused; callers send them as
    separate writes instead.
    """
    by_id = {schema.attr(k).id: v for k, v in values.items()}
    for i in by_id:
        if not schema.attrs[i].writable:
            raise ProtocolError(f"{schema.attrs[i].name} is read-only")
    if sum(schema.attrs[i].kind in ("bool", "enum") for i in by_id) > 1:
        raise ProtocolError("write at most one bool/enum attribute per frame")
    for i, v in list(by_id.items()):
        a = schema.attrs[i]
        if a.kind == "enum" and isinstance(v, str):
            by_id[i] = schema.enums[a.name].index(v)
    p0 = bytes([P0_WRITE]) + _bitmap(schema, set(by_id)) + _pack(schema, by_id)
    return build_frame(CMD_BUSINESS, sn.to_bytes(4, "big") + p0)


def set_power(schema: Schema, sn: int, on: bool) -> bytes:
    return write_request(schema, sn, {"SwitchON": bool(on)})


def clock_values(year: int, month: int, day: int, hour: int, minute: int, second: int) -> dict[str, bytes]:
    """App ``sendLocalTime``: YMD = [century, year%100, month, day], HMS = [0, h, m, s]."""
    return {
        "YMDData": bytes([year // 100, year % 100, month, day]),
        "HMSData": bytes([0, hour, minute, second]),
    }


def decode_clock(values: dict[str, Any]) -> tuple[int, int, int, int, int, int] | None:
    try:
        ymd = bytes.fromhex(values["YMDData"])
        hms = bytes.fromhex(values["HMSData"])
    except (KeyError, ValueError):
        return None
    return ymd[0] * 100 + ymd[1], ymd[2], ymd[3], hms[1], hms[2], hms[3]


# ---------------------------------------------------------------- program
#
# AutoTime00..47: start h, m, end h, m, mode, level (flow or gear), and for
# wavemakers frequency and pulse type. Unused slots are filled with 0xEE. The
# app always writes all 48 slots in one frame.

PROGRAM_SLOTS = 48
MIN_LEVEL, MAX_LEVEL = 30, 100
MIN_FREQUENCY, MAX_FREQUENCY = 5, 100
_DAY = 24 * 60
_PULSE_TYPES = ("pulse", "cross_flow")


@dataclass(frozen=True)
class Block:
    """One program block; times are minutes since midnight, end up to 1440."""

    start: int
    end: int
    mode: str
    level: int = 0  # minutes when mode is "feed"
    frequency: int = 0
    cross_flow: bool = False

    def as_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "start": _hhmm(self.start), "end": _hhmm(self.end), "mode": self.mode,
        }
        if self.mode == "feed":
            d["feed_minutes"] = self.level
        elif self.mode != "stop":
            d["level"] = self.level
        if self.mode in ("classic", "sine"):
            d["frequency"] = self.frequency
        if self.mode == "classic":
            d["pulse_type"] = _PULSE_TYPES[self.cross_flow]
        return d


def _hhmm(minutes: int) -> str:
    minutes %= _DAY
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def program_modes(schema: Schema) -> tuple[str, ...]:
    """Modes a program may be written with; as in the app, feeding is not one."""
    return tuple(m for m in schema.enums["AutoMode"] if m != "feed")


def normalise_program(schema: Schema, blocks: list[Block]) -> list[Block]:
    """Validate blocks, split them at midnight and sort them.

    The whole day must be covered: the controller stops the pump in a gap, so
    a stop has to be asked for with an explicit "stop" block.
    """
    out: list[Block] = []
    for b in blocks:
        if b.mode not in program_modes(schema):
            raise ProtocolError(f"unsupported program mode {b.mode!r}")
        if not (0 <= b.start < _DAY and 0 <= b.end <= _DAY):
            raise ProtocolError("program time out of range")
        if b.mode == "stop":
            b = Block(b.start, b.end, "stop")
        elif not MIN_LEVEL <= b.level <= MAX_LEVEL:
            raise ProtocolError(f"level must be {MIN_LEVEL}-{MAX_LEVEL}")
        if b.mode in ("classic", "sine"):
            if not MIN_FREQUENCY <= b.frequency <= MAX_FREQUENCY:
                raise ProtocolError(f"frequency must be {MIN_FREQUENCY}-{MAX_FREQUENCY}")
        else:
            b = replace(b, frequency=0)
        if b.mode != "classic":
            b = replace(b, cross_flow=False)
        end = b.end or _DAY
        if b.start == end or (b.start == b.end and b.start):
            raise ProtocolError(f"block at {_hhmm(b.start)} has no length")
        if end > b.start:
            out.append(replace(b, end=end))
        else:
            out += [replace(b, end=_DAY), replace(b, start=0, end=end)]
    out.sort(key=lambda b: b.start)
    at = 0
    for b in out:
        if b.start > at:
            raise ProtocolError(
                f"nothing set from {_hhmm(at)} to {_hhmm(b.start)}, which would stop the "
                'pump; cover it, or add a "stop" block'
            )
        if b.start < at:
            raise ProtocolError(f"blocks overlap at {_hhmm(b.start)}")
        at = b.end
    if at != _DAY:
        raise ProtocolError(
            f"nothing set from {_hhmm(at)} to 00:00, which would stop the "
            'pump; cover it, or add a "stop" block'
        )
    if len(out) > PROGRAM_SLOTS:
        raise ProtocolError(f"at most {PROGRAM_SLOTS} blocks")
    return out


def program_values(schema: Schema, blocks: list[Block]) -> dict[str, bytes]:
    """All 48 AutoTime attributes for already normalised blocks."""
    values: dict[str, bytes] = {}
    for i in range(PROGRAM_SLOTS):
        name = f"AutoTime{i:02d}"
        size = schema.attr(name).length
        if i < len(blocks):
            b = blocks[i]
            mode = schema.enums["AutoMode"].index(b.mode)
            raw = [*divmod(b.start, 60), *divmod(b.end, 60), mode, b.level,
                   b.frequency, int(b.cross_flow)]
            values[name] = bytes(raw[:size])
        else:
            values[name] = b"\xee" * size
    return values


def decode_program(schema: Schema, values: dict[str, Any]) -> list[Block] | None:
    """Stored blocks, or None when the status carries no program slots."""
    if "AutoTime00" not in values:
        return None
    modes = schema.enums["AutoMode"]
    blocks: list[Block] = []
    for i in range(PROGRAM_SLOTS):
        raw = bytes.fromhex(values.get(f"AutoTime{i:02d}", ""))
        if len(raw) < 6 or not any(raw):
            continue
        h1, m1, h2, m2, mode, level = raw[:6]
        if h1 > 23 or m1 > 59 or h2 > 24 or m2 > 59 or mode >= len(modes):
            continue  # 0xEE filler
        blocks.append(
            Block(
                h1 * 60 + m1, (h2 * 60 + m2) or _DAY, modes[mode], level,
                raw[6] if len(raw) > 6 else 0, bool(raw[7]) if len(raw) > 7 else False,
            )
        )
    return sorted(blocks, key=lambda b: b.start)


def active_block(blocks: list[Block], minute: int) -> Block | None:
    for b in blocks:
        if b.start < b.end:
            if b.start <= minute < b.end:
                return b
        elif minute >= b.start or minute < b.end:
            return b
    return None


def start_program_writes(schema: Schema, block: Block | None) -> list[dict[str, Any]]:
    """What the app sends to start the program: the current block, then TimerON."""
    writes: list[dict[str, Any]] = [{"FeedSwitch": False}]
    if block and block.mode not in ("stop", "feed"):
        if schema.product_key == PRODUCT_PUMP:
            writes.append({"AutoGears": block.level})
        else:
            writes.append({"AutoFlow": block.level, "AutoFreq": block.frequency})
            writes.append({"AutoPulseTide": block.cross_flow})
    writes.append({"AutoMode": block.mode if block else "stop"})
    writes.append({"TimerON": True})
    return writes


def active_faults(values: dict[str, Any]) -> list[str]:
    return sorted(k[6:].lower() for k, v in values.items() if k.startswith("Fault_") and v)


@dataclass(frozen=True)
class BusinessMessage:
    sn: int
    action: int | None
    values: dict[str, Any]


def parse_business(schema: Schema, frame: Frame) -> BusinessMessage:
    """Parse a 0093/0094 frame. ACK-only 0094 has no action/values."""
    if frame.cmd not in (CMD_BUSINESS, CMD_BUSINESS_RSP):
        raise ProtocolError(f"not a business frame: 0x{frame.cmd:04x}")
    p = frame.payload
    if len(p) < 4:
        raise ProtocolError("business frame without SN")
    sn = int.from_bytes(p[:4], "big")
    if len(p) == 4:
        return BusinessMessage(sn, None, {})
    action = p[4]
    if action in (P0_READ_REPLY, P0_REPORT, P0_WRITE):
        bl = schema.bitmap_len
        if len(p) < 5 + bl:
            raise ProtocolError("truncated bitmap")
        ids = _bitmap_ids(schema, p[5 : 5 + bl])
        return BusinessMessage(sn, action, _unpack(schema, ids, p[5 + bl :]))
    return BusinessMessage(sn, action, {})


# ---------------------------------------------------------------- advertising

def parse_advertisement(manufacturer_data: dict[int, bytes]) -> dict[str, Any]:
    """Extract Gizwits product key + status bytes from manufacturer records.

    HA splits the raw record ``10 <product_key:16> <status...>`` into a
    company id (little-endian first two bytes) and data.
    """
    for cid, data in manufacturer_data.items():
        raw = cid.to_bytes(2, "little") + bytes(data)
        if len(raw) >= 17 and raw[0] == 0x10:
            key = raw[1:17].hex()
            if key in SCHEMAS:
                return {"product_key": key, "status": raw[17:].hex()}
    return {}
