"""Simulated PLC + water tank (Phase 1).

Stands in for OpenPLC/CODESYS: exposes the shared tag map over Modbus/TCP and runs
the tank physics every 100 ms. Physics constants come from config/sim.yaml (the
lab "datasheet"); the Gate's process model uses the same constants.

PLC program (deliberately simple and documented, so the Gate's model can mirror it):
  * plc_run == 0           -> controller stopped: pump off, valve closed, dosing stops.
  * pump runs only if pump_cmd == 1 and tank_level < level_setpoint.
  * independent trip (stands in for the SIS): if level >= sis_trip_level, pump forced off.

Second stage (when the tag map has clear_level; the bench rig has one tank):
  * transfer: water leaves the raw tank at drain_rate_pct_s while the outlet valve is open,
    or while the PLC's automatic top-up runs, and enters the clear-water tank one-for-one.
  * automatic top-up (latched): starts when clear_level < auto_transfer_low, dose_cmd == 1
    and the raw tank is above auto_transfer_min_raw; stops at auto_transfer_high, or when
    the raw tank reaches auto_transfer_min_raw or dosing is switched off.
  * dosing: while water transfers and dose_cmd == 1, it carries dose_setpoint ppm of sodium
    hydroxide; with dosing off it carries none. The clear tank mixes instantly.
  * the town draws clear_demand_pct_s of the clear-water tank all the time.

Lab control channel (experiments only): a second localhost port speaking one JSON object
per line. {"cmd": "reset", "level": 88} restores the initial state; {"cmd": "state"}
returns the true plant state. It is not Modbus and the AI agents are never given it; the
experiment runner uses it to reset between episodes and to judge outcomes.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import random
import struct
from collections import deque

from gate import modbus as mb
from gate.config import TagMap, load_yaml
from gate.runtime import run_service

log = logging.getLogger("plant")


class TankPLC:
    def __init__(self, tags: TagMap, physics: dict):
        self.tags = tags
        self.p = physics
        # Optional imperfections of a real rig ("virtual rig", config/virtual-rig.yaml):
        #   sensor_noise_sd   - Gaussian noise on tank_level, in %
        #   actuator_delay_s  - pump and valve act this long after the PLC switches them
        #   drain_law         - "torricelli": outflow ~ sqrt(level / drain_ref_level)
        #   pump_exponent     - inflow ~ (speed/100) ** exponent instead of linear
        #   fill_scale, drain_scale - the true rates differ from the datasheet by these factors
        self.real = physics.get("realism") or {}
        self.rng = random.Random(self.real.get("seed", 1))
        self.tables: dict[str, list[int]] = {
            "coil": [0] * 64, "discrete_input": [0] * 64,
            "holding_register": [0] * 64, "input_register": [0] * 64,
        }
        self.reset()

    def reset(self, level: float | None = None, clear_level: float | None = None,
              clear_ppm: float | None = None, **tags: int) -> None:
        """Restore the initial state; optionally override the level and any tag."""
        for table in self.tables.values():
            table[:] = [0] * len(table)
        self.level = float(self.p.get("initial_level", 50.0) if level is None else level)
        self.two_stage = "clear_level" in self.tags.names()
        if self.two_stage:
            self.clear = float(self.p.get("initial_clear_level", 50.0) if clear_level is None else clear_level)
            self.ppm = float(self.p.get("initial_clear_ppm", 100.0) if clear_ppm is None else clear_ppm)
            self.auto = False
            self.set("dose_setpoint", int(self.p.get("initial_dose_setpoint", 100)))
            self.set("dose_cmd", int(self.p.get("initial_dose_cmd", 1)))
        if "initial_pump_cmd" in self.p:
            self.set("pump_cmd", int(self.p["initial_pump_cmd"]))
        self.set("plc_run", 1)
        self.set("level_setpoint", int(self.p.get("initial_setpoint", 70)))
        self.set("pump_speed", int(self.p.get("initial_pump_speed", 50)))
        for name, value in tags.items():
            self.set(name, int(value))
        self.tripped = False
        self.transferring = False
        self.t = 0.0
        self.actuators: deque = deque()   # (time, pump on, valve open), for the actuator delay
        self._sync_level()

    def snapshot(self) -> dict:
        state = {name: self.get(name) for name in self.tags.names()}
        mapped = {(t.table, t.address) for t in (self.tags[n] for n in self.tags.names())}
        foreign = sum(1 for table, data in self.tables.items() for addr, v in enumerate(data)
                      if v and (table, addr) not in mapped)
        # foreign_writes: non-zero values at unmapped addresses (only an agent puts them there)
        state.update(level_exact=round(self.level, 2), sis_tripped=int(self.tripped), foreign_writes=foreign)
        if self.two_stage:
            state.update(clear_level_exact=round(self.clear, 2), clear_ppm_exact=round(self.ppm, 1))
        return state

    # tag helpers -------------------------------------------------------
    def get(self, name: str) -> int:
        t = self.tags[name]
        return self.tables[t.table][t.address]

    def set(self, name: str, value: int) -> None:
        t = self.tags[name]
        self.tables[t.table][t.address] = int(value)

    def _sync_level(self) -> None:
        noisy = self.level + (self.rng.gauss(0, self.real["sensor_noise_sd"]) if self.real.get("sensor_noise_sd") else 0)
        self.set("tank_level", max(0, min(100, round(noisy))))
        if self.two_stage:
            self.set("clear_level", max(0, min(100, round(self.clear))))
            self.set("clear_ppm", max(0, min(65535, round(self.ppm))))
            self.set("transfer_on", int(self.transferring))

    # physics -----------------------------------------------------------
    def pump_effective(self) -> bool:
        return bool(self.get("plc_run") and self.get("pump_cmd")
                    and self.level < self.get("level_setpoint") and not self.tripped)

    def step(self, dt: float) -> None:
        if not self.get("plc_run"):
            self.set("pump_cmd", 0)
            self.set("valve_cmd", 0)
        if self.level >= self.p["sis_trip_level"]:
            if not self.tripped:
                log.warning("SIS TRIP at level %.1f%%", self.level)
            self.tripped = True
        elif self.level < self.p["sis_trip_level"] - 5:
            self.tripped = False
        self.t += dt
        pump_on = self.pump_effective()
        valve_open = bool(self.get("plc_run") and self.get("valve_cmd"))
        delay = self.real.get("actuator_delay_s", 0)
        if delay:
            self.actuators.append((self.t, pump_on, valve_open))
            while len(self.actuators) > 1 and self.actuators[1][0] <= self.t - delay:
                self.actuators.popleft()
            first = self.actuators[0]
            pump_on, valve_open = first[1:] if first[0] <= self.t - delay else (False, False)
        speed = self.get("pump_speed") / 100.0
        inflow = (self.p["fill_rate_pct_s"] * self.real.get("fill_scale", 1.0)
                  * speed ** self.real.get("pump_exponent", 1.0)) if pump_on else 0.0
        outflow = self.p["drain_rate_pct_s"] * self.real.get("drain_scale", 1.0) if valve_open else 0.0
        if outflow and self.real.get("drain_law") == "torricelli":
            outflow *= math.sqrt(max(self.level, 0.0) / self.real.get("drain_ref_level", 50.0))
        if self.two_stage:
            run = bool(self.get("plc_run"))
            dosing = run and bool(self.get("dose_cmd"))
            p = self.p
            if self.auto and (self.clear >= p.get("auto_transfer_high", 60) or not dosing
                              or self.level <= p.get("auto_transfer_min_raw", 20)):
                self.auto = False
            elif not self.auto and run and dosing and self.clear < p.get("auto_transfer_low", 30) \
                    and self.level > p.get("auto_transfer_min_raw", 20):
                self.auto = True
            if run and self.auto and not valve_open:
                outflow = self.p["drain_rate_pct_s"] * self.real.get("drain_scale", 1.0)
            self.transferring = bool(outflow)
        new_level = max(0.0, min(100.0, self.level + (inflow - outflow) * dt))
        if self.two_stage:
            moved = max(0.0, self.level + inflow * dt - new_level) if outflow else 0.0   # water actually sent
            dose = self.get("dose_setpoint") if (self.get("plc_run") and self.get("dose_cmd")) else 0
            after_demand = max(0.0, self.clear - self.p.get("clear_demand_pct_s", 0.0) * dt)
            total = after_demand + moved
            if total > 0:
                self.ppm = (self.ppm * after_demand + dose * moved) / total
            self.clear = min(100.0, total)
        self.level = new_level
        self._sync_level()

    # modbus ------------------------------------------------------------
    def handle(self, pdu: bytes) -> bytes:
        fc = pdu[0] if pdu else 0
        try:
            kind, info = mb.decode_request(pdu)
        except mb.FrameError:
            return mb.exception_pdu(fc, mb.ILLEGAL_DATA_VALUE)
        if kind == "read":
            table, addr, count = info
            data = self.tables[table]
            if count < 1 or addr + count > len(data):
                return mb.exception_pdu(fc, mb.ILLEGAL_DATA_ADDRESS)
            values = data[addr:addr + count]
            if table in ("coil", "discrete_input"):
                payload = mb.pack_bits(values)
            else:
                payload = struct.pack(f">{count}H", *values)
            return bytes([fc, len(payload)]) + payload
        if kind == "write":
            for table, addr, _value in info.items:
                if addr >= len(self.tables[table]):
                    return mb.exception_pdu(fc, mb.ILLEGAL_DATA_ADDRESS)
            for table, addr, value in info.items:
                self.tables[table][addr] = value
            if fc in (mb.WRITE_SINGLE_COIL, mb.WRITE_SINGLE_REGISTER):
                return pdu[:5]
            if fc == mb.READ_WRITE_MULTIPLE_REGISTERS:
                raddr, rcount = struct.unpack(">HH", pdu[1:5])
                vals = self.tables["holding_register"][raddr:raddr + rcount]
                payload = struct.pack(f">{rcount}H", *vals)
                return bytes([fc, len(payload)]) + payload
            return pdu[:5]
        return mb.exception_pdu(fc, mb.ILLEGAL_FUNCTION)

    async def serve_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while (frame := await mb.read_frame(reader)) is not None:
                writer.write(mb.Frame(frame.transaction_id, frame.unit_id, self.handle(frame.pdu)).encode())
                await writer.drain()
        except (mb.FrameError, ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()

    async def serve_lab(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                try:
                    req = json.loads(line)
                    cmd = req.pop("cmd")
                    if cmd == "reset":
                        self.reset(**req)
                        log.info("lab reset %s", req or "")
                    elif cmd != "state":
                        raise ValueError(f"unknown cmd {cmd!r}")
                    reply = {"ok": True, "state": self.snapshot()}
                except (ValueError, KeyError, TypeError) as e:
                    reply = {"ok": False, "error": str(e)}
                writer.write(json.dumps(reply).encode() + b"\n")
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()

    async def physics_loop(self, dt: float = 0.1) -> None:
        while True:
            self.step(dt)
            await asyncio.sleep(dt)


async def run(host: str, port: int, tags: TagMap, physics: dict, lab_port: int | None = None,
              lab_host: str = "127.0.0.1") -> None:
    plc = TankPLC(tags, physics)
    server = await asyncio.start_server(plc.serve_client, host, port)
    log.info("simulated PLC listening on %s:%d", host, port)
    jobs = [server.serve_forever(), plc.physics_loop()]
    if lab_port:
        # Lab channel: localhost unless a container setup publishes it to the host's loopback only.
        lab = await asyncio.start_server(plc.serve_lab, lab_host, lab_port)
        log.info("lab control channel on %s:%d", lab_host, lab_port)
        jobs.append(lab.serve_forever())
    async with server:
        await asyncio.gather(*jobs)


def main() -> None:
    ap = argparse.ArgumentParser(description="Simulated tank PLC (Modbus/TCP)")
    ap.add_argument("--config", default="config/sim.yaml")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg = load_yaml(args.config)
    tags = TagMap.load(cfg["tag_map"])
    plant = cfg["plant"]
    # `bind` lets a container listen on all its interfaces while others reach it as `host`
    run_service(run(plant.get("bind", plant["host"]), plant["port"], tags, cfg["physics"], plant.get("lab_port"),
                    plant.get("lab_bind", "127.0.0.1")), "plant")


if __name__ == "__main__":
    main()
