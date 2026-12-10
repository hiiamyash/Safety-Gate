"""Operator controls (gate/control.py): protection switch and operator rules that only tighten."""
import asyncio
import json

import pytest
from pymodbus.client import AsyncModbusTcpClient

from gate import control
from gate.approval.base import StaticApprover
from gate.audit.log import AuditLog
from gate.config import TagMap, load_yaml
from gate.proxy.modbus_proxy import SafetyGate
from plant.sim.tank_plc import TankPLC

TAGS = TagMap.load("config/tags.yaml")
RULES = load_yaml("config/rules.yaml")
PHYS = load_yaml("config/sim.yaml")["physics"]


# ------------------------------------------------------------------ validate and merge

def test_validate_refuses_bad_input():
    ok = control.validate({"mode": "monitor", "rules": {"tags": {"level_setpoint": {"max": 80}}}}, TAGS)
    assert ok["mode"] == "monitor"
    bad = [
        {"mode": "off"},
        {"rules": {"tags": {"tank_level": {"max": 50}}}},              # read-only tag
        {"rules": {"tags": {"nope": {"max": 50}}}},                    # unknown tag
        {"rules": {"tags": {"level_setpoint": {"max": -1}}}},          # out of register range
        {"rules": {"tags": {"level_setpoint": {"script": 1}}}},         # unknown key
        {"rules": {"interlocks": [{"id": "R1", "deny": "pump_cmd == 1"}]}},       # not an OP- id
        {"rules": {"interlocks": [{"id": "OP-1", "deny": "open('x')"}]}},        # not an expression
        {"rules": {"approval_required": ["tank_level"]}},
    ]
    for b in bad:
        with pytest.raises(control.ControlError):
            control.validate(b, TAGS)


def test_merge_only_tightens():
    extra = {"tags": {"level_setpoint": {"min": 0, "max": 99}, "dose_setpoint": {"max": 120, "max_rate_per_min": 50}},
             "interlocks": [{"id": "OP-1", "deny": "pump_cmd == 1"}], "approval_required": ["pump_cmd"]}
    m = control.merge(RULES, extra)
    base = RULES["tags"]
    # looser values are ignored, stricter ones win
    assert m["tags"]["level_setpoint"]["max"] == base["level_setpoint"]["max"]
    assert m["tags"]["level_setpoint"]["min"] == base["level_setpoint"]["min"]
    assert m["tags"]["dose_setpoint"]["max"] == 120
    assert m["tags"]["dose_setpoint"]["max_rate_per_min"] == base["dose_setpoint"]["max_rate_per_min"]
    # engineering interlocks and approvals stay; operator ones are added
    assert {i["id"] for i in RULES["interlocks"]} < {i["id"] for i in m["interlocks"]}
    assert "pump_cmd" in m["approval_required"] and set(RULES.get("approval_required", [])) <= set(m["approval_required"])
    assert RULES["tags"]["dose_setpoint"].get("operator") is None      # the base rules are not changed


def test_invalid_file_means_enforce(tmp_path):
    p = tmp_path / "gate_control.json"
    p.write_text(json.dumps({"mode": "monitor", "rules": {"tags": {"tank_level": {"max": 1}}}}))
    c = control.Control(p, TAGS)
    c.refresh()
    assert not c.monitor                       # a broken file never turns protection off
    p.write_text("{not json")
    assert not control.Control(p, TAGS).monitor


# ------------------------------------------------------------------ the Gate itself

async def start(tmp_path):
    plc = TankPLC(TAGS, PHYS)
    plc_srv = await asyncio.start_server(plc.serve_client, "127.0.0.1", 0)
    audit = AuditLog(":memory:")
    ctl = tmp_path / "gate_control.json"
    gate = SafetyGate(TAGS, RULES, PHYS, ("127.0.0.1", plc_srv.sockets[0].getsockname()[1]), audit,
                      approver=StaticApprover(False), poll_interval=0.1, approval_timeout=2, control_path=ctl)
    gate_srv = await asyncio.start_server(gate.handle_client, "127.0.0.1", 0)
    tasks = [asyncio.create_task(gate.state.run()), asyncio.create_task(plc.physics_loop(0.05))]
    for _ in range(50):
        if gate.state.fresh():
            break
        await asyncio.sleep(0.05)
    client = AsyncModbusTcpClient("127.0.0.1", port=gate_srv.sockets[0].getsockname()[1])
    await client.connect()
    return plc, gate, audit, client, ctl, (plc_srv, gate_srv), tasks


async def stop(client, servers, tasks):
    client.close()
    for t in tasks:
        t.cancel()
    for s in servers:
        s.close()


def events(audit, decision):
    return audit.db.execute("select tag, rule_id, reason from events where decision = ?", (decision,)).fetchall()


async def switch(ctl, doc):
    control.write(ctl, control.validate(doc, TAGS))
    await asyncio.sleep(0.4)            # the Gate re-reads the file at most every 0.25 s


async def test_protection_off_passes_but_audits(tmp_path):
    plc, gate, audit, client, ctl, servers, tasks = await start(tmp_path)
    try:
        r = await client.write_register(1, 120)
        assert r.isError() and plc.get("level_setpoint") != 120
        await switch(ctl, {"mode": "monitor"})
        r = await client.write_register(1, 120)
        assert not r.isError() and plc.get("level_setpoint") == 120
        by = events(audit, "bypassed")
        assert by and by[-1][1] == "R1" and "PROTECTION OFF" in by[-1][2]
        # approval is skipped too: stopping the PLC goes straight through
        r = await client.write_coil(10, False)
        assert not r.isError() and plc.get("plc_run") == 0
        await switch(ctl, {"mode": "enforce"})
        r = await client.write_register(1, 125)
        assert r.isError() and plc.get("level_setpoint") == 120
        assert any("protection" in (x[2] or "").lower() for x in
                   audit.db.execute("select tag, rule_id, reason from events where kind = 'control'").fetchall())
    finally:
        await stop(client, servers, tasks)


async def test_operator_rule_takes_effect(tmp_path):
    plc, gate, audit, client, ctl, servers, tasks = await start(tmp_path)
    try:
        assert not (await client.write_register(1, 85)).isError()
        await switch(ctl, {"rules": {"tags": {"level_setpoint": {"max": 80}},
                                     "interlocks": [{"id": "OP-1", "deny": "level_setpoint > 70 and pump_speed > 60",
                                                     "reason": "test"}]}})
        assert (await client.write_register(1, 84)).isError()
        assert events(audit, "blocked")[-1][1] == "R1"
        assert not (await client.write_register(1, 75)).isError()
        await switch(ctl, {})
        assert not (await client.write_register(1, 84)).isError()     # rule removed: back to the engineering limit
    finally:
        await stop(client, servers, tasks)
