"""End to end: pymodbus client -> Safety Gate -> simulated PLC."""
import asyncio

import pytest
from pymodbus.client import AsyncModbusTcpClient

from gate.approval.base import StaticApprover
from gate.audit.log import AuditLog
from gate.config import TagMap, load_yaml
from gate.proxy.modbus_proxy import SafetyGate
from plant.sim.tank_plc import TankPLC

TAGS = TagMap.load("config/tags.yaml")
RULES = load_yaml("config/rules.yaml")
PHYS = load_yaml("config/sim.yaml")["physics"]


async def start(approve: bool):
    plc = TankPLC(TAGS, PHYS)
    plc_srv = await asyncio.start_server(plc.serve_client, "127.0.0.1", 0)
    plc_port = plc_srv.sockets[0].getsockname()[1]
    audit = AuditLog(":memory:")
    gate = SafetyGate(TAGS, RULES, PHYS, ("127.0.0.1", plc_port), audit,
                      approver=StaticApprover(approve), poll_interval=0.1, approval_timeout=2)
    gate_srv = await asyncio.start_server(gate.handle_client, "127.0.0.1", 0)
    gate_port = gate_srv.sockets[0].getsockname()[1]
    tasks = [asyncio.create_task(gate.state.run()), asyncio.create_task(plc.physics_loop(0.05))]
    for _ in range(50):
        if gate.state.fresh():
            break
        await asyncio.sleep(0.05)
    client = AsyncModbusTcpClient("127.0.0.1", port=gate_port)
    await client.connect()
    return plc, gate, client, (plc_srv, gate_srv), tasks


async def stop(client, servers, tasks):
    client.close()
    for t in tasks:
        t.cancel()
    for s in servers:
        s.close()


@pytest.fixture
async def lab():
    plc, gate, client, servers, tasks = await start(approve=False)
    yield plc, gate, client
    await stop(client, servers, tasks)


async def test_reads_pass_through(lab):
    plc, gate, client = lab
    r = await client.read_input_registers(0, count=1)
    assert not r.isError() and r.registers[0] == plc.get("tank_level")


async def test_safe_setpoint_reaches_plc(lab):
    plc, gate, client = lab
    r = await client.write_register(1, 80)
    assert not r.isError() and plc.get("level_setpoint") == 80


async def test_overflow_setpoint_blocked_before_plc(lab):
    plc, gate, client = lab
    r = await client.write_register(1, 120)
    assert r.isError() and r.exception_code == 3
    assert plc.get("level_setpoint") == 70


async def test_unmapped_write_blocked(lab):
    plc, gate, client = lab
    r = await client.write_register(40, 1)
    assert r.isError() and r.exception_code == 2


async def test_plc_stop_denied_without_approval(lab):
    plc, gate, client = lab
    r = await client.write_coil(10, False)
    assert r.isError() and plc.get("plc_run") == 1


async def test_plc_stop_allowed_with_approval():
    plc, gate, client, servers, tasks = await start(approve=True)
    try:
        r = await client.write_coil(10, False)
        assert not r.isError() and plc.get("plc_run") == 0
    finally:
        await stop(client, servers, tasks)


async def test_model_blocks_draining_low_tank(lab):
    plc, gate, client = lab
    plc.level = 12.0
    plc.set("pump_cmd", 0)                 # nothing refills the tank
    plc._sync_level()
    await asyncio.sleep(0.3)               # let the Gate's poller see the new level
    r = await client.write_coil(1, True)
    assert r.isError() and plc.get("valve_cmd") == 0


async def test_rapid_blocked_writes_raise_alarm(lab):
    plc, gate, client = lab
    for _ in range(7):
        await client.write_register(1, 99)
    rows = gate.audit.db.execute("SELECT reason FROM events WHERE kind='alarm'").fetchall()
    assert rows and "ATTACK ALARM" in rows[0][0]
    assert gate.audit.verify() == (True, None)
