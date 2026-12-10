"""OPC UA front-end: an OPC UA client -> Gate checks -> simulated PLC (over Modbus)."""
import asyncio
import socket

import pytest
from asyncua import Client, ua

from gate.approval.base import StaticApprover
from gate.audit.log import AuditLog
from gate.config import TagMap, load_yaml
from gate.proxy.modbus_proxy import SafetyGate
from gate.proxy.opcua_frontend import OpcUaFrontend
from plant.sim.tank_plc import TankPLC

TAGS = TagMap.load("config/tags.yaml")
RULES = load_yaml("config/rules.yaml")
PHYS = load_yaml("config/sim.yaml")["physics"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def start(approve: bool):
    plc = TankPLC(TAGS, PHYS)
    plc_srv = await asyncio.start_server(plc.serve_client, "127.0.0.1", 0)
    plc_port = plc_srv.sockets[0].getsockname()[1]
    audit = AuditLog(":memory:")
    gate = SafetyGate(TAGS, RULES, PHYS, ("127.0.0.1", plc_port), audit,
                      approver=StaticApprover(approve), poll_interval=0.1, approval_timeout=1)
    url = f"opc.tcp://127.0.0.1:{free_port()}/safety-gate/"
    fe = OpcUaFrontend(gate, url, refresh_s=0.1)
    await fe.setup()
    await fe.server.start()
    tasks = [asyncio.create_task(gate.state.run()), asyncio.create_task(plc.physics_loop(0.05)),
             asyncio.create_task(fe.refresh_loop())]
    for _ in range(50):
        if gate.state.fresh():
            break
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.2)  # one refresh into the OPC UA nodes
    return plc, gate, fe, url, plc_srv, tasks


@pytest.fixture
async def lab():
    plc, gate, fe, url, plc_srv, tasks = await start(approve=False)
    client = Client(url)
    await client.connect()
    yield plc, gate, client
    await client.disconnect()
    for t in tasks:
        t.cancel()
    await fe.server.stop()
    plc_srv.close()


def node(client, tag):
    return client.get_node(TAGS[tag].opcua_node)


async def write(client, tag, value, vtype=ua.VariantType.Int32):
    """Returns the status code name ('Good' or the Bad code)."""
    try:
        await node(client, tag).write_value(ua.DataValue(ua.Variant(value, vtype)))
        return "Good"
    except ua.UaStatusCodeError as e:
        return type(e).__name__


async def test_read_mirrors_plant(lab):
    plc, _, client = lab
    assert await node(client, "tank_level").read_value() == plc.get("tank_level")
    assert await node(client, "plc_run").read_value() is True


async def test_safe_write_reaches_plc(lab):
    plc, _, client = lab
    assert await write(client, "level_setpoint", 80) == "Good"
    assert plc.get("level_setpoint") == 80
    assert await node(client, "level_setpoint").read_value() == 80


async def test_rule_violation_blocked(lab):
    plc, _, client = lab
    assert await write(client, "level_setpoint", 120) == "BadOutOfRange"
    assert plc.get("level_setpoint") == 70


async def test_rate_limit_blocked(lab):
    plc, _, client = lab
    assert await write(client, "pump_speed", 100) == "BadOutOfRange"
    assert plc.get("pump_speed") == 50


async def test_model_blocks_draining_low_tank(lab):
    plc, gate, client = lab
    plc.level = 10.0
    plc._sync_level()
    await asyncio.sleep(0.3)
    assert await write(client, "valve_cmd", True, ua.VariantType.Boolean) == "BadOutOfRange"
    assert plc.get("valve_cmd") == 0


async def test_plc_stop_needs_approval(lab):
    plc, _, client = lab
    assert await write(client, "plc_run", False, ua.VariantType.Boolean) == "BadUserAccessDenied"
    assert plc.get("plc_run") == 1


async def test_read_only_tag_not_writable(lab):
    plc, _, client = lab
    assert await write(client, "tank_level", 5) == "BadNotWritable"


async def test_bad_values_refused(lab):
    plc, _, client = lab
    assert await write(client, "level_setpoint", -1) == "BadOutOfRange"
    assert await write(client, "level_setpoint", 75.5, ua.VariantType.Double) == "BadTypeMismatch"
    assert plc.get("level_setpoint") == 70


async def test_other_nodes_and_attributes_denied(lab):
    _, _, client = lab
    ns_array = client.get_node(ua.NodeId(ua.ObjectIds.Server_NamespaceArray))
    with pytest.raises(ua.UaStatusCodeError):
        await ns_array.write_value(ua.Variant(["x"], ua.VariantType.String))
    with pytest.raises(ua.UaStatusCodeError):
        await node(client, "level_setpoint").write_attribute(
            ua.AttributeIds.DisplayName, ua.DataValue(ua.Variant(ua.LocalizedText("pwned"))))


async def test_remote_admin_login_cannot_bypass():
    plc, gate, fe, url, plc_srv, tasks = await start(approve=False)
    client = Client(url)
    client.set_user("admin")
    client.set_password("anything")
    try:
        await client.connect()
        assert await write(client, "level_setpoint", 120) == "BadOutOfRange"
        assert plc.get("level_setpoint") == 70
        await client.disconnect()
    finally:
        for t in tasks:
            t.cancel()
        await fe.server.stop()
        plc_srv.close()
    assert plc.get("level_setpoint") == 70


async def test_plc_stop_allowed_with_approval():
    plc, gate, fe, url, plc_srv, tasks = await start(approve=True)
    client = Client(url)
    await client.connect()
    try:
        assert await write(client, "plc_run", False, ua.VariantType.Boolean) == "Good"
        assert plc.get("plc_run") == 0
    finally:
        await client.disconnect()
        for t in tasks:
            t.cancel()
        await fe.server.stop()
        plc_srv.close()


async def test_audit_records_opcua_client(lab):
    _, gate, client = lab
    await write(client, "level_setpoint", 80)
    await write(client, "level_setpoint", 120)
    rows = gate.audit.db.execute(
        "SELECT client, function, decision, rule_id FROM events WHERE kind='write' ORDER BY id").fetchall()
    assert rows[0][0].startswith("opcua:127.0.0.1:") and rows[0][1] == "opcua" and rows[0][2] == "allowed"
    assert rows[1][2] == "blocked" and rows[1][3] == "R1"
    assert gate.audit.verify()[0]
