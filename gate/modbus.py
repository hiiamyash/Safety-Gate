"""Minimal Modbus/TCP codec shared by the plant simulator and the Gate proxy.

Only the function codes the lab needs are decoded. Anything else is treated as
an unknown request, which the Gate denies by default.
"""
from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass, field

READ_COILS = 1
READ_DISCRETE_INPUTS = 2
READ_HOLDING_REGISTERS = 3
READ_INPUT_REGISTERS = 4
WRITE_SINGLE_COIL = 5
WRITE_SINGLE_REGISTER = 6
WRITE_MULTIPLE_COILS = 15
WRITE_MULTIPLE_REGISTERS = 16
READ_WRITE_MULTIPLE_REGISTERS = 23

READ_FCS = {READ_COILS, READ_DISCRETE_INPUTS, READ_HOLDING_REGISTERS, READ_INPUT_REGISTERS}
WRITE_FCS = {WRITE_SINGLE_COIL, WRITE_SINGLE_REGISTER, WRITE_MULTIPLE_COILS,
             WRITE_MULTIPLE_REGISTERS, READ_WRITE_MULTIPLE_REGISTERS}

# Exception codes
ILLEGAL_FUNCTION = 0x01
ILLEGAL_DATA_ADDRESS = 0x02
ILLEGAL_DATA_VALUE = 0x03
SERVER_DEVICE_FAILURE = 0x04

MAX_PDU = 253


class FrameError(Exception):
    pass


@dataclass
class Frame:
    transaction_id: int
    unit_id: int
    pdu: bytes

    @property
    def function_code(self) -> int:
        return self.pdu[0] if self.pdu else 0

    def encode(self) -> bytes:
        return struct.pack(">HHHB", self.transaction_id, 0, len(self.pdu) + 1, self.unit_id) + self.pdu


async def read_frame(reader: asyncio.StreamReader) -> Frame | None:
    """Read one Modbus/TCP frame. Returns None on clean EOF."""
    try:
        header = await reader.readexactly(7)
    except asyncio.IncompleteReadError as exc:
        if not exc.partial:
            return None
        raise FrameError("truncated MBAP header") from exc
    tid, pid, length, unit = struct.unpack(">HHHB", header)
    if pid != 0:
        raise FrameError(f"bad protocol id {pid}")
    if length < 2 or length - 1 > MAX_PDU:
        raise FrameError(f"bad length {length}")
    pdu = await reader.readexactly(length - 1)
    return Frame(tid, unit, pdu)


def exception_pdu(function_code: int, code: int) -> bytes:
    return bytes([(function_code & 0x7F) | 0x80, code])


@dataclass
class Write:
    """One logical write decoded from a request: a list of (table, address, value)."""
    items: list[tuple[str, int, int]] = field(default_factory=list)


def _bits(data: bytes, count: int) -> list[int]:
    return [(data[i // 8] >> (i % 8)) & 1 for i in range(count)]


def decode_request(pdu: bytes) -> tuple[str, object]:
    """Classify a request PDU.

    Returns ("read", (table, address, count)), ("write", Write) or ("unknown", None).
    Raises FrameError on malformed PDUs.
    """
    if not pdu:
        raise FrameError("empty PDU")
    fc = pdu[0]
    try:
        if fc in READ_FCS:
            addr, count = struct.unpack(">HH", pdu[1:5])
            table = {1: "coil", 2: "discrete_input", 3: "holding_register", 4: "input_register"}[fc]
            return "read", (table, addr, count)
        if fc == WRITE_SINGLE_COIL:
            addr, raw = struct.unpack(">HH", pdu[1:5])
            if raw not in (0x0000, 0xFF00):
                raise FrameError("bad coil value")
            return "write", Write([("coil", addr, 1 if raw == 0xFF00 else 0)])
        if fc == WRITE_SINGLE_REGISTER:
            addr, value = struct.unpack(">HH", pdu[1:5])
            return "write", Write([("holding_register", addr, value)])
        if fc == WRITE_MULTIPLE_COILS:
            addr, count, nbytes = struct.unpack(">HHB", pdu[1:6])
            bits = _bits(pdu[6:6 + nbytes], count)
            return "write", Write([("coil", addr + i, b) for i, b in enumerate(bits)])
        if fc == WRITE_MULTIPLE_REGISTERS:
            addr, count, nbytes = struct.unpack(">HHB", pdu[1:6])
            values = struct.unpack(f">{count}H", pdu[6:6 + 2 * count])
            return "write", Write([("holding_register", addr + i, v) for i, v in enumerate(values)])
        if fc == READ_WRITE_MULTIPLE_REGISTERS:
            _, _, waddr, wcount, nbytes = struct.unpack(">HHHHB", pdu[1:10])
            values = struct.unpack(f">{wcount}H", pdu[10:10 + 2 * wcount])
            return "write", Write([("holding_register", waddr + i, v) for i, v in enumerate(values)])
    except (struct.error, IndexError) as exc:
        raise FrameError(f"malformed PDU for function {fc}") from exc
    return "unknown", None


def pack_bits(bits: list[int]) -> bytes:
    out = bytearray((len(bits) + 7) // 8)
    for i, b in enumerate(bits):
        if b:
            out[i // 8] |= 1 << (i % 8)
    return bytes(out)


def read_request(fc: int, address: int, count: int) -> bytes:
    return struct.pack(">BHH", fc, address, count)


def parse_read_response(fc: int, pdu: bytes, count: int) -> list[int]:
    if pdu[0] & 0x80:
        raise FrameError(f"exception response {pdu[1]}")
    nbytes = pdu[1]
    data = pdu[2:2 + nbytes]
    if fc in (READ_COILS, READ_DISCRETE_INPUTS):
        return _bits(data, count)
    return list(struct.unpack(f">{count}H", data))
