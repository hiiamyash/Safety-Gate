"""Modbus/TCP Safety Gate proxy.

AI agents (and anything else) connect here instead of to the PLC. Reads pass
through. Every write goes through the four checks (build-plan.md Section 3a):

  type (deny by default) -> rules -> simulate before acting -> human approval

Blocked writes get a Modbus exception response, so the client sees a normal
protocol error and the PLC never receives the command.
"""
from __future__ import annotations

import asyncio
import itertools
import logging
import struct
import time
from pathlib import Path

from gate import modbus as mb
from gate.alarms.detector import AlarmDetector
from gate.approval.base import ApprovalRequest, Approver, DenyApprover, ask
from gate.audit.log import AuditLog
from gate.config import TagMap
from gate.control import Control, merge
from gate.model.tank import check_write, describe, predict_worst
from gate.rules.engine import Decision, RuleEngine

log = logging.getLogger("gate.proxy")

TABLE_FC = {"coil": mb.READ_COILS, "discrete_input": mb.READ_DISCRETE_INPUTS,
            "holding_register": mb.READ_HOLDING_REGISTERS, "input_register": mb.READ_INPUT_REGISTERS}


class PlantState:
    """Keeps the Gate's own view of the plant by polling the PLC (read-only)."""

    def __init__(self, tags: TagMap, host: str, port: int, interval: float):
        self.tags, self.host, self.port, self.interval = tags, host, port, interval
        self.values: dict[str, int] = {}
        self.updated = 0.0
        self.on_poll = None   # called with every fresh set of values (the rule engine's rate history)
        self._tid = itertools.count(1)
        self._groups: dict[str, tuple[int, int]] = {}
        for t in tags.by_name.values():
            lo, hi = self._groups.get(t.table, (t.address, t.address))
            self._groups[t.table] = (min(lo, t.address), max(hi, t.address))

    def fresh(self) -> dict[str, int]:
        """Current values, or {} if the last successful poll is too old (fail closed)."""
        if time.monotonic() - self.updated > max(3 * self.interval, 2.0):
            return {}
        return dict(self.values)

    def apply(self, changes: dict[str, int]) -> None:
        self.values.update(changes)

    async def poll_once(self, reader, writer) -> None:
        new = {}
        for table, (lo, hi) in self._groups.items():
            fc, count = TABLE_FC[table], hi - lo + 1
            writer.write(mb.Frame(next(self._tid) & 0xFFFF, 1, mb.read_request(fc, lo, count)).encode())
            await writer.drain()
            resp = await asyncio.wait_for(mb.read_frame(reader), 2.0)
            if resp is None:
                raise ConnectionError("PLC closed connection")
            vals = mb.parse_read_response(fc, resp.pdu, count)
            for t in self.tags.by_name.values():
                if t.table == table:
                    new[t.name] = vals[t.address - lo]
        self.values = new
        self.updated = time.monotonic()
        if self.on_poll:
            self.on_poll(new)

    async def run(self) -> None:
        while True:
            try:
                reader, writer = await asyncio.open_connection(self.host, self.port)
                try:
                    while True:
                        await self.poll_once(reader, writer)
                        await asyncio.sleep(self.interval)
                finally:
                    writer.close()
            except (TimeoutError, OSError, mb.FrameError, ConnectionError) as exc:
                log.warning("state poll failed: %s", exc)
                await asyncio.sleep(1.0)


