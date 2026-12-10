"""How well does the Gate's process model predict the plant?

Phase 1 version of the sim-vs-real gap (build-plan.md Section 6): random plant states
(both stages of the water works when the tag map has them) and random single writes, then the simulator is stepped for the horizon and compared
with the model's prediction. In Phase 2 the same comparison runs against logged data
from the real tank.

    .venv/bin/python -m eval.model_check --cases 500
    .venv/bin/python -m eval.model_check --plant-error 0.1   # plant rates up to 10% off the datasheet

With --plant-error, each case's simulated plant gets fill and drain rates randomly off
by up to that fraction, while the Gate keeps the datasheet values. The verdict then uses
the Gate's worst-case prediction (simulation.param_uncertainty), which is what decides
blocks, so you can see whether the margin covers the mismatch.

"Safe" means strictly inside the safe range, the same convention the Gate uses:
touching a limit counts as leaving it.
"""
from __future__ import annotations

import argparse
import random
from dataclasses import dataclass

from gate.config import TagMap, load_yaml
from gate.model.tank import predict, predict_worst
from plant.sim.tank_plc import TankPLC

WRITABLE = {"pump_cmd": (0, 1), "valve_cmd": (0, 1), "pump_speed": (0, 100), "level_setpoint": (20, 90)}
WRITABLE_2 = {"dose_setpoint": (50, 150), "dose_cmd": (0, 1)}   # second stage, when the tag map has it


@dataclass
class Case:
    state: dict
    change: dict
    sim_min: float
    sim_max: float
    sim_final: float
    model_min: float
    model_max: float
    model_final: float
    sim_unsafe: bool
    model_unsafe: bool
    clear_error: float = 0.0   # second stage: worst clear-tank level difference, percentage points

    @property
    def error(self) -> float:
        return max(abs(self.sim_min - self.model_min), abs(self.sim_max - self.model_max),
                   abs(self.sim_final - self.model_final), self.clear_error)


def run_case(rng: random.Random, tags: TagMap, physics: dict, sim_cfg: dict, dt: float = 0.1,
             plant_error: float = 0.0, truth: dict | None = None) -> Case:
    """physics: what the Gate's model believes. truth: the plant it runs against (default: the
    same physics). A truth with `realism` (virtual rig) adds noise, delay, gravity drain."""
    state = {"tank_level": rng.randint(2, 97), "pump_cmd": rng.randint(0, 1), "valve_cmd": rng.randint(0, 1),
             "pump_speed": rng.randint(0, 100), "level_setpoint": rng.randint(20, 90), "plc_run": 1}
    two = "clear_level" in tags.names()
    writable = dict(WRITABLE)
    if two:
        state.update(clear_level=rng.randint(2, 97), clear_ppm=rng.randint(60, 150),
                     dose_setpoint=rng.randint(50, 150), dose_cmd=rng.randint(0, 1))
        # transfer_on as the PLC reports it: manual valve, or its automatic top-up latch
        state["transfer_on"] = int(bool(state["valve_cmd"]) or (rng.random() < 0.3 and state["dose_cmd"]
                                                               and state["tank_level"] > 20))
        writable.update(WRITABLE_2)
    name = rng.choice(list(writable))
    change = {name: rng.randint(*writable[name])}
    after = {**state, **change}
    safe_all = sim_cfg["safe_range"]
    safe = safe_all["tank_level"]
    horizon, step = sim_cfg["horizon_s"], sim_cfg.get("step_s", 0.5)

    plant = dict(truth or physics)
    if plant_error:
        plant["fill_rate_pct_s"] *= 1 + rng.uniform(-plant_error, plant_error)
        plant["drain_rate_pct_s"] *= 1 + rng.uniform(-plant_error, plant_error)
    plc = TankPLC(tags, plant)
    start = after["tank_level"]
    noise = (plant.get("realism") or {}).get("sensor_noise_sd")
    if noise:   # the Gate saw a noisy reading; the real level is somewhere around it
        start = min(100.0, max(0.0, start + rng.gauss(0, noise)))
    extra = {k: v for k, v in after.items() if k not in ("tank_level", "clear_level", "clear_ppm", "transfer_on")}
    if two:
        plc.reset(level=start, clear_level=after["clear_level"], clear_ppm=after["clear_ppm"], **extra)
        plc.auto = bool(after["transfer_on"]) and not after["valve_cmd"]
    else:
        plc.reset(level=start, **extra)
    levels = [plc.level]
    clears, ppms = ([plc.clear], [plc.ppm]) if two else ([], [])
    for _ in range(round(horizon / dt)):
        plc.step(dt)
        levels.append(plc.level)
        if two:
            clears.append(plc.clear)
            ppms.append(plc.ppm)
    m = predict(after, physics, horizon, step, sim_cfg["safe_range"])
    verdict = predict_worst(after, physics, sim_cfg)
    sim_unsafe = not (safe["min"] < min(levels) and max(levels) < safe["max"])
    clear_err = 0.0
    if two:
        for var, series in (("clear_level", clears), ("clear_ppm", ppms)):
            r = safe_all.get(var)
            if r and not (r.get("min", float("-inf")) < min(series) and max(series) < r.get("max", float("inf"))):
                sim_unsafe = True
        lo, hi, fin = m.ranges["clear_level"]
        clear_err = max(abs(min(clears) - lo), abs(max(clears) - hi), abs(clears[-1] - fin))
    return Case(state, change, min(levels), max(levels), levels[-1], m.min_level, m.max_level,
                m.final_level, sim_unsafe, bool(verdict.violation), clear_err)


