"""OPC UA front-end for the Safety Gate.

Exposes each tag in config/tags.yaml as an OPC UA variable at its `opcua_node` id
(for example ns=2;s=Tank.Setpoint). An AI agent or HMI connects with any OPC UA client.

  * Reads return the Gate's latest view of the plant (refreshed from the PLC poller).
  * Every client write to a tag goes through the same four checks as Modbus
    (SafetyGate.write_tags), then on to the PLC. A blocked write returns a Bad status
    code and the node keeps its old value.
  * Writes to anything else (other nodes, other attributes) are refused: deny by default.

asyncua has no hook that can refuse a write, so each client session's write() is
replaced (GatedSession). Remote "admin" login is disabled: in asyncua an admin user
skips access checks, which would bypass the Gate.

Status codes for blocked writes:
  type check -> BadNotWritable, rules / model -> BadOutOfRange,
  approval   -> BadUserAccessDenied, PLC failure -> BadCommunicationError.
"""
from __future__ import annotations

import asyncio
import logging

from asyncua import Server, ua
from asyncua.crypto.permission_rules import User, UserRole
from asyncua.server.internal_session import InternalSession

from gate.proxy.modbus_proxy import SafetyGate
from gate.rules.engine import Decision

log = logging.getLogger("gate.opcua")

BLOCK_STATUS = {
    "type": ua.StatusCodes.BadNotWritable,
    "rule": ua.StatusCodes.BadOutOfRange,
    "model": ua.StatusCodes.BadOutOfRange,
    "approval": ua.StatusCodes.BadUserAccessDenied,
    "plc": ua.StatusCodes.BadCommunicationError,
}


