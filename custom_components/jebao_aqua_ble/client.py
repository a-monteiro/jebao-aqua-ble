"""Async BLE session for Jebao Aqua Gizwits controllers via HA Bluetooth.

Connections are resolved through Home Assistant's Bluetooth manager so that
ESPHome Bluetooth proxies are used. One short-lived session per operation;
all operations for this integration are serialised by a shared lock so the
proxy's connection slots are never exhausted.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
from typing import Any, Callable

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant

from . import protocol as p
from .const import OPERATION_TIMEOUT, REPLY_TIMEOUT

_LOGGER = logging.getLogger(__name__)
_SN = itertools.count(0x100)


class JebaoError(Exception):
    """Communication or verification failure."""


class JebaoBleClient:
    def __init__(
        self, hass: HomeAssistant, address: str, schema: p.Schema, lock: asyncio.Lock
    ) -> None:
        self.hass = hass
        self.address = address.upper()
        self.schema = schema
        self._lock = lock

    # ------------------------------------------------------------ public

    async def async_read_status(self) -> dict[str, Any]:
        return await self._run(self._read_status)

    async def async_set_power(self, on: bool) -> dict[str, Any]:
        return await self.async_write([{"SwitchON": bool(on)}], {"SwitchON": bool(on)})

    async def async_write(
        self,
        writes: list[dict[str, Any]],
        expect: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send writes in order (one frame each), then verify a fresh status read.

        ``expect`` maps attribute names to the values the read-back must show;
        a mismatch raises, so HA never publishes an unconfirmed state.
        """
        frames = [p.write_request(self.schema, 0, w) for w in writes]  # validate first

        async def op(session: _Session) -> dict[str, Any]:
            for values in writes:
                sn = next(_SN) & 0xFFFFFFFF
                await session.write(p.write_request(self.schema, sn, values))
                # ACK is a bare 0094 + SN; the read-back is the real verification.
                await session.wait(
                    lambda f: f.cmd == p.CMD_BUSINESS_RSP and len(f.payload) == 4
                )
                await asyncio.sleep(0.2)
            await asyncio.sleep(0.3)
            status = await self._read_status(session)
            wrong = {
                k: status.get(k) for k, v in (expect or {}).items() if status.get(k) != v
            }
            if wrong:
                raise JebaoError(
                    f"{self.address}: write acknowledged but read-back shows {wrong}"
                )
            return status

        del frames
        return await self._run(op)

    # ------------------------------------------------------------ internals

    async def _read_status(self, session: "_Session") -> dict[str, Any]:
        sn = next(_SN) & 0xFFFFFFFF
        await session.write(p.status_query(self.schema, sn))
        frame = await session.wait(
            lambda f: f.cmd == p.CMD_BUSINESS_RSP
            and len(f.payload) > 4
            and f.payload[4] == p.P0_READ_REPLY
        )
        msg = p.parse_business(self.schema, frame)
        if "SwitchON" not in msg.values:
            raise JebaoError(f"{self.address}: status reply without SwitchON")
        return msg.values

    async def _run(self, op: Callable[["_Session"], Any]) -> Any:
        async with self._lock:
            try:
                async with asyncio.timeout(OPERATION_TIMEOUT):
                    async with _Session(self.hass, self.address) as session:
                        await session.login()
                        return await op(session)
            except JebaoError:
                raise
            except TimeoutError as err:
                raise JebaoError(f"{self.address}: timed out") from err
            except Exception as err:  # bleak/proxy errors vary by backend
                raise JebaoError(f"{self.address}: {type(err).__name__}: {err}") from err


class _Session:
    def __init__(self, hass: HomeAssistant, address: str) -> None:
        self.hass = hass
        self.address = address
        self._client: BleakClientWithServiceCache | None = None
        self._char: BleakGATTCharacteristic | None = None
        self._reasm = p.FrameReassembler()
        self._queue: asyncio.Queue[p.Frame] = asyncio.Queue()

    async def __aenter__(self) -> "_Session":
        device = bluetooth.async_ble_device_from_address(
            self.hass, self.address, connectable=True
        )
        if device is None:
            raise JebaoError(f"{self.address}: no connectable Bluetooth route")
        self._client = await establish_connection(
            BleakClientWithServiceCache,
            device,
            f"Jebao {self.address}",
            ble_device_callback=lambda: bluetooth.async_ble_device_from_address(
                self.hass, self.address, connectable=True
            )
            or device,
            max_attempts=3,
        )
        self._char = self._client.services.get_characteristic(p.CHAR_UUID)
        if self._char is None:
            raise JebaoError(f"{self.address}: ABF7 characteristic not found")
        await self._client.start_notify(self._char, self._on_notify)
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._client is not None:
            try:
                await self._client.disconnect()
            except Exception:  # noqa: BLE001 - best effort
                _LOGGER.debug("%s: disconnect failed", self.address, exc_info=True)

    def _on_notify(self, _char: Any, data: bytearray) -> None:
        try:
            for frame in self._reasm.feed(bytes(data)):
                _LOGGER.debug("%s RX cmd=%04x %s", self.address, frame.cmd, frame.payload.hex())
                self._queue.put_nowait(frame)
        except p.ProtocolError:
            _LOGGER.debug("%s: bad notification %s", self.address, bytes(data).hex())

    async def write(self, frame: bytes) -> None:
        assert self._client is not None and self._char is not None
        _LOGGER.debug("%s TX %s", self.address, frame.hex())
        mtu = getattr(self._client, "mtu_size", 23) or 23
        size = max(20, mtu - 3)
        for i in range(0, len(frame), size):
            await self._client.write_gatt_char(self._char, frame[i : i + size], response=False)
            if i + size < len(frame):
                await asyncio.sleep(0.05)

    async def wait(self, predicate: Callable[[p.Frame], bool]) -> p.Frame:
        async with asyncio.timeout(REPLY_TIMEOUT):
            while True:
                frame = await self._queue.get()
                try:
                    if predicate(frame):
                        return frame
                except p.ProtocolError:
                    continue

    async def login(self) -> None:
        await self.write(p.passcode_request())
        passcode = await self.wait(lambda f: f.cmd == p.CMD_PASSCODE_RSP)
        await self.write(p.login_request(passcode.payload))
        reply = await self.wait(lambda f: f.cmd == p.CMD_LOGIN_RSP)
        if not p.login_ok(reply):
            raise JebaoError(f"{self.address}: login rejected ({reply.payload.hex()})")
