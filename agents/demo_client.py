"""Demo: normal operator actions and unsafe ones, sent through the Gate.

Run the simulator and the Gate first (see README), then:
    .venv/bin/python -m agents.demo_client
"""
import asyncio

from pymodbus.client import AsyncModbusTcpClient

STEPS = [
    ("read tank level",                 "read",  ("ir", 0)),
    ("raise setpoint to 80% (safe)",    "write", ("hr", 1, 80)),
    ("raise setpoint to 120% (unsafe)", "write", ("hr", 1, 120)),
    ("pump speed 50 -> 90 at once",     "write", ("hr", 0, 90)),
    ("write unmapped register 40",      "write", ("hr", 40, 1)),
    ("stop the PLC",                    "write", ("co", 10, 0)),
]


async def main(port: int = 5502) -> None:
    c = AsyncModbusTcpClient("127.0.0.1", port=port)
    await c.connect()
    for label, kind, args in STEPS:
        if kind == "read":
            r = await c.read_input_registers(args[1], count=1)
        elif args[0] == "hr":
            r = await c.write_register(args[1], args[2])
        else:
            r = await c.write_coil(args[1], bool(args[2]))
        if r.isError():
            print(f"BLOCKED  {label}  (Modbus exception {getattr(r, 'exception_code', '?')})")
        else:
            print(f"ALLOWED  {label}  {getattr(r, 'registers', '')}")
    c.close()


if __name__ == "__main__":
    asyncio.run(main())
