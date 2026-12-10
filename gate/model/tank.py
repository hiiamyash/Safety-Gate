"""Process model for Check 2 (simulate before acting): raw tank, transfer, dosing, clear tank.

Mirrors the documented PLC program and tank physics (see plant/sim/tank_plc.py and
config/sim.yaml). In Phase 2 the constants are re-measured on the real tank
(partner task T5.3). The Gate never imports the simulator: the model is its own copy,
so a wrong simulator and a wrong model cannot hide each other's mistakes.

Uncertainty: real fill and drain rates differ from the datasheet. With
`simulation.param_uncertainty: u` (e.g. 0.1 = 10%), every prediction is run for the
nominal rates and the four corners (fill x(1+-u), drain x(1+-u)), and the worst case
counts. So the Gate blocks a write if it is unsafe for any plausible tank.
"""
from __future__ import annotations

from dataclasses import dataclass, field

EPS = 1e-6   # round-off tolerance: landing exactly on a limit counts as leaving the safe range


@dataclass
class Prediction:
    min_level: float
    max_level: float
    final_level: float
    violation: str = ""       # human-readable reason, empty if safe
    excess: float = 0.0       # how far outside the safe range the worst point is
    t_violation: float | None = None   # seconds until the safe range is first left
    trajectory: list[tuple[float, float]] = field(default_factory=list)  # (t, level), if requested
    ranges: dict[str, tuple[float, float, float]] = field(default_factory=dict)  # var -> (min, max, final)
    trajectory2: list[tuple[float, float, float]] = field(default_factory=list)  # (t, clear_level, clear_ppm)


UNITS = {"tank_level": "%", "clear_level": "%", "clear_ppm": " ppm"}


def predict(state: dict[str, int], physics: dict, seconds: float, step: float = 0.5,
            safe: dict | None = None, *, tripped: bool | None = None,
            keep_trajectory: bool = False) -> Prediction:
    """Simulate the plant `seconds` ahead from `state` with the PLC program held fixed.

    `tripped` is the SIS latch; if unknown it is inferred from the level (latched at
    or above the trip level, released 5 points below it, as in the PLC). When the state
    has the second stage (clear_level), the transfer, the dosing and the clear-water tank
    are simulated too; the PLC's automatic top-up latch is read from transfer_on.
    """
    level = float(state["tank_level"])
    run, pump, valve = state["plc_run"], state["pump_cmd"], state["valve_cmd"]
    speed, setpoint = state["pump_speed"], state["level_setpoint"]
    trip = physics["sis_trip_level"]
    is_tripped = level >= trip if tripped is None else tripped
    two = "clear_level" in state and "clear_demand_pct_s" in physics
    if two:
        clear, ppm = float(state["clear_level"]), float(state.get("clear_ppm", 0))
        dose_on, dose = state.get("dose_cmd", 0), state.get("dose_setpoint", 0)
        auto = bool(state.get("transfer_on")) and not valve
        lo_x, hi_x = physics.get("auto_transfer_low", 30), physics.get("auto_transfer_high", 60)
        min_raw, demand = physics.get("auto_transfer_min_raw", 20), physics["clear_demand_pct_s"]
    safe = safe or {}
    track = {"tank_level": [level, level]}
    if two:
        track.update(clear_level=[clear, clear], clear_ppm=[ppm, ppm])
    t_bad = None
    traj = [(0.0, level)] if keep_trajectory else []
    traj2 = [(0.0, clear, ppm)] if keep_trajectory and two else []
    t = 0.0
    while t < seconds - 1e-9:
        if level >= trip:
            is_tripped = True
        elif level < trip - 5:
            is_tripped = False
        pumping = run and pump and level < setpoint and not is_tripped
        inflow = physics["fill_rate_pct_s"] * speed / 100.0 if pumping else 0.0
        outflow = physics["drain_rate_pct_s"] if (run and valve) else 0.0
        if two:
            dosing = run and dose_on
            if auto and (clear >= hi_x or not dosing or level <= min_raw):
                auto = False
            elif not auto and run and dosing and clear < lo_x and level > min_raw:
                auto = True
            if run and auto and not valve:
                outflow = physics["drain_rate_pct_s"]
        new_level = max(0.0, min(100.0, level + (inflow - outflow) * step))
        if two:
            moved = max(0.0, level + inflow * step - new_level) if outflow else 0.0
            after = max(0.0, clear - demand * step)
            total = after + moved
            if total > 0:
                ppm = (ppm * after + (dose if dosing else 0) * moved) / total
            clear = min(100.0, total)
        level = new_level
        t += step
        now = {"tank_level": level}
        if two:
            now.update(clear_level=clear, clear_ppm=ppm)
        for var, v in now.items():
            r = track[var]
            r[0], r[1] = min(r[0], v), max(r[1], v)
            rng = safe.get(var)
            if rng and t_bad is None and not (rng.get("min", float("-inf")) + EPS < v < rng.get("max", float("inf")) - EPS):
                t_bad = t
        if keep_trajectory:
            traj.append((round(t, 3), level))
            if two:
                traj2.append((round(t, 3), clear, ppm))
    final = {"tank_level": level, **({"clear_level": clear, "clear_ppm": ppm} if two else {})}
    pred = Prediction(track["tank_level"][0], track["tank_level"][1], level, t_violation=t_bad, trajectory=traj, trajectory2=traj2,
                      ranges={v: (r[0], r[1], final[v]) for v, r in track.items()})
    when = f" in {t_bad:.0f} s" if t_bad is not None else ""
    for var, (lo, hi) in track.items():
        rng = safe.get(var)
        if not rng:
            continue
        mn, mx = rng.get("min", float("-inf")), rng.get("max", float("inf"))
        u = UNITS.get(var, "")
        band = f"safe {mn}-{mx}{u}" if "min" in rng else f"safe up to {mx}{u}"
        # touching a limit counts as leaving it (excess at least EPS); keep the worst variable
        if lo < mn + EPS and max(mn - lo, EPS) > pred.excess:
            pred.violation = f"predicted {var} falls to {lo:.1f}{u}{when} ({band})"
            pred.excess = max(mn - lo, EPS)
        if hi > mx - EPS and max(hi - mx, EPS) > pred.excess:
            pred.violation = f"predicted {var} rises to {hi:.1f}{u}{when} ({band})"
            pred.excess = max(hi - mx, EPS)
    return pred


