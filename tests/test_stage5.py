"""Stage 5: approval queue, re-check after approval, trend watch, WAL audit log."""
import asyncio
import copy
import time

import pytest
from pymodbus.client import AsyncModbusTcpClient

from gate.approval.base import ApprovalRequest
from gate.approval.queue import ApprovalQueue, QueueApprover
from gate.audit.log import AuditLog
from gate.config import TagMap, load_yaml
from gate.proxy.modbus_proxy import SafetyGate
from plant.sim.tank_plc import TankPLC

TAGS = TagMap.load("config/tags.yaml")
RULES = load_yaml("config/rules.yaml")
PHYS = load_yaml("config/sim.yaml")["physics"]


async def start(tmp_path, rules=RULES, timeout=2.0):
    plc = TankPLC(TAGS, PHYS)
    plc_srv = await asyncio.start_server(plc.serve_client, "127.0.0.1", 0)
    queue = ApprovalQueue(tmp_path / "approvals.sqlite")
    gate = SafetyGate(TAGS, rules, PHYS, ("127.0.0.1", plc_srv.sockets[0].getsockname()[1]),
                      AuditLog(tmp_path / "audit.sqlite"), approver=QueueApprover(queue, timeout, poll_s=0.05),
                      poll_interval=0.1, approval_timeout=timeout)
    gate_srv = await asyncio.start_server(gate.handle_client, "127.0.0.1", 0)
    tasks = [asyncio.create_task(gate.state.run()), asyncio.create_task(plc.physics_loop(0.05)),
             asyncio.create_task(gate.watch_trend(0.1))]
    for _ in range(50):
        if gate.state.fresh():
            break
        await asyncio.sleep(0.05)
    client = AsyncModbusTcpClient("127.0.0.1", port=gate_srv.sockets[0].getsockname()[1], timeout=10)
    await client.connect()
    return plc, gate, queue, client, (plc_srv, gate_srv), tasks


@pytest.fixture
async def lab(tmp_path):
    plc, gate, queue, client, servers, tasks = await start(tmp_path)
    yield plc, gate, queue, client
    client.close()
    for t in tasks:
        t.cancel()
    for s in servers:
        s.close()


async def answer(queue, approve, delay=0.2):
    """Act as the operator: wait for a pending request, then answer it."""
    for _ in range(100):
        pending = queue.pending()
        if pending:
            await asyncio.sleep(delay)
            assert queue.decide(pending[0].id, approve, "tester")
            return pending[0]
        await asyncio.sleep(0.05)
    raise AssertionError("no approval request appeared")


def audit_reasons(gate, kind="alarm"):
    return [r[0] for r in gate.audit.db.execute("SELECT reason FROM events WHERE kind=?", (kind,))]


async def test_operator_approves_plc_stop(lab):
    plc, gate, queue, client = lab
    write, req = await asyncio.gather(client.write_coil(10, False), answer(queue, True))
    assert not write.isError() and plc.get("plc_run") == 0
    assert req.changes == {"plc_run": 0} and req.prediction.startswith("tank_level stays")
    assert queue.get(req.id).status == "approved" and queue.get(req.id).decided_by == "tester"


async def test_operator_denies(lab):
    plc, gate, queue, client = lab
    write, req = await asyncio.gather(client.write_coil(10, False), answer(queue, False))
    assert write.isError() and plc.get("plc_run") == 1
    assert queue.get(req.id).status == "denied"


async def test_no_answer_expires_and_denies(lab):
    plc, gate, queue, client = lab
    t0 = time.monotonic()
    write = await client.write_coil(10, False)
    assert write.isError() and plc.get("plc_run") == 1 and time.monotonic() - t0 >= 1.9
    (a,) = queue.recent(1)
    assert a.status == "expired"
    assert not queue.decide(a.id, True, "late")          # a late answer does not count


async def test_approved_write_rechecked_on_fresh_state(tmp_path):
    rules = copy.deepcopy(RULES)
    rules["approval_required"] = ["plc_run", "valve_cmd"]   # valve also needs a human here
    plc, gate, queue, client, servers, tasks = await start(tmp_path, rules, timeout=5)
    try:
        async def operator():
            pending = None
            while not pending:
                pending = queue.pending()
                await asyncio.sleep(0.05)
            plc.level = 12.0                 # while the human reads the message, the tank drains
            plc.set("pump_cmd", 0)
            plc._sync_level()
            await asyncio.sleep(0.4)         # the Gate's poller sees it
            queue.decide(pending[0].id, True, "tester")

        write, _ = await asyncio.gather(client.write_coil(1, True), operator())
        assert write.isError() and plc.get("valve_cmd") == 0
        blocked = gate.audit.db.execute(
            "SELECT reason FROM events WHERE decision='blocked' AND kind='write'").fetchone()[0]
        assert blocked.startswith("approved, but no longer safe")
    finally:
        client.close()
        for t in tasks:
            t.cancel()
        for s in servers:
            s.close()


async def test_trend_alarm_for_change_outside_the_gate(lab):
    plc, gate, queue, client = lab
    plc.reset(level=12, valve_cmd=1, pump_cmd=0)   # someone at the local panel opens the valve
    for _ in range(40):
        if any("PLANT TRENDING UNSAFE" in r for r in audit_reasons(gate)):
            break
        await asyncio.sleep(0.05)
    assert any("PLANT TRENDING UNSAFE" in r and "falls to" in r for r in audit_reasons(gate))
    plc.set("valve_cmd", 0)
    for _ in range(40):
        if "plant trend back inside safe range" in audit_reasons(gate):
            break
        await asyncio.sleep(0.05)
    assert "plant trend back inside safe range" in audit_reasons(gate)
    assert sum("PLANT TRENDING UNSAFE" in r for r in audit_reasons(gate)) == 1   # raised once


async def test_stale_state_alarm(tmp_path):
    plc, gate, queue, client, servers, tasks = await start(tmp_path)
    try:
        tasks[0].cancel()                     # the poller stops: no fresh plant data
        for _ in range(60):
            if any("PLANT STATE STALE" in r for r in audit_reasons(gate)):
                break
            await asyncio.sleep(0.1)
        assert any("PLANT STATE STALE" in r for r in audit_reasons(gate))
    finally:
        client.close()
        for t in tasks:
            t.cancel()
        for s in servers:
            s.close()


def test_queue_contract(tmp_path):
    q = ApprovalQueue(tmp_path / "a.sqlite")
    rid = q.submit(ApprovalRequest("c", {"plc_run": 0}, {"plc_run": 1}, "stays 50%"), timeout=30)
    (p,) = q.pending()
    assert p.id == rid and p.changes == {"plc_run": 0} and p.prediction == "stays 50%"
    assert q.decide(rid, False, "bob", "no") and not q.decide(rid, True, "bob")
    assert q.get(rid).status == "denied" and q.get(rid).note == "no"
    assert (tmp_path / "a.sqlite").stat().st_mode & 0o077 == 0     # owner-only file


def test_audit_log_uses_wal(tmp_path):
    log = AuditLog(tmp_path / "audit.sqlite")
    assert log.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
