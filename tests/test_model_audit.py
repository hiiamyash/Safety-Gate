from gate.audit.log import AuditLog
from gate.config import load_yaml
from gate.model.tank import check_write, predict

PHYS = load_yaml("config/sim.yaml")["physics"]
SIM = load_yaml("config/rules.yaml")["simulation"]
BASE = {"tank_level": 50, "pump_cmd": 0, "pump_speed": 50, "valve_cmd": 0,
        "level_setpoint": 70, "plc_run": 1}


def test_pump_stops_at_setpoint():
    p = predict({**BASE, "pump_cmd": 1, "pump_speed": 100}, PHYS, 120)
    assert 69 <= p.max_level <= 71


def test_opening_valve_on_low_tank_is_blocked():
    reason = check_write({**BASE, "tank_level": 15}, {"valve_cmd": 1}, PHYS, SIM)
    assert "falls to" in reason and "in 30 s" in reason and "safe 5-95%" in reason


def test_opening_valve_on_healthy_tank_is_allowed():
    assert check_write(BASE, {"valve_cmd": 1}, PHYS, SIM) == ""


def test_corrective_write_allowed_even_when_trend_is_unsafe():
    draining = {**BASE, "tank_level": 12, "valve_cmd": 1}
    assert check_write(draining, {"valve_cmd": 0}, PHYS, SIM) == ""


def test_audit_chain_detects_tampering(tmp_path):
    db = tmp_path / "a.sqlite"
    a = AuditLog(db)
    for i in range(5):
        a.record("c", "write", "allowed", tag="pump_speed", value=i)
    assert a.verify() == (True, None)
    a.db.execute("UPDATE events SET value='99' WHERE id=3")
    a.db.commit()
    ok, bad = a.verify()
    assert not ok and bad == 3


def test_audit_chain_survives_restart(tmp_path):
    db = tmp_path / "a.sqlite"
    a = AuditLog(db)
    a.record("c", "write", "allowed")
    a.close()
    b = AuditLog(db)
    b.record("c", "write", "blocked")
    assert b.verify() == (True, None)


# --- Stage 5: uncertainty, SIS latch, timing, approver text, model vs simulator ----------
from gate.model.tank import describe, predict_worst  # noqa: E402


def test_uncertainty_margin_blocks_borderline_drain():
    state = {**BASE, "tank_level": 24}            # nominal: 24 - 18 = 6% (safe); +10% drain: 4.2%
    assert check_write(state, {"valve_cmd": 1}, PHYS, {**SIM, "param_uncertainty": 0}) == ""
    assert "falls to" in check_write(state, {"valve_cmd": 1}, PHYS, {**SIM, "param_uncertainty": 0.1})


def test_sis_latch_keeps_pump_off_until_reset_band():
    state = {**BASE, "tank_level": 96, "pump_cmd": 1, "pump_speed": 100, "level_setpoint": 99}
    latched = predict(state, PHYS, 20, tripped=True)
    assert latched.max_level == 96                 # pump stays off: below trip but above 93
    free = predict(state, PHYS, 20, tripped=False)
    assert free.max_level > 96


def test_time_to_violation_reported():
    p = predict({**BASE, "tank_level": 15, "valve_cmd": 1}, PHYS, 60, safe=SIM["safe_range"])
    assert p.t_violation is not None and 33 <= p.t_violation <= 34   # (15-5)/0.3 = 33.3 s
    assert "in 34 s" in p.violation or "in 33 s" in p.violation


def test_worst_case_is_never_milder_than_nominal():
    state = {**BASE, "tank_level": 30, "valve_cmd": 1}
    nominal = predict(state, PHYS, SIM["horizon_s"], SIM["step_s"], SIM["safe_range"])
    worst = predict_worst(state, PHYS, SIM)
    assert worst.min_level <= nominal.min_level


def test_describe_for_approver():
    assert describe(BASE, {"level_setpoint": 80}, PHYS, SIM).startswith("tank_level stays")
    assert "falls to" in describe({**BASE, "tank_level": 15}, {"valve_cmd": 1}, PHYS, SIM)


def test_model_matches_simulator_and_margin_covers_10pct_plant_error():
    from eval.model_check import run
    exact = run(300, seed=3, uncertainty=0)
    assert max(c.error for c in exact) < 0.5 and all(c.sim_unsafe == c.model_unsafe for c in exact)
    off = run(600, seed=4, plant_error=0.1, uncertainty=0.1)
    assert not [c for c in off if c.sim_unsafe and not c.model_unsafe]   # no dangerous misses
