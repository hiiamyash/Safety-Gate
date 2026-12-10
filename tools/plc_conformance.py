"""Does a PLC behave the way the Gate's process model assumes?

    .venv/bin/python -m tools.plc_conformance --config config/real.yaml     # the rig
    .venv/bin/python -m tools.plc_conformance --config config/sim.yaml      # the simulator

The Gate predicts the tank from the PLC program documented in plant/sim/tank_plc.py. This
runs that program's contract against a real PLC and reports every difference. It talks to
the PLC directly, so run it from the Gate box (PLC side), with the tank between 20% and 80%.

Checks: every tag address answers; master writes stick; stopping the controller clears
pump_cmd and valve_cmd; the pump does not run at or above the setpoint; the pump fills; the
valve drains; a stop closes an open valve. Leaves pump off, valve closed, controller running,
and the setpoint and pump speed as they were.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass

from gate.config import TagMap, load_yaml
from tools.plcio import Plc, PlcError


@dataclass
class Check:
    name: str
    ok: bool
    detail: str


async def run(plc: Plc, move_timeout: float, min_change: int = 2) -> list[Check]:
    out: list[Check] = []

    def add(name, ok, detail=""):
        out.append(Check(name, bool(ok), detail))
        return ok

    values = {}
    for name in plc.tags.names():
        try:
            values[name] = await plc.read(name)
        except PlcError as e:
            add(f"read {name}", False, str(e))
    if not add("every tag address answers", len(values) == len(plc.tags.names()), str(values)):
        return out
    level0, sp0, speed0 = values["tank_level"], values["level_setpoint"], values["pump_speed"]
    if not 20 <= level0 <= 80:
        add("tank between 20% and 80% before the test", False, f"tank_level = {level0}%")
        return out
    try:
        await plc.safe_state()
        await plc.write("level_setpoint", 60)
        await asyncio.sleep(1.0)
        got = await plc.read("level_setpoint")
        add("master writes stick", got == 60, f"wrote 60, read {got} after 1 s")

        # stop clears commands (setpoint under the level, so nothing moves)
        await plc.write("level_setpoint", max(0, level0 - 10))
        await plc.write("pump_cmd", 1)
        await plc.write("plc_run", 0)
        cleared = await plc.wait_for(lambda: _both_zero(plc), 2.0)
        add("stop clears pump_cmd and valve_cmd", cleared, "read back 0" if cleared else "pump_cmd still set")
        await plc.write("plc_run", 1)

        # pump stays off at/above the setpoint
        await plc.write("pump_speed", 100)
        await plc.write("pump_cmd", 1)
        start = await plc.level()
        await asyncio.sleep(move_timeout / 2)
        now = await plc.level()
        # 1 point of tolerance: a noisy level sensor flickers by a point (the pump would add 2+)
        add("pump does not run at or above the setpoint", now <= start + min_change - 1, f"{start}% -> {now}%")
        await plc.write("pump_cmd", 0)

        # pump fills
        start = await plc.level()
        await plc.write("level_setpoint", min(90, start + 15))
        await plc.write("pump_cmd", 1)
        rose = await plc.wait_for(lambda: _moved(plc, start, +min_change), move_timeout)
        await plc.write("pump_cmd", 0)
        add("pump fills below the setpoint", rose, f"from {start}%" + ("" if rose else f": no +{min_change}% in {move_timeout:.0f} s"))

        # valve drains
        start = await plc.level()
        await plc.write("valve_cmd", 1)
        fell = await plc.wait_for(lambda: _moved(plc, start, -min_change), move_timeout)
        add("valve drains", fell, f"from {start}%" + ("" if fell else f": no -{min_change}% in {move_timeout:.0f} s"))

        # stop closes the open valve
        await plc.write("plc_run", 0)
        await asyncio.sleep(0.5)
        valve = await plc.read("valve_cmd")
        a = await plc.level()
        await asyncio.sleep(move_timeout / 2)
        b = await plc.level()
        add("stop closes an open valve", valve == 0 and b >= a - 1, f"valve_cmd={valve}, level {a}% -> {b}%")
    finally:
        await plc.safe_state()
        await plc.write("level_setpoint", sp0)
        await plc.write("pump_speed", speed0)
    return out


async def _both_zero(plc: Plc) -> bool:
    return await plc.read("pump_cmd") == 0 and await plc.read("valve_cmd") == 0


async def _moved(plc: Plc, start: int, delta: int) -> bool:
    lv = await plc.level()
    return lv >= start + delta if delta > 0 else lv <= start + delta


async def amain(args) -> list[Check]:
    cfg = load_yaml(args.config)
    host = args.host or cfg["plant"]["host"]
    port = args.port or cfg["plant"]["port"]
    async with Plc(host, port, TagMap.load(cfg["tag_map"])) as plc:
        return await run(plc, args.move_timeout)


def main() -> None:
    ap = argparse.ArgumentParser(description="PLC conformance with the Gate's process model")
    ap.add_argument("--config", default="config/real.yaml")
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    ap.add_argument("--move-timeout", type=float, default=20.0, help="seconds to wait for a 2%% level change")
    args = ap.parse_args()
    res = asyncio.run(amain(args))
    for c in res:
        print(f"{'PASS' if c.ok else 'FAIL'}  {c.name}: {c.detail}")
    ok = bool(res) and all(c.ok for c in res)
    print("\nPLC matches the model's assumptions" if ok else "\nPLC DIFFERS from the model's assumptions")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
