"""Virtual rig (simulator imperfections) and the sensor margin in the model."""
import statistics

from gate.config import TagMap, load_yaml
from gate.model.tank import predict_worst
from plant.sim.tank_plc import TankPLC

TAGS = TagMap.load("config/tags-single.yaml")   # the bench rig the virtual rig imitates
SIM = load_yaml("config/sim.yaml")["physics"]
VR = load_yaml("config/virtual-rig.yaml")["physics"]
SIM_CFG = load_yaml("config/rules.yaml")["simulation"]


def run(plc, seconds, dt=0.1):
    for _ in range(round(seconds / dt)):
        plc.step(dt)


def test_defaults_are_ideal():
    plc = TankPLC(TAGS, SIM)
    plc.reset(level=50, valve_cmd=1, pump_cmd=0)
    run(plc, 10)
    assert abs(plc.level - 47.0) < 1e-6


def test_actuator_delay():
    plc = TankPLC(TAGS, {**SIM, "realism": {"actuator_delay_s": 2.0}})
    plc.reset(level=50, valve_cmd=1)
    run(plc, 1.5)
    assert plc.level == 50.0                     # valve not open yet
    run(plc, 2.0)
    assert plc.level < 50.0


def test_torricelli_drain_slower_when_low():
    phys = {**SIM, "realism": {"drain_law": "torricelli", "drain_ref_level": 50}}
    hi, lo = TankPLC(TAGS, phys), TankPLC(TAGS, phys)
    hi.reset(level=90, valve_cmd=1)
    lo.reset(level=10, valve_cmd=1)
    run(hi, 5)
    run(lo, 5)
    assert (90 - hi.level) > 0.3 * 5 * 1.2 and (10 - lo.level) < 0.3 * 5 * 0.6


def test_sensor_noise_on_reported_level_only():
    plc = TankPLC(TAGS, {**SIM, "realism": {"sensor_noise_sd": 1.0, "seed": 3}})
    plc.reset(level=50, pump_cmd=0)
    seen = []
    for _ in range(300):
        plc.step(0.1)
        seen.append(plc.get("tank_level"))
    assert plc.level == 50.0 and 0.5 < statistics.pstdev(seen) < 1.6


def test_sensor_margin_widens_the_worst_case():
    state = {"tank_level": 6, "pump_cmd": 0, "valve_cmd": 0, "pump_speed": 50, "level_setpoint": 70, "plc_run": 1}
    assert not predict_worst(state, SIM, SIM_CFG).violation
    assert predict_worst(state, {**SIM, "sensor_margin_pct": 2.0}, SIM_CFG).violation


def test_virtual_rig_config_differs_from_datasheet():
    r = VR["realism"]
    assert r["fill_scale"] != 1 and r["drain_law"] == "torricelli" and r["sensor_noise_sd"] > 0
