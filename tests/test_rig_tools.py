"""Rig tools against the simulator: PLC conformance and calibration (T5.3)."""
import asyncio

from gate.config import TagMap, load_yaml
from plant.sim.tank_plc import TankPLC
from tools.calibrate import Calibrator, summarise
from tools.plc_conformance import run as conformance
from tools.plcio import Plc

TAGS = TagMap.load("config/tags.yaml")
FAST = {**load_yaml("config/sim.yaml")["physics"], "fill_rate_pct_s": 5.0, "drain_rate_pct_s": 3.0}


class StopKeepsCommands(TankPLC):
    """A PLC whose stop does not clear pump_cmd / valve_cmd (differs from the model)."""
    def step(self, dt):
        pump, valve = self.get("pump_cmd"), self.get("valve_cmd")
        super().step(dt)
        self.set("pump_cmd", pump)
        self.set("valve_cmd", valve)


async def start(cls=TankPLC, physics=FAST):
    plc = cls(TAGS, physics)
    srv = await asyncio.start_server(plc.serve_client, "127.0.0.1", 0)
    loop = asyncio.create_task(plc.physics_loop(0.05))
    return plc, srv, loop, srv.sockets[0].getsockname()[1]


async def stop(srv, loop):
    loop.cancel()
    srv.close()


async def test_conformance_passes_on_simulator():
    plc, srv, loop, port = await start()
    try:
        async with Plc("127.0.0.1", port, TAGS) as p:
            res = await conformance(p, move_timeout=4.0)
        assert res and all(c.ok for c in res), [c for c in res if not c.ok]
        assert plc.get("pump_cmd") == 0 and plc.get("valve_cmd") == 0 and plc.get("plc_run") == 1
        assert plc.get("level_setpoint") == 70 and plc.get("pump_speed") == 50      # restored
    finally:
        await stop(srv, loop)


async def test_conformance_catches_a_plc_that_keeps_commands_when_stopped():
    plc, srv, loop, port = await start(StopKeepsCommands)
    try:
        async with Plc("127.0.0.1", port, TAGS) as p:
            res = await conformance(p, move_timeout=4.0)
        failed = {c.name for c in res if not c.ok}
        assert "stop clears pump_cmd and valve_cmd" in failed
    finally:
        await stop(srv, loop)


async def test_conformance_refuses_a_tank_outside_20_80():
    plc, srv, loop, port = await start()
    plc.reset(level=90)
    try:
        async with Plc("127.0.0.1", port, TAGS) as p:
            res = await conformance(p, move_timeout=4.0)
        assert not res[-1].ok and "between 20% and 80%" in res[-1].name
    finally:
        await stop(srv, loop)


async def test_calibration_recovers_simulator_rates():
    plc, srv, loop, port = await start()
    try:
        async with Plc("127.0.0.1", port, TAGS) as p:
            cal = Calibrator(p, low=15, high=85, duration=6.0, sample_s=0.05, log=lambda *_: None)
            runs = await cal.run([50, 100], repeats=1, noise_s=0.5)
        s = summarise(runs, [50, 100])
        assert abs(s["fill_rate_pct_s"] - 5.0) / 5.0 < 0.1, s
        assert abs(s["drain_rate_pct_s"] - 3.0) / 3.0 < 0.1, s
        assert s["noise_sd_pct"] == 0.0 and s["param_uncertainty"] >= 0.1
        assert 15 <= plc.level <= 85 + 1 and plc.get("pump_cmd") == 0 and plc.get("valve_cmd") == 0
    finally:
        await stop(srv, loop)
