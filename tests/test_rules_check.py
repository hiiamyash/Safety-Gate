"""Rule-file checker: the shipped rules pass, broken ones are caught."""
import copy

from gate.config import TagMap, load_yaml
from gate.rules.check import check_config, check_rules

TAGS = TagMap.load("config/tags.yaml")
RULES = load_yaml("config/rules.yaml")
PHYS = load_yaml("config/sim.yaml")["physics"]


def check(mutate):
    rules = copy.deepcopy(RULES)
    mutate(rules)
    return check_rules(TAGS, rules, PHYS)


def test_shipped_rules_are_clean():
    rep = check_config("config/sim.yaml")
    assert rep.ok and not rep.warnings


def test_min_above_max():
    rep = check(lambda r: r["tags"]["level_setpoint"].update(min=95))
    assert any("min 95 > max 90" in e for e in rep.errors)


def test_value_outside_register_or_coil():
    rep = check(lambda r: r["tags"]["pump_cmd"].update(max=2))
    assert any("outside what a coil can hold" in e for e in rep.errors)


def test_unknown_tag_and_bad_interlock():
    def m(r):
        r["tags"]["ghost"] = {"id": "R9", "max": 1}
        r["interlocks"].append({"id": "IL2", "deny": "__import__('os')"})
    rep = check(m)
    assert any("ghost" in e for e in rep.errors) and any("IL2" in e for e in rep.errors)


def test_duplicate_rule_id():
    rep = check(lambda r: r["tags"]["pump_cmd"].update(id="R1"))
    assert any("R1 used twice" in e for e in rep.errors)


def test_safe_range_must_be_tighter_than_sis():
    rep = check(lambda r: r["simulation"]["safe_range"]["tank_level"].update(max=98))
    assert any("SIS trip" in e for e in rep.errors)


def test_rule_on_read_only_tag():
    rep = check(lambda r: r["tags"].update(tank_level={"id": "R8", "max": 90, "source": "x"}))
    assert any("read-only" in e for e in rep.errors)


def test_unprotected_writable_tag_warns():
    rep = check(lambda r: r["tags"].pop("valve_cmd"))
    assert rep.ok and "writable tag 'valve_cmd' has no limits and needs no approval" in rep.warnings


def test_missing_source_warns():
    rep = check(lambda r: r["tags"]["level_setpoint"].pop("source"))
    assert rep.ok and any("R1" in w and "source" in w for w in rep.warnings)
