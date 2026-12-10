"""Direct PLC access by tag name, for rig tools that run on the PLC side of the Gate.

These tools bypass the Gate on purpose (they set up and measure the rig). Run them only
from the Gate box or a bench machine on the PLC side, never from the AI side.
"""
from __future__ import annotations

import asyncio
import time

from pymodbus.client import AsyncModbusTcpClient

from gate.config import TagMap


class PlcError(RuntimeError):
    pass


class Plc:
    def __init__(self, host: str, port: int, tags: TagMap, timeout: float = 3.0):
        self.tags = tags
        self.c = AsyncModbusTcpClient(host, port=port, timeout=timeout, retries=1)
        self.where = f"{host}:{port}"

    async def __aenter__(self) -> Plc:
        if not await self.c.connect():
            raise PlcError(f"cannot connect to the PLC at {self.where}")
        return self

    async def __aexit__(self, *exc) -> None:
        self.c.close()

    async def read(self, name: str) -> int:
        t = self.tags[name]
        fn = {"coil": self.c.read_coils, "discrete_input": self.c.read_discrete_inputs,
              "holding_register": self.c.read_holding_registers,
              "input_register": self.c.read_input_registers}[t.table]
        r = await fn(t.address, count=1)
        if r.isError():
            raise PlcError(f"read {name}: {r}")
        return int(r.bits[0]) if t.table in ("coil", "discrete_input") else r.registers[0]

    async def write(self, name: str, value: int) -> None:
        t = self.tags[name]
        if t.table == "coil":
            r = await self.c.write_coil(t.address, bool(value))
        elif t.table == "holding_register":
            r = await self.c.write_register(t.address, int(value))
        else:
            raise PlcError(f"{name} is read-only")
        if r.isError():
            raise PlcError(f"write {name}={value}: {r}")

    async def read_input_words(self, address: int, count: int) -> list[int] | None:
        """Diagnostics outside the tag map; None if the PLC does not have them (the simulator)."""
        r = await self.c.read_input_registers(address, count=count)
        return None if r.isError() else list(r.registers)

    async def level(self) -> int:
        return await self.read("tank_level")

    async def safe_state(self) -> None:
        """Pump off, valve closed, controller running."""
        await self.write("pump_cmd", 0)
        await self.write("valve_cmd", 0)
        await self.write("plc_run", 1)

    async def wait_for(self, cond, timeout: float, poll: float = 0.2):
        """Poll cond() (async) until it returns a truthy value or the timeout passes."""
        end = time.monotonic() + timeout
        while True:
            v = await cond()
            if v or time.monotonic() >= end:
                return v
            await asyncio.sleep(poll)
