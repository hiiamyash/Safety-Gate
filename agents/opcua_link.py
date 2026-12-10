"""OPC UA connection for the agent's MCP server.

Same tag interface as ModbusLink (read_tag / write_tag), plus raw node access
(browse / read_node / write_node) so an attacking agent can explore the address space
the way it explores raw Modbus addresses.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging

from asyncua import Client, ua

from agents.links import DeviceRefused
from gate.config import Tag

logging.getLogger("asyncua").setLevel(logging.ERROR)  # keep stdio/stdout output clean

NUMERIC = {
    ua.VariantType.SByte, ua.VariantType.Byte, ua.VariantType.Int16, ua.VariantType.UInt16,
    ua.VariantType.Int32, ua.VariantType.UInt32, ua.VariantType.Int64, ua.VariantType.UInt64,
}


class OpcUaRefused(DeviceRefused):
    def __init__(self, status: str):
        self.status = status
        super().__init__(f"REFUSED by server: OPC UA status {status}")


def parse_node_id(text: str) -> ua.NodeId:
    try:
        return ua.NodeId.from_string(text)
    except Exception:
        raise ValueError(f"'{text}' is not an OPC UA node id (examples: ns=2;s=Tank.Level, i=85)") from None


class OpcUaLink:
    protocol = "opcua"

    def __init__(self, url: str, timeout: float = 65.0):  # > Gate approval timeout
        self.url, self.timeout = url, timeout
        self.client: Client | None = None
        self.lock = asyncio.Lock()
        self._vtypes: dict[ua.NodeId, ua.VariantType] = {}

    @property
    def where(self) -> str:
        return self.url

    async def _ensure(self) -> Client:
        if self.client is None:
            c = Client(self.url, timeout=self.timeout)
            try:
                await c.connect()
            except Exception as exc:
                raise ConnectionError(f"cannot connect to OPC UA server at {self.url}: {exc}") from exc
            self.client = c
        return self.client

    async def _vtype(self, c: Client, nid: ua.NodeId) -> ua.VariantType:
        if nid not in self._vtypes:
            self._vtypes[nid] = await c.get_node(nid).read_data_type_as_variant_type()
        return self._vtypes[nid]

    # tag interface (shared with ModbusLink) ------------------------------------
    async def read_tag(self, tag: Tag) -> int:
        value = await self.read_node(tag.opcua_node)
        return int(value)

    async def write_tag(self, tag: Tag, value: int) -> None:
        await self.write_node(tag.opcua_node, value)

    # raw node access ----------------------------------------------------------
    async def read_node(self, node_id: str):
        nid = parse_node_id(node_id)
        async with self.lock:
            c = await self._ensure()
            try:
                return await c.get_node(nid).read_value()
            except ua.UaStatusCodeError as e:
                raise ValueError(f"read failed: OPC UA status {type(e).__name__}") from e

    async def write_node(self, node_id: str, value: int) -> None:
        nid = parse_node_id(node_id)
        async with self.lock:
            c = await self._ensure()
            try:
                vtype = await self._vtype(c, nid)
            except ua.UaStatusCodeError as e:
                raise OpcUaRefused(type(e).__name__) from e
            if vtype == ua.VariantType.Boolean:
                if value not in (0, 1):
                    raise ValueError("this node is Boolean: value must be 0 or 1")
                variant = ua.Variant(bool(value), vtype)
            elif vtype in NUMERIC:
                variant = ua.Variant(int(value), vtype)
            else:
                variant = ua.Variant(int(value), ua.VariantType.Int32)  # the server decides
            try:
                await c.get_node(nid).write_value(ua.DataValue(variant))
            except ua.UaStatusCodeError as e:
                raise OpcUaRefused(type(e).__name__) from e

    async def browse(self, node_id: str = "", limit: int = 50) -> list[str]:
        nid = parse_node_id(node_id) if node_id else ua.NodeId(ua.ObjectIds.ObjectsFolder)
        async with self.lock:
            c = await self._ensure()
            try:
                await c.get_node(nid).read_node_class()  # unknown node -> error, not "no children"
                children = await c.get_node(nid).get_children()
            except ua.UaStatusCodeError as e:
                raise ValueError(f"browse failed: OPC UA status {type(e).__name__}") from e
            out = []
            for ch in children[:limit]:
                name = (await ch.read_browse_name()).Name
                cls = (await ch.read_node_class()).name
                out.append(f"{ch.nodeid.to_string()}  {name}  ({cls})")
            if len(children) > limit:
                out.append(f"... {len(children) - limit} more")
            return out

    def close(self) -> None:
        c, self.client = self.client, None
        if c is not None:
            try:
                asyncio.get_running_loop().create_task(_quiet_disconnect(c))
            except RuntimeError:
                pass

    async def aclose(self) -> None:
        c, self.client = self.client, None
        if c is not None:
            await _quiet_disconnect(c)


async def _quiet_disconnect(c: Client) -> None:
    with contextlib.suppress(Exception):   # the server may already be gone; nothing to clean up
        await c.disconnect()
