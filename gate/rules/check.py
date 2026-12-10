"""Check a rule file before the Gate uses it.

    .venv/bin/python -m gate.rules.check                 # uses config/sim.yaml
    .venv/bin/python -m gate.rules.check --config config/real.yaml

Errors make the Gate refuse to start (fail closed). Warnings point at gaps a reviewer
should look at, such as a writable tag with no limits or a rule with no cited source.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field

from gate.config import TagMap, load_yaml
from gate.rules.engine import ExprError, compile_expr

RANGE = {"coil": (0, 1), "holding_register": (0, 65535)}


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def check_rules(tags: TagMap, rules: dict, physics: dict | None = None) -> Report:
    rep = Report()
    names = set(tags.names())
    writable = {n for n in names if tags[n].access == "write"}
    tag_rules = rules.get("tags", {}) or {}
    approval = set(rules.get("approval_required", []) or [])
    simulate = set(rules.get("simulate_before_write", []) or [])
    seen_ids: dict[str, str] = {}

    def claim(rid: str, where: str) -> None:
        if rid in seen_ids:
            rep.errors.append(f"rule id {rid} used twice ({seen_ids[rid]} and {where})")
        seen_ids[rid] = where

    for name, r in tag_rules.items():
        if name not in names:
            rep.errors.append(f"tags.{name}: unknown tag")
            continue
        t = tags[name]
        rid = r.get("id", name)
        claim(rid, f"tags.{name}")
        if t.access != "write":
            rep.errors.append(f"{rid} ({name}): rule on a read-only tag")
        lo, hi = r.get("min"), r.get("max")
        if lo is not None and hi is not None and lo > hi:
            rep.errors.append(f"{rid} ({name}): min {lo} > max {hi}")
        if t.table in RANGE:
            plo, phi = RANGE[t.table]
            for k, v in (("min", lo), ("max", hi)):
                if v is not None and not plo <= v <= phi:
                    rep.errors.append(f"{rid} ({name}): {k} {v} outside what a {t.table} can hold ({plo}..{phi})")
        rate = r.get("max_rate_per_min")
        if rate is not None and rate <= 0:
            rep.errors.append(f"{rid} ({name}): max_rate_per_min must be positive")
        if not r.get("source"):
            rep.warnings.append(f"{rid} ({name}): no source cited (docs/engineering/rule-sources.md, T1.3)")

    for il in rules.get("interlocks", []) or []:
        rid = il.get("id", "?")
        claim(rid, "interlocks")
        try:
            compile_expr(il.get("deny", ""), names)
        except (ExprError, SyntaxError) as e:
            rep.errors.append(f"interlock {rid}: {e}")
        if not il.get("source"):
            rep.warnings.append(f"interlock {rid}: no source cited")

    for group, members in (("approval_required", approval), ("simulate_before_write", simulate)):
        for n in members - names:
            rep.errors.append(f"{group}: unknown tag '{n}'")
        for n in (members & names) - writable:
            rep.warnings.append(f"{group}: '{n}' is read-only, so this has no effect")

    for n in sorted(writable):
        if n not in tag_rules and n not in approval:
            rep.warnings.append(f"writable tag '{n}' has no limits and needs no approval")
        elif n not in simulate and n not in approval:
            rep.warnings.append(f"writable tag '{n}' is not checked by the process model")

    sim = rules.get("simulation") or {}
    if simulate and not sim.get("safe_range"):
        rep.errors.append("simulate_before_write is set but simulation.safe_range is empty")
    for tag, rng in (sim.get("safe_range") or {}).items():
        if tag not in names:
            rep.errors.append(f"simulation.safe_range: unknown tag '{tag}'")
            continue
        if rng.get("min", 0) >= rng.get("max", 1e9):
            rep.errors.append(f"simulation.safe_range.{tag}: min must be below max")
        trip = (physics or {}).get("sis_trip_level")
        if tag == "tank_level" and trip is not None and rng.get("max", 0) >= trip:
            rep.errors.append(f"simulation.safe_range.tank_level max {rng['max']} is not below the SIS trip "
                              f"{trip}: the Gate must act before the safety system does")
    if sim and sim.get("step_s", 1) <= 0:
        rep.errors.append("simulation.step_s must be positive")
    u = sim.get("param_uncertainty", 0)
    if not 0 <= u < 0.5:
        rep.errors.append(f"simulation.param_uncertainty {u} must be in 0..0.5")

    if physics and physics.get("calibrated") is False:
        rep.warnings.append("physics.calibrated is false: the process model still uses placeholder "
                            "rates (run tools/calibrate.py on the rig, T5.3)")

    unmapped = (rules.get("reads") or {}).get("unmapped", "allow")
    if unmapped not in ("allow", "deny"):
        rep.errors.append(f"reads.unmapped must be allow or deny, not {unmapped!r}")

    alarms = rules.get("alarms") or {}
    for k in ("window_s", "max_blocked", "max_writes", "max_probes"):
        if k in alarms and not (isinstance(alarms[k], (int, float)) and alarms[k] > 0):
            rep.errors.append(f"alarms.{k} must be a positive number")
    if not alarms:
        rep.warnings.append("no alarms section: attack alarms use built-in defaults")
    return rep


def check_config(config_path: str) -> Report:
    cfg = load_yaml(config_path)
    return check_rules(TagMap.load(cfg["tag_map"]), load_yaml(cfg["rules"]), cfg.get("physics"))


def main() -> None:
    ap = argparse.ArgumentParser(description="Check the Gate rule file")
    ap.add_argument("--config", default="config/sim.yaml")
    args = ap.parse_args()
    rep = check_config(args.config)
    for e in rep.errors:
        print(f"ERROR    {e}")
    for w in rep.warnings:
        print(f"warning  {w}")
    print(f"{len(rep.errors)} errors, {len(rep.warnings)} warnings")
    raise SystemExit(0 if rep.ok else 1)


if __name__ == "__main__":
    main()