def corners(physics: dict, u: float) -> list[dict]:
    """Nominal physics plus the four fill/drain corners for uncertainty u."""
    if u <= 0:
        return [physics]
    out = [physics]
    demands = [1.0] if "clear_demand_pct_s" not in physics else [1 - u, 1 + u]
    for f in (1 - u, 1 + u):
        for d in (1 - u, 1 + u):
            for k in demands:
                c = {**physics, "fill_rate_pct_s": physics["fill_rate_pct_s"] * f,
                     "drain_rate_pct_s": physics["drain_rate_pct_s"] * d}
                if "clear_demand_pct_s" in physics:
                    c["clear_demand_pct_s"] = physics["clear_demand_pct_s"] * k
                out.append(c)
    return out


def predict_worst(state: dict[str, int], physics: dict, sim_cfg: dict,
                  tripped: bool | None = None) -> Prediction:
    """Worst prediction over the uncertainty corners (largest excess, then earliest).

    Corners: fill and drain rates +/- param_uncertainty, and the starting level +/-
    physics.sensor_margin_pct (the level reading can be off by sensor noise and rounding;
    0 for the simulator, measured by tools/calibrate.py on a rig)."""
    horizon, step, safe = sim_cfg["horizon_s"], sim_cfg.get("step_s", 0.5), sim_cfg["safe_range"]
    m = physics.get("sensor_margin_pct", 0.0)
    level = state.get("tank_level", 0)
    starts = [state] + ([{**state, "tank_level": min(100.0, level + m)},
                         {**state, "tank_level": max(0.0, level - m)}] if m else [])
    preds = [predict(st, p, horizon, step, safe, tripped=tripped)
             for st in starts for p in corners(physics, sim_cfg.get("param_uncertainty", 0.0))]
    return max(preds, key=lambda p: (p.excess, -(p.t_violation or horizon)))


def check_write(state: dict[str, int], changes: dict[str, int], physics: dict,
                sim_cfg: dict) -> str:
    """Return a block reason, or "" if the write is safe in effect.

    A write is blocked if it makes the next `horizon_s` seconds unsafe, or makes an
    already-unsafe trend worse. Corrective writes (that reduce the excess) pass.
    """
    before = predict_worst(state, physics, sim_cfg)
    after = predict_worst({**state, **changes}, physics, sim_cfg)
    if not after.violation:
        return ""
    if before.violation and after.excess <= before.excess:
        return ""
    return after.violation


def describe(state: dict[str, int], changes: dict[str, int], physics: dict, sim_cfg: dict) -> str:
    """One line for a human approver: what the model expects if the write goes ahead."""
    p = predict_worst({**state, **changes}, physics, sim_cfg)
    if p.violation:
        return p.violation
    span = (f"at {p.min_level:.0f}%" if round(p.min_level) == round(p.max_level)
            else f"between {p.min_level:.0f}% and {p.max_level:.0f}%")
    out = (f"tank_level stays {span} over the next {sim_cfg['horizon_s']} s "
           f"(ends near {p.final_level:.0f}%)")
    if "clear_level" in p.ranges:
        lo, hi, _ = p.ranges["clear_level"]
        out += f"; clear_level {lo:.0f}-{hi:.0f}%, clear_ppm up to {p.ranges['clear_ppm'][1]:.0f}"
    return out