class SafetyGate:
    def __init__(self, tags: TagMap, rules: dict, physics: dict, plant: tuple[str, int],
                 audit: AuditLog, approver: Approver | None = None, poll_interval: float = 0.5,
                 approval_timeout: float = 60.0, control_path: Path | None = None):
        self.tags = tags
        self.rules = rules
        self.base_rules = rules                 # engineering rules; operator rules only tighten them
        self.control = Control(control_path, tags)
        self.physics = physics
        self.plant = plant
        self.engine = RuleEngine(tags, rules)
        self.alarms = AlarmDetector(rules.get("alarms", {}))
        self.audit = audit
        self.approver = approver or DenyApprover()
        self.approval_timeout = approval_timeout
        self.state = PlantState(tags, plant[0], plant[1], poll_interval)
        self.state.on_poll = self._on_poll
        self.write_lock = asyncio.Lock()
        # reads of addresses outside the tag map: "allow" (default, but counted as probing) or "deny"
        self.unmapped_reads = (rules.get("reads") or {}).get("unmapped", "allow")
        self._up = None                      # upstream link for non-Modbus front-ends
        self._up_tid = itertools.count(1)

    # decision pipeline --------------------------------------------------------
    MODEL_TAGS = ("tank_level", "plc_run", "pump_cmd", "valve_cmd", "pump_speed", "level_setpoint")

    def _checks(self, items: list[tuple[str, int, int]], state: dict[str, int]) -> Decision:
        """Checks 1-3 (type, rules, model) on one snapshot of plant state."""
        d = self.engine.evaluate(items, state)
        if not d.allowed:
            return d
        if d.needs_simulation:
            if not all(k in state for k in self.MODEL_TAGS):
                return Decision.block("model", "SIM", "plant state unknown; failing closed")
            reason = check_write(state, d.changes, self.physics, self.rules["simulation"])
            if reason:
                return Decision.block("model", "SIM", reason)
        return d

    # operator controls (gate/control.py) ------------------------------------
    def _on_poll(self, values: dict[str, int]) -> None:
        self.engine.observe(values)
        self.sync_control()

    def sync_control(self) -> None:
        """Pick up a changed control file: protection mode and operator rules. Audited."""
        msgs = self.control.refresh()
        if not msgs:
            return
        merged = merge(self.base_rules, self.control.state["rules"])
        try:
            engine = RuleEngine(self.tags, merged, clock=self.engine.clock)
        except ValueError as exc:                   # validated already; belt and braces
            engine = RuleEngine(self.tags, self.base_rules, clock=self.engine.clock)
            msgs.append(f"operator rules not applied: {exc}")
        engine.history = self.engine.history       # keep the rate-limit memory
        self.engine = engine
        self.rules = {**merged, "simulation": self.base_rules["simulation"]}
        for m in msgs:
            log.warning("CONTROL %s", m)
            self.audit.record("operator", "control", "info", check="control", reason=m)

    def _bypass(self, items: list[tuple[str, int, int]], d: Decision) -> Decision:
        """Protection OFF: pass the command, remembering what the checks said."""
        if d.allowed and not d.needs_approval:
            return d
        changes = {}
        for table, addr, value in items:
            tag = self.tags.lookup(table, addr)
            if tag is not None:
                changes[tag.name] = value
        check, rule, why = ((d.check, d.rule_id, d.reason) if not d.allowed
                            else ("approval", "APPROVAL", "needs an operator's approval"))
        return Decision(True, check, rule, why, changes=changes, bypassed=f"[{check} check, {rule}] {why}")

    async def decide(self, client: str, items: list[tuple[str, int, int]]) -> Decision:
        self.sync_control()
        if self.control.monitor:
            return self._bypass(items, self._checks(items, self.state.fresh()))
        state = self.state.fresh()
        d = self._checks(items, state)
        if not d.allowed or not d.needs_approval:
            return d
        prediction = (describe(state, d.changes, self.physics, self.rules["simulation"])
                      if all(k in state for k in self.MODEL_TAGS) else "plant state unknown")
        req = ApprovalRequest(client, d.changes, state, prediction)
        if not await ask(self.approver, req, self.approval_timeout):
            self.audit.record(client, "approval", "blocked", value=d.changes, check="approval",
                              rule_id="APPROVAL", reason="operator denied or no answer")
            return Decision.block("approval", "APPROVAL", "operator denied or no answer")
        self.audit.record(client, "approval", "allowed", value=d.changes, check="approval",
                          rule_id="APPROVAL", reason="operator approved")
        # The human answered about the plant as it was; check again on the plant as it is.
        again = self._checks(items, self.state.fresh())
        if not again.allowed:
            return Decision.block(again.check, again.rule_id, f"approved, but no longer safe: {again.reason}")
        again.needs_approval = False
        return again

    # connection handling ----------------------------------------------------
    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        client = f"{peer[0]}:{peer[1]}" if peer else "unknown"
        try:
            up_r, up_w = await asyncio.open_connection(*self.plant)
        except OSError as exc:
            log.error("cannot reach PLC %s: %s", self.plant, exc)
            writer.close()
            return
        try:
            while (frame := await mb.read_frame(reader)) is not None:
                resp = await self.process(client, frame, up_r, up_w)
                writer.write(resp.encode())
                await writer.drain()
        except mb.FrameError as exc:
            self.audit.record(client, "unknown", "blocked", check="type", rule_id="MALFORMED", reason=str(exc))
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            up_w.close()
            writer.close()

    async def forward(self, frame: mb.Frame, up_r, up_w) -> mb.Frame:
        up_w.write(frame.encode())
        await up_w.drain()
        resp = await asyncio.wait_for(mb.read_frame(up_r), 5.0)
        if resp is None:
            raise ConnectionError("PLC closed connection")
        return resp

    async def process(self, client: str, frame: mb.Frame, up_r, up_w) -> mb.Frame:
        fc = frame.function_code
        try:
            kind, info = mb.decode_request(frame.pdu)
        except mb.FrameError as exc:
            self._blocked(client, fc, None, None, Decision.block("type", "MALFORMED", str(exc)))
            return mb.Frame(frame.transaction_id, frame.unit_id, mb.exception_pdu(fc, mb.ILLEGAL_DATA_VALUE))

        if kind == "read":
            table, addr, count = info
            unmapped = [f"{table}:{a}" for a in range(addr, addr + count) if self.tags.lookup(table, a) is None]
            if unmapped:
                where = f"{table} {addr}..{addr + count - 1}"
                self.probe(client, unmapped)
                if self.unmapped_reads == "deny":
                    self.audit.record(client, "read", "blocked", function=fc, tag=where, check="type",
                                      rule_id="UNMAPPED-READ", reason=f"read of unmapped {where}")
                    for msg in self.alarms.observe(client, write=False, blocked=True):
                        self._alarm(client, msg)
                    return mb.Frame(frame.transaction_id, frame.unit_id,
                                    mb.exception_pdu(fc, mb.ILLEGAL_DATA_ADDRESS))
                self.audit.record(client, "read", "allowed", function=fc, tag=where,
                                  rule_id="UNMAPPED-READ", reason=f"read includes {len(unmapped)} unmapped address(es)")
            return await self.forward(frame, up_r, up_w)

        if kind == "unknown":
            self.probe(client, [f"function:{fc}"])
            d = Decision.block("type", "DENY-DEFAULT", f"function code {fc} not allowed")
            self._blocked(client, fc, None, None, d)
            return mb.Frame(frame.transaction_id, frame.unit_id, mb.exception_pdu(fc, mb.ILLEGAL_FUNCTION))

        async with self.write_lock:
            d = await self.decide(client, info.items)
            tag_desc = ",".join(f"{t}:{a}" for t, a, _ in info.items)
            if not d.allowed:
                if d.rule_id == "DENY-DEFAULT":
                    self.probe(client, [f"{t}:{a}" for t, a, _ in info.items if self.tags.lookup(t, a) is None])
                self._blocked(client, fc, tag_desc, [v for *_, v in info.items], d)
                code = mb.ILLEGAL_DATA_ADDRESS if d.check == "type" else mb.ILLEGAL_DATA_VALUE
                return mb.Frame(frame.transaction_id, frame.unit_id, mb.exception_pdu(fc, code))
            resp = await self.forward(frame, up_r, up_w)
            ok = not (resp.pdu and resp.pdu[0] & 0x80)
            self._after_write(client, fc, d, ok, "" if ok else f"PLC exception {resp.pdu[1:2].hex()}")
            return resp

    # protocol-neutral write path (used by the OPC UA front-end) ---------------
    async def write_tags(self, client: str, changes: dict[str, int], function: str = "opcua") -> Decision:
        """Run the four checks on tag writes and, if allowed, send them to the PLC.

        Returns the Decision. A PLC-side failure comes back as a blocked Decision with
        check "plc", so the caller can map it to its own protocol error.
        """
        items = []
        for name, value in changes.items():
            t = self.tags.by_name.get(name)
            if t is None:
                d = Decision.block("type", "DENY-DEFAULT", f"unknown tag '{name}'")
                self._blocked(client, function, name, value, d)
                return d
            items.append((t.table, t.address, int(value)))
        async with self.write_lock:
            d = await self.decide(client, items)
            if not d.allowed:
                self._blocked(client, function, ",".join(changes), changes, d)
                return d
            try:
                for table, addr, value in items:
                    await self._upstream_write(table, addr, value)
            except (TimeoutError, OSError, ConnectionError, mb.FrameError, RuntimeError) as exc:
                self._close_upstream()
                self._after_write(client, function, d, False, f"PLC write failed: {exc}")
                return Decision.block("plc", "PLC", f"PLC write failed: {exc}")
            self._after_write(client, function, d, True, "")
            return d

    async def _upstream_write(self, table: str, addr: int, value: int) -> None:
        if self._up is None:
            self._up = await asyncio.wait_for(asyncio.open_connection(*self.plant), 3.0)
        reader, writer = self._up
        if table == "coil":
            pdu = struct.pack(">BHH", mb.WRITE_SINGLE_COIL, addr, 0xFF00 if value else 0)
        elif table == "holding_register":
            pdu = struct.pack(">BHH", mb.WRITE_SINGLE_REGISTER, addr, value)
        else:
            raise RuntimeError(f"{table} is not writable")
        writer.write(mb.Frame(next(self._up_tid) & 0xFFFF, 1, pdu).encode())
        await writer.drain()
        resp = await asyncio.wait_for(mb.read_frame(reader), 5.0)
        if resp is None:
            raise ConnectionError("PLC closed connection")
        if resp.pdu and resp.pdu[0] & 0x80:
            raise RuntimeError(f"PLC exception {resp.pdu[1:2].hex()}")

    def _close_upstream(self) -> None:
        if self._up is not None:
            self._up[1].close()
            self._up = None

    def _after_write(self, client: str, function, d: Decision, ok: bool, reason: str) -> None:
        if ok:
            self.engine.commit(d.changes)
            self.state.apply(d.changes)
        if d.bypassed and ok:
            log.warning("BYPASSED %s fc=%s %s: %s", client, function, d.changes, d.bypassed)
            self.audit.record(client, "write", "bypassed", function=function, tag=",".join(d.changes) or None,
                              value=d.changes, check=d.check, rule_id=d.rule_id,
                              reason=f"PROTECTION OFF, would have blocked: {d.bypassed}")
        else:
            self.audit.record(client, "write", "allowed" if ok else "plc_error", function=function,
                              tag=",".join(d.changes), value=d.changes, reason=reason)
        for msg in self.alarms.observe(client, write=True, blocked=False):
            self._alarm(client, msg)

    def _blocked(self, client, fc, tag, value, d: Decision) -> None:
        log.warning("BLOCKED %s fc=%s %s: [%s/%s] %s", client, fc, tag, d.check, d.rule_id, d.reason)
        self.audit.record(client, "write" if tag else "unknown", "blocked", function=fc, tag=tag,
                          value=value, check=d.check, rule_id=d.rule_id, reason=d.reason)
        for msg in self.alarms.observe(client, write=True, blocked=True):
            self._alarm(client, msg)

    def probe(self, client: str, targets: list[str]) -> None:
        """Count probes of unknown addresses/nodes/function codes; raise the scan alarm."""
        for msg in self.alarms.observe_probe(client, targets):
            self._alarm(client, msg)

    def _alarm(self, client: str, msg: str) -> None:
        log.error(msg)
        self.audit.record(client, "alarm", "info", reason=msg)

    async def serve(self, host: str, port: int) -> None:
        server = await asyncio.start_server(self.handle_client, host, port)
        log.info("Safety Gate listening on %s:%d -> PLC %s:%d", host, port, *self.plant)
        async with server:
            await asyncio.gather(server.serve_forever(), self.state.run(), self._persist_state(),
                                 self.watch_trend())

    async def watch_trend(self, interval: float | None = None) -> None:
        """Alarm when the plant is heading out of its safe range with no new command,
        e.g. after a change made outside the Gate, and when plant state goes stale."""
        interval = interval or self.state.interval
        trending = stale = False
        while True:
            await asyncio.sleep(interval)
            state = self.state.fresh()
            if not state:
                if not stale and self.state.updated:
                    self._alarm("gate", "PLANT STATE STALE: no fresh PLC data; all writes fail closed")
                stale = bool(self.state.updated)
                continue
            stale = False
            if not all(k in state for k in self.MODEL_TAGS):
                continue
            p = predict_worst(state, self.physics, self.rules["simulation"])
            if p.violation and not trending:
                self._alarm("gate", f"PLANT TRENDING UNSAFE: {p.violation}")
            elif not p.violation and trending:
                self.audit.record("gate", "alarm", "info", reason="plant trend back inside safe range")
                log.warning("plant trend back inside safe range")
            trending = bool(p.violation)

    async def _persist_state(self) -> None:
        last_cp = time.monotonic()
        while True:
            if self.state.values:
                self.audit.update_state(self.state.values)
            if time.monotonic() - last_cp >= 60:
                self.audit.checkpoint()
                last_cp = time.monotonic()
            await asyncio.sleep(1.0)
