"""Stage 6: scan alarm (Modbus + OPC UA), unmapped-read policy, audit checkpoints."""
import asyncio
import copy
import sqlite3

from asyncua import Client as UaClient
from pymodbus.client import AsyncModbusTcpClient

from gate import modbus as mb
from gate.alarms.detector import AlarmDetector
from gate.approval.base import StaticApprover
from gate.audit.log import AuditLog
from gate.config import TagMap, load_yaml
from gate.proxy.modbus_proxy import SafetyGate
from plant.sim.tank_plc import TankPLC

TAGS = TagMap.load("config/tags.yaml")
RULES = load_yaml("config/rules.yaml")
PHYS = load_yaml("config/sim.yaml")["physics"]


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


# --- detector ---------------------------------------------------------------------------
def test_scan_alarm_counts_distinct_targets_once():
    clock = Clock()
    d = AlarmDetector({"max_probes": 3, "window_s": 60}, clock)
    assert d.observe_probe("c", ["hr:40", "hr:40", "hr:41"]) == []          # 2 distinct
    assert d.observe_probe("c", ["hr:42"]) == []                             # 3 distinct: at limit
    (msg,) = d.observe_probe("c", ["hr:43"])
    assert msg.startswith("ATTACK ALARM [scan] c: 4 unknown")
    assert d.observe_probe("c", ["hr:44"]) == []                             # fires once
    assert d.observe_probe("other", ["hr:40"]) == []                         # per client
    clock.t += 61
    assert d.observe_probe("c", []) == []                                    # window empties, re-armed
    assert not any(k == ("c", "scan") for k in d.active)


# --- Modbus -------------------------------------------------------------------------------
async def start(rules=RULES):
    plc = TankPLC(TAGS, PHYS)
    plc_srv = await asyncio.start_server(plc.serve_client, "127.0.0.1", 0)
    gate = SafetyGate(TAGS, rules, PHYS, ("127.0.0.1", plc_srv.sockets[0].getsockname()[1]),
                      AuditLog(":memory:"), approver=StaticApprover(False), poll_interval=0.1)
    gate_srv = await asyncio.start_server(gate.handle_client, "127.0.0.1", 0)
    port = gate_srv.sockets[0].getsockname()[1]
    poll = asyncio.create_task(gate.state.run())
    for _ in range(50):
        if gate.state.fresh():
            break
        await asyncio.sleep(0.05)
    return plc, gate, port, (plc_srv, gate_srv, poll)


async def stop(parts):
    plc_srv, gate_srv, poll = parts
    poll.cancel()
    plc_srv.close()
    gate_srv.close()


def alarms(gate):
    return [r[0] for r in gate.audit.db.execute("SELECT reason FROM events WHERE kind='alarm'")]


async def test_modbus_scan_raises_alarm_reads_still_allowed():
    plc, gate, port, parts = await start()
    c = AsyncModbusTcpClient("127.0.0.1", port=port)
    await c.connect()
    try:
        r = await c.read_coils(10, count=40)                 # 39 unmapped coils
        assert not r.isError()
        assert any("[scan]" in a for a in alarms(gate))
        row = gate.audit.db.execute("SELECT decision, rule_id FROM events WHERE kind='read'").fetchone()
        assert row == ("allowed", "UNMAPPED-READ")
        r = await c.read_input_registers(0, count=1)        # mapped read: not audited, no probe
        assert not r.isError()
        assert gate.audit.db.execute("SELECT COUNT(*) FROM events WHERE kind='read'").fetchone()[0] == 1
    finally:
        c.close()
        await stop(parts)


async def test_unmapped_reads_denied_by_policy():
    rules = copy.deepcopy(RULES)
    rules["reads"] = {"unmapped": "deny"}
    plc, gate, port, parts = await start(rules)
    c = AsyncModbusTcpClient("127.0.0.1", port=port)
    await c.connect()
    try:
        r = await c.read_holding_registers(40, count=1)
        assert r.isError() and r.exception_code == 2
        assert not (await c.read_holding_registers(0, count=2)).isError()   # both mapped
        row = gate.audit.db.execute("SELECT decision, rule_id FROM events WHERE kind='read'").fetchone()
        assert row == ("blocked", "UNMAPPED-READ")
    finally:
        c.close()
        await stop(parts)


async def test_unknown_function_code_is_a_probe():
    plc, gate, port, parts = await start()
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(mb.Frame(1, 1, bytes([8, 0, 0, 0xAB, 0xCD])).encode())   # FC 8 diagnostics
        await writer.drain()
        resp = await asyncio.wait_for(mb.read_frame(reader), 2)
        assert resp.pdu[0] == 0x88 and resp.pdu[1] == mb.ILLEGAL_FUNCTION
        client = next(iter(gate.alarms.probes))
        assert [t for _, t in gate.alarms.probes[client]] == ["function:8"]
    finally:
        writer.close()
        await stop(parts)


# --- OPC UA ---------------------------------------------------------------------------------
async def test_opcua_node_guessing_raises_scan_alarm():
    from tests.test_opcua import start as ua_start
    plc, gate, fe, url, plc_srv, tasks = await ua_start(approve=False)
    try:
        async with UaClient(url) as c:
            for i in range(25):
                try:
                    await c.get_node(f"ns=2;s=PLC.Hidden{i}").read_value()
                except Exception:
                    pass
            assert await c.get_node("ns=2;s=Tank.Level").read_value() is not None
        assert any("[scan]" in a and "opcua:" in a for a in alarms(gate))
    finally:
        for t in tasks:
            t.cancel()
        await fe.server.stop()
        plc_srv.close()


# --- audit checkpoints ------------------------------------------------------------------------
def make_log(tmp_path, n=12, every=5):
    log = AuditLog(tmp_path / "audit.sqlite", checkpoint_every=every)
    for i in range(n):
        log.record("c", "write", "allowed", tag="pump_cmd", value=i)
    return log


def test_checkpoints_written_and_check_ok(tmp_path):
    log = make_log(tmp_path)
    lines = (tmp_path / "audit.checkpoints").read_text().splitlines()
    assert len(lines) == 2                                        # after events 5 and 10
    ok, msg = log.check()
    assert ok and "through event 12" in msg and "2 checkpoint(s)" in msg


def test_truncating_newest_rows_detected(tmp_path):
    log = make_log(tmp_path)
    log.checkpoint()                                              # covers event 12
    log.close()
    db = sqlite3.connect(tmp_path / "audit.sqlite")
    db.execute("DELETE FROM events WHERE id > 9")                 # attacker hides the last rows
    db.commit()
    db.close()
    reopened = AuditLog(tmp_path / "audit.sqlite")
    assert reopened.verify()[0]                                   # the chain alone looks fine
    ok, msg = reopened.check()
    assert not ok and "newest rows were deleted" in msg


def test_rewritten_log_detected(tmp_path):
    log = make_log(tmp_path)
    log.close()
    db = sqlite3.connect(tmp_path / "audit.sqlite")
    db.execute("UPDATE events SET value='99' WHERE id=3")
    db.commit()
    db.close()
    ok, msg = AuditLog(tmp_path / "audit.sqlite").check()
    assert not ok and "chain broken at event id 3" in msg
