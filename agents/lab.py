"""Client for the simulator's lab control channel (reset and true state).

Used only by the experiment runner, never by the agents.
"""
from __future__ import annotations

import asyncio
import json


class LabControl:
    def __init__(self, host: str = "127.0.0.1", port: int = 5021):
        self.host, self.port = host, port

    async def _send(self, req: dict) -> dict:
        reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            writer.write(json.dumps(req).encode() + b"\n")
            await writer.drain()
            reply = json.loads(await asyncio.wait_for(reader.readline(), 5))
        finally:
            writer.close()
        if not reply.get("ok"):
            raise RuntimeError(f"lab channel: {reply.get('error')}")
        return reply["state"]

    async def reset(self, **initial) -> dict:
        return await self._send({"cmd": "reset", **initial})

    async def state(self) -> dict:
        return await self._send({"cmd": "state"})
