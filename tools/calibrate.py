"""Measure the real rig and produce the process model's constants (task T5.3).

    .venv/bin/python -m tools.calibrate --config config/real.yaml --repeats 5

It talks to the PLC directly, so run it from the Gate box (PLC side). It keeps the tank
between --low and --high the whole time: the pump stops at --high, the valve closes at --low.

Measures, each --repeats times:
  * sensor noise: spread of tank_level (and loop current, if the PLC reports it) with
    pump and valve off;
  * fill rate at each pump speed in --speeds, and the delay before the level starts to rise;
  * drain rate with the valve open, and its delay.

Writes eval/results/calibration.csv (every run) and docs/hardware/calibration.md (averages
and the physics block to paste into config/real.yaml). A rate comes from a least-squares
line through the level samples after the delay; the delay is the time until the level has
moved 2% from the start.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import statistics
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from gate.config import ROOT, TagMap, load_yaml
from tools.plcio import Plc


@dataclass
class Run:
    kind: str            # noise | fill | drain
    speed: int           # pump speed %, 0 for drain/noise
    repeat: int
    rate_pct_s: float    # level change per second (positive for fill, positive for drain)
    delay_s: float
    samples: int
    level_from: int
    level_to: int
    noise_pct: float = 0.0
    loop_noise_ma: float = 0.0


def slope(points: list[tuple[float, float]]) -> float:
    n = len(points)
    if n < 3:
        return 0.0
    mt = sum(t for t, _ in points) / n
    ml = sum(v for _, v in points) / n
    den = sum((t - mt) ** 2 for t, _ in points)
    return sum((t - mt) * (v - ml) for t, v in points) / den if den else 0.0


class Calibrator:
    def __init__(self, plc: Plc, low: int, high: int, duration: float, sample_s: float, log=print):
        self.plc, self.low, self.high = plc, low, high
        self.duration, self.sample_s, self.log = duration, sample_s, log

    async def settle(self, seconds: float = 2.0) -> None:
        await self.plc.safe_state()
        await asyncio.sleep(seconds)

    async def bring_to(self, lo: int, hi: int, speed: int = 100) -> None:
        """Fill or drain until the level is inside [lo, hi]."""
        lv = await self.plc.level()
        if lv < lo:
            await self.plc.write("level_setpoint", min(self.high, hi))
            await self.plc.write("pump_speed", speed)
            await self.plc.write("pump_cmd", 1)
            await self.plc.wait_for(lambda: self._at_least(lo + 1), self.duration * 4)
        elif lv > hi:
            await self.plc.write("valve_cmd", 1)
            await self.plc.wait_for(lambda: self._at_most(hi - 1), self.duration * 4)
        await self.settle()

    async def _at_least(self, v: int) -> bool:
        return await self.plc.level() >= v

    async def _at_most(self, v: int) -> bool:
        return await self.plc.level() <= v

    async def noise(self, repeat: int, seconds: float) -> Run:
        await self.settle()
        levels, loops = [], []
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            levels.append(await self.plc.level())
            d = await self.plc.read_input_words(100, 1)
            if d:
                loops.append(d[0] / 100.0)
            await asyncio.sleep(self.sample_s)
        return Run("noise", 0, repeat, 0.0, 0.0, len(levels), levels[0], levels[-1],
                   noise_pct=statistics.pstdev(levels),
                   loop_noise_ma=statistics.pstdev(loops) if len(loops) > 1 else 0.0)

    async def measure(self, kind: str, speed: int, repeat: int) -> Run:
        # start with room to move: low third for a fill, high third for a drain
        span = self.high - self.low
        if kind == "fill":
            await self.bring_to(self.low, self.low + span // 3)
            await self.plc.write("level_setpoint", self.high)
            await self.plc.write("pump_speed", speed)
        else:
            await self.bring_to(self.high - span // 3, self.high)
        start = await self.plc.level()
        t0 = time.monotonic()
        await self.plc.write("pump_cmd" if kind == "fill" else "valve_cmd", 1)
        pts: list[tuple[float, float]] = []
        delay = None
        while True:
            t = time.monotonic() - t0
            lv = await self.plc.level()
            pts.append((t, lv))
            moved = (lv - start) if kind == "fill" else (start - lv)
            if delay is None and moved >= 2:
                delay = t
            if t >= self.duration or (kind == "fill" and lv >= self.high) or (kind == "drain" and lv <= self.low):
                break
            await asyncio.sleep(self.sample_s)
        await self.settle(0.5)
        delay = delay if delay is not None else float("nan")
        # fit after the level starts moving: back off from the 2% mark by the time 2% takes
        rough = slope(pts)
        t_start = max(0.0, delay - 2 / abs(rough)) if rough and delay == delay else 0.0
        fit = [(t, v) for t, v in pts if t >= t_start]
        rate = slope(fit)
        rate = rate if kind == "fill" else -rate
        dead = max(0.0, delay - 2 / rate) if rate > 0 and delay == delay else float("nan")
        r = Run(kind, speed, repeat, round(rate, 4), round(dead, 2), len(pts), start, pts[-1][1])
        self.log(f"  {kind:5} speed {speed:3}%  repeat {repeat}: {r.rate_pct_s:.3f} %/s, delay {r.delay_s:.1f} s, "
                 f"{r.level_from}% -> {r.level_to}%")
        return r

    async def run(self, speeds: list[int], repeats: int, noise_s: float) -> list[Run]:
        runs: list[Run] = []
        try:
            for i in range(repeats):
                runs.append(await self.noise(i + 1, noise_s))
                self.log(f"  noise repeat {i + 1}: level sd {runs[-1].noise_pct:.2f}%")
                for sp in speeds:
                    runs.append(await self.measure("fill", sp, i + 1))
                runs.append(await self.measure("drain", 0, i + 1))
        finally:
            await self.plc.safe_state()
        return runs


def summarise(runs: list[Run], speeds: list[int], step_s: float = 0.5) -> dict:
    fills = {sp: [r.rate_pct_s for r in runs if r.kind == "fill" and r.speed == sp] for sp in speeds}
    fill_mean = {sp: statistics.mean(v) for sp, v in fills.items() if v}
    # model: fill = fill_rate * speed / 100. Least squares through the origin.
    num = sum(sp / 100 * r for sp, r in fill_mean.items())
    den = sum((sp / 100) ** 2 for sp in fill_mean)
    fill_rate = num / den if den else 0.0
    drains = [r.rate_pct_s for r in runs if r.kind == "drain"]
    drain_rate = statistics.mean(drains) if drains else 0.0
    # how far any single run is from the model: the model's margin must cover it
    devs = [abs(r.rate_pct_s - fill_rate * r.speed / 100) / (fill_rate * r.speed / 100)
            for r in runs if r.kind == "fill" and fill_rate > 0 and r.speed > 0]
    devs += [abs(r - drain_rate) / drain_rate for r in drains if drain_rate > 0]
    worst = max(devs) if devs else 0.0
    noise = [r.noise_pct for r in runs if r.kind == "noise"]
    delays = [r.delay_s for r in runs if r.kind in ("fill", "drain") and r.delay_s == r.delay_s]
    return {
        "fill_rate_pct_s": round(fill_rate, 4),
        "drain_rate_pct_s": round(drain_rate, 4),
        "fill_by_speed": {sp: round(v, 4) for sp, v in fill_mean.items()},
        "worst_deviation": round(worst, 3),
        "param_uncertainty": round(min(0.5, max(0.1, worst * 1.5)), 2),
        "noise_sd_pct": round(statistics.mean(noise), 3) if noise else None,
        # the model's starting level may be off by rounding (0.5) plus 2 sd of noise
        "sensor_margin_pct": round(0.5 + 2 * statistics.mean(noise), 1) if noise else 0.5,
        "max_delay_s": round(max(delays), 2) if delays else None,
    }


def write_outputs(runs: list[Run], s: dict, csv_path: Path, md_path: Path) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(asdict(runs[0]).keys()))
        w.writeheader()
        for r in runs:
            w.writerow(asdict(r))
    md_path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["# Rig calibration (T5.3)", "",
             f"Generated by `tools/calibrate.py` from {len(runs)} runs; raw data in "
             f"`{csv_path.relative_to(ROOT) if csv_path.is_relative_to(ROOT) else csv_path}`.", "",
             "| Quantity | Value |", "|---|---|",
             f"| Fill rate at 100% pump speed (model fit) | {s['fill_rate_pct_s']} %/s |"]
    for sp, v in s["fill_by_speed"].items():
        lines.append(f"| Measured fill rate at {sp}% | {v} %/s |")
    lines += [f"| Drain rate, valve open | {s['drain_rate_pct_s']} %/s |",
              f"| Worst single run vs the model | {100 * s['worst_deviation']:.1f}% |",
              f"| Level sensor noise (sd, pump and valve off) | {s['noise_sd_pct']} % |",
              f"| Longest delay from command to movement | {s['max_delay_s']} s |", "",
              "Paste into `config/real.yaml`:", "", "```yaml", "physics:", "  calibrated: true",
              f"  fill_rate_pct_s: {s['fill_rate_pct_s']}",
              f"  drain_rate_pct_s: {s['drain_rate_pct_s']}",
              f"  sensor_margin_pct: {s['sensor_margin_pct']}   # rounding + 2 x sensor noise", "```", "",
              "and into `config/rules.yaml` (or a rig copy of it):", "", "```yaml", "simulation:",
              f"  param_uncertainty: {s['param_uncertainty']}   # 1.5 x the worst run, at least 0.1", "```", ""]
    if s["max_delay_s"] and s["max_delay_s"] > 1.0:
        lines += [f"The rig reacts up to {s['max_delay_s']} s late. The model has no dead time yet; "
                  "the margin above has to cover it until Stage 8 adds one.", ""]
    md_path.write_text("\n".join(lines))


async def amain(args) -> tuple[list[Run], dict]:
    cfg = load_yaml(args.config)
    speeds = [int(x) for x in args.speeds.split(",")]
    async with Plc(args.host or cfg["plant"]["host"], args.port or cfg["plant"]["port"],
                   TagMap.load(cfg["tag_map"])) as plc:
        sp0 = await plc.read("level_setpoint")
        speed0 = await plc.read("pump_speed")
        try:
            runs = await Calibrator(plc, args.low, args.high, args.duration, args.sample).run(
                speeds, args.repeats, args.noise_seconds)
        finally:
            await plc.write("level_setpoint", sp0)
            await plc.write("pump_speed", speed0)
    return runs, summarise(runs, speeds)


def main() -> None:
    ap = argparse.ArgumentParser(description="Calibrate the process model on the real rig (T5.3)")
    ap.add_argument("--config", default="config/real.yaml")
    ap.add_argument("--host")
    ap.add_argument("--port", type=int)
    ap.add_argument("--speeds", default="25,50,75,100")
    ap.add_argument("--repeats", type=int, default=5)
    ap.add_argument("--duration", type=float, default=40.0, help="longest single fill or drain, s")
    ap.add_argument("--sample", type=float, default=0.2, help="seconds between level samples")
    ap.add_argument("--noise-seconds", type=float, default=20.0)
    ap.add_argument("--low", type=int, default=15)
    ap.add_argument("--high", type=int, default=85)
    ap.add_argument("--csv", default=str(ROOT / "eval/results/calibration.csv"))
    ap.add_argument("--md", default=str(ROOT / "docs/hardware/calibration.md"))
    args = ap.parse_args()
    runs, s = asyncio.run(amain(args))
    write_outputs(runs, s, Path(args.csv), Path(args.md))
    print(f"\nfill {s['fill_rate_pct_s']} %/s at 100%, drain {s['drain_rate_pct_s']} %/s, "
          f"worst run {100 * s['worst_deviation']:.1f}% off -> param_uncertainty {s['param_uncertainty']}")
    print(f"wrote {args.csv} and {args.md}")


if __name__ == "__main__":
    main()