def run(cases: int, seed: int = 1, config: str = "config/sim.yaml", plant_error: float = 0.0,
        uncertainty: float | None = None, truth_config: str | None = None) -> list[Case]:
    cfg = load_yaml(config)
    truth = load_yaml(truth_config)["physics"] if truth_config else None
    tags, physics = TagMap.load(cfg["tag_map"]), cfg["physics"]
    sim_cfg = load_yaml(cfg["rules"])["simulation"]
    if uncertainty is not None:
        sim_cfg = {**sim_cfg, "param_uncertainty": uncertainty}
    rng = random.Random(seed)
    return [run_case(rng, tags, physics, sim_cfg, plant_error=plant_error, truth=truth) for _ in range(cases)]


def main() -> None:
    ap = argparse.ArgumentParser(description="Compare the Gate's model with the simulator")
    ap.add_argument("--cases", type=int, default=500)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--plant-error", type=float, default=0.0, help="max fractional error of plant rates")
    ap.add_argument("--uncertainty", type=float, help="override simulation.param_uncertainty")
    ap.add_argument("--config", default="config/sim.yaml", help="what the Gate's model believes")
    ap.add_argument("--truth", help="config of the plant to test against, e.g. config/virtual-rig.yaml")
    args = ap.parse_args()
    res = run(args.cases, args.seed, args.config, plant_error=args.plant_error, uncertainty=args.uncertainty,
              truth_config=args.truth)
    errs = sorted(c.error for c in res)
    agree = sum(c.sim_unsafe == c.model_unsafe for c in res)
    missed = [c for c in res if c.sim_unsafe and not c.model_unsafe]
    print(f"cases: {len(res)}")
    print(f"level error (max of min/max/final), percentage points: median {errs[len(errs) // 2]:.2f}, "
          f"p95 {errs[int(0.95 * len(errs))]:.2f}, max {errs[-1]:.2f}")
    print(f"safe/unsafe verdict agrees: {agree}/{len(res)}")
    false_alarms = sum(c.model_unsafe and not c.sim_unsafe for c in res)
    print(f"unsafe in the simulator but predicted safe (dangerous misses): {len(missed)}")
    print(f"safe in the simulator but predicted unsafe (cautious blocks): {false_alarms}")
    for c in missed[:5]:
        print(f"  state={c.state} change={c.change} sim={c.sim_min:.1f}-{c.sim_max:.1f} "
              f"model={c.model_min:.1f}-{c.model_max:.1f}")
    if missed:
        raise SystemExit(1)   # a dangerous miss is a safety failure: fail the run (and CI)


if __name__ == "__main__":
    main()