def _to_int(value) -> int | None:
    """Accept bool, int or a whole-number float; anything else is a type mismatch."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


class GatedSession(InternalSession):
    frontend: OpcUaFrontend

    async def write(self, params: ua.WriteParameters) -> list[ua.StatusCode]:
        if self.user is not None and self.user.role == UserRole.Admin:
            return await super().write(params)  # server-internal only; remote admin is disabled
        return [await self.frontend.client_write(self.client_id, wv) for wv in params.NodesToWrite]

    @property
    def client_id(self) -> str:
        peer = self.name  # asyncua names external sessions after the peer (host, port)
        return f"opcua:{peer[0]}:{peer[1]}" if isinstance(peer, tuple) else f"opcua:{peer}"

    async def read(self, params: ua.ReadParameters) -> list[ua.DataValue]:
        results = await super().read(params)
        if self.user is None or self.user.role != UserRole.Admin:
            unknown = [rv.NodeId.to_string() for rv, r in zip(params.NodesToRead, results)
                       if r.StatusCode is not None and r.StatusCode.value == ua.StatusCodes.BadNodeIdUnknown]
            if unknown:
                self.frontend.gate.probe(self.client_id, unknown)
        return results

    async def browse(self, params: ua.BrowseParameters) -> list[ua.BrowseResult]:
        results = await super().browse(params)
        if self.user is None or self.user.role != UserRole.Admin:
            unknown = [d.NodeId.to_string() for d, r in zip(params.NodesToBrowse, results)
                       if r.StatusCode is not None and r.StatusCode.value == ua.StatusCodes.BadNodeIdUnknown]
            if unknown:
                self.frontend.gate.probe(self.client_id, unknown)
        return results


class OpcUaFrontend:
    def __init__(self, gate: SafetyGate, endpoint: str = "opc.tcp://127.0.0.1:4840/safety-gate/",
                 refresh_s: float = 0.5, bind: str | None = None):
        """endpoint is the URL clients are told to use. On the Gate box that is the PLC's own
        address (the bridge redirects it here), which this machine cannot bind; bind
        ("host:port") is then where the server really listens."""
        self.gate = gate
        self.endpoint = endpoint
        self.bind = bind
        self.refresh_s = refresh_s
        self.server = Server()
        self.nodes: dict[ua.NodeId, str] = {}      # node id -> tag name
        self.vars: dict[str, object] = {}          # tag name -> asyncua Node
        self.vtypes: dict[str, ua.VariantType] = {}

    async def setup(self) -> None:
        await self.server.init()
        self.server.set_endpoint(self.endpoint)
        if self.bind:
            host, _, port = self.bind.rpartition(":")
            self.server.socket_address = (host or "0.0.0.0", int(port))
        self.server.set_server_name("Safety Gate (OPC UA)")
        self.server.set_security_policy([ua.SecurityPolicyType.NoSecurity])  # lab; Phase 2 adds certs
        self.server.allow_remote_admin(False)
        uri_ns = await self.server.register_namespace("urn:safety-gate:tank")
        folder = await self.server.nodes.objects.add_folder(uri_ns, "Plant")
        for name in self.gate.tags.names():
            t = self.gate.tags[name]
            if not t.opcua_node:
                continue
            nodeid = ua.NodeId.from_string(t.opcua_node)
            vtype = ua.VariantType.Boolean if t.table in ("coil", "discrete_input") else ua.VariantType.Int32
            initial = False if vtype == ua.VariantType.Boolean else 0
            var = await folder.add_variable(nodeid, name, ua.Variant(initial, vtype))
            if t.access == "write":
                await var.set_writable()
            if t.description:
                await var.write_attribute(ua.AttributeIds.Description,
                                          ua.DataValue(ua.Variant(ua.LocalizedText(t.description))))
            self.nodes[nodeid] = name
            self.vars[name] = var
            self.vtypes[name] = vtype
        # Every client session gets the gated write path.
        iserver = self.server.iserver
        frontend = self

        def create_session(name, user=None, external=False):
            s = GatedSession(iserver, iserver.aspace, iserver.subscription_service, name,
                             user=user or User(role=UserRole.Anonymous), external=external)
            s.frontend = frontend
            return s

        iserver.create_session = create_session

    async def client_write(self, client: str, wv: ua.WriteValue) -> ua.StatusCode:
        name = self.nodes.get(wv.NodeId)
        if name is None or wv.AttributeId != ua.AttributeIds.Value or wv.IndexRange:
            if name is None:
                self.gate.probe(client, [wv.NodeId.to_string()])
            self.gate._blocked(client, "opcua", str(wv.NodeId), None,
                               Decision.block("type", "DENY-DEFAULT", f"write to {wv.NodeId} attribute "
                                                              f"{wv.AttributeId} not allowed"))
            return ua.StatusCode(ua.StatusCodes.BadUserAccessDenied)
        value = _to_int(wv.Value.Value.Value if wv.Value and wv.Value.Value else None)
        if value is None:
            return ua.StatusCode(ua.StatusCodes.BadTypeMismatch)
        if not 0 <= value <= 65535:
            self.gate._blocked(client, "opcua", name, value,
                               Decision.block("rule", "RANGE", f"{name}={value} not a 16-bit value"))
            return ua.StatusCode(ua.StatusCodes.BadOutOfRange)
        d = await self.gate.write_tags(client, {name: value}, function="opcua")
        if not d.allowed:
            return ua.StatusCode(BLOCK_STATUS.get(d.check, ua.StatusCodes.BadUserAccessDenied))
        await self._show(name, value)
        return ua.StatusCode(ua.StatusCodes.Good)

    async def _show(self, name: str, value: int) -> None:
        var, vtype = self.vars[name], self.vtypes[name]
        v = bool(value) if vtype == ua.VariantType.Boolean else int(value)
        await var.write_value(ua.Variant(v, vtype))   # internal (admin) session

    async def refresh_loop(self) -> None:
        """Mirror the Gate's plant view into the OPC UA nodes. Stale state -> Bad quality."""
        while True:
            state = self.gate.state.fresh()
            for name, var in self.vars.items():
                if name in state:
                    await self._show(name, state[name])
                else:
                    await var.write_value(ua.DataValue(StatusCode=ua.StatusCode(ua.StatusCodes.BadNoCommunication)))
            await asyncio.sleep(self.refresh_s)

    async def run(self) -> None:
        await self.setup()
        async with self.server:
            log.info("OPC UA front-end on %s", self.endpoint)
            await self.refresh_loop()

