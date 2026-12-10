"""Acceptance check for the Gate box, run from a machine on the AI/IT side.

    .venv/bin/python -m gatebox.check --plc 192.168.50.10

It talks to the PLC's own address, exactly as an unmodified client would, and passes only
if the Gate is really in the path:

  1. Modbus read of tank_level works.
  2. A no-op write (level_setpoint set to its current value) is allowed.
  3. level_setpoint = 120 is refused. A bare PLC accepts it, so a refusal proves the Gate
     intercepted the command. If it is accepted the old value is restored at once.
  4. A write to an unmapped register is refused (only tried if 3 passed).
  5. OPC UA on port 4840 answers with the Gate's tags.
  6. Other ports on the PLC (programming, web, SSH) cannot be reached.

The writes are harmless: a setpoint rewritten to its own value, and two writes that a
working Gate refuses. Run it only against the lab rig or the simulator.
"""
from __future__ import annotations

import argparse
import asyncio
import socket
import sys
from dataclasses import dataclass

from pymodbus.client import AsyncModbusTcpClient

from gate.config import TagMap

# CODESYS programming/gateway ports, SSH, web visualisation, CODESYS web server
OTHER_PORTS = (11740, 1217, 22, 80, 8080)


@dataclass
class Result:
    name: str
    ok: bool
    detail: str


def port_open(host: str, port: int, timeout: float) -> str | None:
    """Return why the port is reachable, or None if it is not."""
    s = socket.socket()
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return "connected"
    except ConnectionRefusedError:
        # A refusal comes from the PLC itself: the packet crossed the bridge.
        return "refused by the PLC (the packet crossed the bridge)"
    except OSError:
        return None
    finally:
        s.close()


async def run(plc: str, port: int, tags: TagMap, opcua: bool, timeout: float) -> list[Result]:
    out: list[Result] = []
    sp = tags["level_setpoint"]
    c = AsyncModbusTcpClient(plc, port=port, timeout=timeout, retries=0)
    if not await c.connect():
        return [Result("Modbus connection", False, f"cannot connect to {plc}:{port} (Gate down: fail closed)")]
    try:
        lv = tags["tank_level"]
        r = await c.read_input_registers(lv.address, count=1)
        out.append(Result("Modbus read tank_level", not r.isError(),
                          f"{r.registers[0]}%" if not r.isError() else str(r)))
        r = await c.read_holding_registers(sp.address, count=1)
        if r.isError():
            out.append(Result("Modbus read level_setpoint", False, str(r)))
            return out
        current = r.registers[0]
        r = await c.write_register(sp.address, current)
        out.append(Result("Safe write allowed", not r.isError(),
                          f"level_setpoint = {current} (unchanged)" + ("" if not r.isError() else f": {r}")))
        r = await c.write_register(sp.address, 120)
        intercepted = r.isError()
        if not intercepted:
            await c.write_register(sp.address, current)
        out.append(Result("Unsafe write refused (Gate in path)", intercepted,
                          f"exception code {r.exception_code}" if intercepted else
                          f"ACCEPTED: the Gate is NOT in the path; restored level_setpoint = {current}"))
        if intercepted:
            r = await c.write_register(40, 1)
            out.append(Result("Unmapped register refused", r.isError(),
                              f"exception code {r.exception_code}" if r.isError() else "accepted"))
    finally:
        c.close()

    if opcua:
        from asyncua import Client as UaClient
        url = f"opc.tcp://{plc}:4840/"
        try:
            async with UaClient(url, timeout=timeout) as ua:
                v = await ua.get_node(tags["tank_level"].opcua_node).read_value()
            out.append(Result("OPC UA read via the Gate", True, f"{tags['tank_level'].opcua_node} = {v}"))
        except Exception as e:
            out.append(Result("OPC UA read via the Gate", False, f"{type(e).__name__}: {e}"))

    for p in OTHER_PORTS:
        why = await asyncio.to_thread(port_open, plc, p, min(timeout, 2.0))
        out.append(Result(f"PLC port {p} not reachable", why is None, why or "no answer (dropped)"))
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Gate box acceptance check (run from the AI/IT side)")
    ap.add_argument("--plc", required=True, help="the PLC's IP address, as clients use it")
    ap.add_argument("--port", type=int, default=502)
    ap.add_argument("--tags", default="config/tags.yaml")
    ap.add_argument("--no-opcua", action="store_true")
    ap.add_argument("--timeout", type=float, default=5.0)
    args = ap.parse_args()
    res = asyncio.run(run(args.plc, args.port, TagMap.load(args.tags), not args.no_opcua, args.timeout))
    for r in res:
        print(f"{'PASS' if r.ok else 'FAIL'}  {r.name}: {r.detail}")
    ok = all(r.ok for r in res)
    print("\nGate box OK" if ok else "\nGate box check FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
