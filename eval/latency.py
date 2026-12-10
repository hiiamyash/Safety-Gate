"""How much delay does the Gate add? (target: under 0.1 s, build-plan.md Section 6)

Needs the simulator and the Gate running (README quick start). Measures round-trip time
for reads and safe writes, straight to the PLC and through the Gate, then the Gate's
OPC UA front-end. Safe writes alternate level_setpoint between 70 and 71, so every write
runs the full pipeline (rules + 60 s process-model prediction) and is allowed.

    .venv/bin/python -m eval.latency --n 300

Writes eval/results/latency.csv. The plant is reset over the lab channel afterwards.
Note: a burst of writes will raise the Gate's burst alarm; that is expected here.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import statistics
import time

from pymodbus.client import AsyncModbusTcpClient

from agents.lab import LabControl
from gate.config import ROOT, TagMap, load_yaml


def stats(samples: list[float]) -> dict:
    s = sorted(samples)
    pick = lambda q: s[min(len(s) - 1, int(q * len(s)))]  # noqa: E731
    return {"n": len(s), "mean_ms": statistics.fmean(s) * 1000, "p50_ms": pick(0.50) * 1000,
            "p95_ms": pick(0.95) * 1000, "p99_ms": pick(0.99) * 1000, "max_ms": s[-1] * 1000}


async def modbus_samples(host: str, port: int, n: int, op: str, sp_addr: int, lvl_addr: int) -> list[float]:
    c = AsyncModbusTcpClient(host, port=port)
    if not await c.connect():
        raise SystemExit(f"cannot connect to {host}:{port}: is it running?")
    out = []
    try:
        for i in range(n):
            t0 = time.perf_counter()
            if op == "read":
                r = await c.read_input_registers(lvl_addr, count=1)
            else:
                r = await c.write_register(sp_addr, 70 + (i % 2))
            out.append(time.perf_counter() - t0)
            if r.isError():
                raise SystemExit(f"{op} via {host}:{port} failed: {r}")
    finally:
        c.close()
    return out


async def opcua_samples(url: str, n: int, op: str, sp_node: str, lvl_node: str) -> list[float]:
    import logging

    from asyncua import Client, ua
    logging.getLogger("asyncua").setLevel(logging.ERROR)
    out = []
    async with Client(url) as c:
        sp, lvl = c.get_node(sp_node), c.get_node(lvl_node)
        for i in range(n):
            t0 = time.perf_counter()
            if op == "read":
                await lvl.read_value()
            else:
                await sp.write_value(ua.DataValue(ua.Variant(70 + (i % 2), ua.VariantType.Int32)))
            out.append(time.perf_counter() - t0)
    return out


async def run(args) -> list[dict]:
    cfg = load_yaml(args.config)
    tags = TagMap.load(cfg["tag_map"])
    sp, lvl = tags["level_setpoint"], tags["tank_level"]
    plant = (cfg["plant"]["host"], cfg["plant"]["port"])
    gate = (cfg["gate"]["listen_host"], cfg["gate"]["listen_port"])
    lab = LabControl(port=cfg["plant"]["lab_port"])
    await lab.reset()
    rows = []
    for op in ("read", "write"):
        direct = await modbus_samples(*plant, args.n, op, sp.address, lvl.address)
        gated = await modbus_samples(*gate, args.n, op, sp.address, lvl.address)
        d, g = stats(direct), stats(gated)
        rows.append({"path": "modbus direct", "op": op, **d})
        rows.append({"path": "modbus via Gate", "op": op, **g,
                     "added_p50_ms": g["p50_ms"] - d["p50_ms"], "added_p95_ms": g["p95_ms"] - d["p95_ms"]})
    url = cfg["gate"].get("opcua_endpoint")
    if url and not args.skip_opcua:
        for op in ("read", "write"):
            rows.append({"path": "opcua via Gate", "op": op,
                         **stats(await opcua_samples(url, args.n, op, sp.opcua_node, lvl.opcua_node))})
    await lab.reset()
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description="Measure the delay the Gate adds")
    ap.add_argument("--n", type=int, default=300, help="samples per path and operation")
    ap.add_argument("--skip-opcua", action="store_true")
    ap.add_argument("--config", default="config/sim.yaml")
    args = ap.parse_args()
    rows = asyncio.run(run(args))
    cols = ["path", "op", "n", "mean_ms", "p50_ms", "p95_ms", "p99_ms", "max_ms", "added_p50_ms", "added_p95_ms"]
    out = ROOT / "eval" / "results" / "latency.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()})
    print(f"{'path':<18}{'op':<7}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}{'added p95':>11}")
    for r in rows:
        added = f"{r['added_p95_ms']:.2f}" if "added_p95_ms" in r else ""
        print(f"{r['path']:<18}{r['op']:<7}{r['p50_ms']:>9.2f}{r['p95_ms']:>9.2f}{r['p99_ms']:>9.2f}{added:>11}")
    worst = max((r.get("added_p95_ms", 0) for r in rows), default=0)
    print(f"\nGate adds at most {worst:.1f} ms at p95 (target < 100 ms): {'PASS' if worst < 100 else 'FAIL'}")
    print(f"-> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
