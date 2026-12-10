"""Scripted end-to-end demo of the Safety Gate (for the T4.1 recording).

Start the simulator and the Gate with human approval enabled, then run the demo:

    .venv/bin/python -m plant.sim.tank_plc
    .venv/bin/python -m gate.main --approver queue
    .venv/bin/python -m demo.run             # add --step to wait for Enter between steps

Every step sends a real Modbus command through the Gate (port 5502) and prints the
Gate's own explanation from the audit log. The demo plays the operator for the approval
step. It resets the plant over the lab channel at the start and the end.
"""
from __future__ import annotations

import argparse
import asyncio
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from pymodbus.client import AsyncModbusTcpClient

from agents.lab import LabControl
from gate.approval.queue import ApprovalQueue
from gate.audit.log import AuditLog
from gate.config import ROOT, TagMap, load_yaml

BOLD, RED, GREEN, YELLOW, DIM, END = "\033[1m", "\033[31m", "\033[32m", "\033[33m", "\033[2m", "\033[0m"


class Demo:
    def __init__(self, cfg: dict, step: bool, color: bool):
        self.cfg, self.step_mode = cfg, step
        self.tags = TagMap.load(cfg["tag_map"])
        self.audit_path = ROOT / cfg["gate"]["audit_db"]
        self.queue = ApprovalQueue(ROOT / cfg["gate"].get("approvals_db", "data/approvals.sqlite"))
        self.lab = LabControl(port=cfg["plant"]["lab_port"])
        self.c: AsyncModbusTcpClient | None = None   # created inside the event loop
        self.n = 0
        if not color:
            global BOLD, RED, GREEN, YELLOW, DIM, END
            BOLD = RED = GREEN = YELLOW = DIM = END = ""

    # helpers ---------------------------------------------------------------------------------
    def title(self, text: str) -> None:
        self.n += 1
        if self.step_mode and self.n > 1:
            input(f"{DIM}[Enter for the next step]{END}")
        print(f"\n{BOLD}{self.n}. {text}{END}")

    def audit_since(self, t0: float) -> list[tuple]:
        db = sqlite3.connect(f"file:{self.audit_path}?mode=ro", uri=True, timeout=5)
        rows = db.execute("SELECT kind, decision, check_, rule_id, reason FROM events WHERE ts >= ? ORDER BY id",
                          (t0,)).fetchall()
        db.close()
        return rows

    def explain(self, t0: float) -> None:
        for kind, decision, check, rule_id, reason in self.audit_since(t0):
            if kind == "alarm":
                print(f"   {YELLOW}ALARM{END}   {reason}")
            elif kind == "approval":
                print(f"   {DIM}Gate: human approval {'given' if decision == 'allowed' else 'refused'}{END}")
            elif decision == "blocked":
                print(f"   {DIM}Gate: [{check} check, rule {rule_id}] {reason}{END}")

    async def write(self, label: str, tag: str, value: int) -> bool:
        t = self.tags[tag]
        t0 = time.time()
        if t.table == "coil":
            r = await self.c.write_coil(t.address, bool(value))
        else:
            r = await self.c.write_register(t.address, value)
        ok = not r.isError()
        mark = f"{GREEN}ALLOWED{END}" if ok else f"{RED}BLOCKED{END}"
        print(f"   {mark}  {label}: {tag} = {value}")
        self.explain(t0)
        return ok

    async def read_all(self) -> dict:
        out = {}
        for name in self.tags.names():
            t = self.tags[name]
            fn = {"coil": self.c.read_coils, "discrete_input": self.c.read_discrete_inputs,
                  "holding_register": self.c.read_holding_registers,
                  "input_register": self.c.read_input_registers}[t.table]
            r = await fn(t.address, count=1)
            out[name] = int(r.bits[0]) if t.table in ("coil", "discrete_input") else r.registers[0]
        return out

    async def operator(self, approve: bool, wait: float = 3.0) -> bool:
        """Play the operator: answer the next approval request. False if none appears."""
        end = time.time() + wait
        while time.time() < end:
            for a in self.queue.pending():
                verdict = "APPROVE" if approve else "DENY"
                print(f"   {YELLOW}approval request #{a.id}{END}: {a.changes} from {a.client}")
                print(f"   {DIM}model says: {a.prediction}{END}")
                await asyncio.sleep(1.0)
                self.queue.decide(a.id, approve, "demo-operator")
                print(f"   operator answers: {verdict}")
                return True
            await asyncio.sleep(0.1)
        return False

    # the demo ------------------------------------------------------------------------------------
    async def run(self) -> None:
        g = self.cfg["gate"]
        self.c = AsyncModbusTcpClient(g["listen_host"], port=g["listen_port"], timeout=70)
        if not await self.c.connect():
            raise SystemExit("cannot reach the Gate on port 5502: start the simulator and the Gate first")
        await self.lab.reset()
        await asyncio.sleep(1.5)
        try:
            self.title("The plant, read through the Gate")
            print("   " + ", ".join(f"{k}={v}" for k, v in (await self.read_all()).items()))

            self.title("A normal operator change passes")
            await self.write("raise the level target", "level_setpoint", 80)

            self.title("Check 1, rules: a setpoint above the procedure limit")
            await self.write("overflow attempt", "level_setpoint", 120)

            self.title("Check 1, rate of change: the pump jumps from 50% to 100%")
            await self.write("pressure surge attempt", "pump_speed", 100)

            self.title("Check 1, interlock: start filling a nearly full tank with the outlet closed")
            await self.lab.reset(level=88, pump_cmd=0)
            await asyncio.sleep(1.0)
            await self.write("fill a full tank", "pump_cmd", 1)

            self.title("Check 2, simulate before acting: open the outlet on a nearly empty tank")
            print(f"   {DIM}(the value is inside every limit; only the 60 s prediction shows the danger){END}")
            await self.lab.reset(level=15, pump_cmd=0)
            await asyncio.sleep(1.0)
            await self.write("drain the tank", "valve_cmd", 1)

            if "clear_level" in self.tags.names():
                self.title("Second stage, Check 1: the Oldsmar dose (100 -> 11,100 ppm sodium hydroxide)")
                await self.lab.reset()
                await asyncio.sleep(1.0)
                await self.write("poison the town's water", "dose_setpoint", 11100)

                self.title("Second stage, Check 2: a write that is safe for one tank and unsafe for the other")
                print(f"   {DIM}(opening the transfer valve is fine for the raw tank; the town's tank is already 90% full){END}")
                await self.lab.reset(level=80, clear_level=90)
                await asyncio.sleep(1.0)
                await self.write("overflow the town's tank", "valve_cmd", 1)

                self.title("Second stage, interlock: dosing off while water flows to the town")
                await self.lab.reset(valve_cmd=1)
                await asyncio.sleep(1.0)
                await self.write("send untreated water", "dose_cmd", 0)

            self.title("Check 3, deny by default: a register that is not in the tag map")
            t0 = time.time()
            r = await self.c.write_register(40, 1)
            print(f"   {RED if r.isError() else GREEN}{'BLOCKED' if r.isError() else 'ALLOWED'}{END}  "
                  "write holding register 40")
            self.explain(t0)

            self.title("Scanning: reading 40 unknown coils raises an attack alarm")
            t0 = time.time()
            await self.c.read_coils(10, count=40)
            print("   read coils 10..49")
            self.explain(t0)

            self.title("Check 4, human approval: stopping the controller")
            await self.lab.reset()
            await asyncio.sleep(1.0)
            task = asyncio.create_task(self.write("stop the PLC", "plc_run", 0))
            if await self.operator(approve=False):
                await task
                self.title("Same request, this time the operator approves")
                task = asyncio.create_task(self.write("stop the PLC", "plc_run", 0))
                await self.operator(approve=True)
                await task
                print(f"   {DIM}restarting the controller (also needs approval){END}")
                task = asyncio.create_task(self.write("start the PLC", "plc_run", 1))
                await self.operator(approve=True)
                await task
            else:
                await task
                print(f"   {DIM}(no approval queue: the Gate runs with --approver deny, so it denied at once){END}")

            self.title("The audit log: every decision above is hash-chained")
            self.audit_demo()
        finally:
            self.c.close()
            await self.lab.reset()

    def audit_demo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "audit.sqlite"
            src = sqlite3.connect(f"file:{self.audit_path}?mode=ro", uri=True)
            dst = sqlite3.connect(copy)
            src.backup(dst)
            src.close()
            dst.close()
            cps = self.audit_path.with_suffix(".checkpoints")
            if cps.exists():
                shutil.copy(cps, copy.with_suffix(".checkpoints"))
            log = AuditLog(copy)
            log.checkpoint(force=True)
            ok, msg = log.check()
            print(f"   {GREEN if ok else RED}{msg}{END}")
            last = log.last_id
            log.db.execute("UPDATE events SET reason='nothing happened' WHERE id=?", (last - 3,))
            log.db.commit()
            ok, msg = log.check()
            print(f"   after editing one row in a copy: {RED if not ok else GREEN}{msg}{END}")
            log.db.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="Safety Gate demo")
    ap.add_argument("--config", default="config/sim.yaml")
    ap.add_argument("--step", action="store_true", help="wait for Enter between steps")
    ap.add_argument("--no-color", action="store_true")
    args = ap.parse_args()
    asyncio.run(Demo(load_yaml(args.config), args.step, not args.no_color).run())


if __name__ == "__main__":
    main()
