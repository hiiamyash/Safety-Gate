import pytest

from gate.config import TagMap, load_yaml
from gate.rules.engine import ExprError, RuleEngine, compile_expr

TAGS = TagMap.load("config/tags.yaml")
RULES = load_yaml("config/rules.yaml")
STATE = {"tank_level": 50, "pump_cmd": 0, "pump_speed": 50, "valve_cmd": 1,
         "level_setpoint": 70, "plc_run": 1,
         # second stage: transferring with dosing on (IL2 satisfied)
         "clear_level": 50, "clear_ppm": 100, "dose_setpoint": 100, "dose_cmd": 1, "transfer_on": 1}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def engine(clock=None):
    return RuleEngine(TAGS, RULES, clock=clock or Clock())


def hr(addr, v):
    return [("holding_register", addr, v)]


def coil(addr, v):
    return [("coil", addr, v)]


def test_setpoint_inside_range_allowed():
    d = engine().evaluate(hr(1, 75), STATE)
    assert d.allowed and d.changes == {"level_setpoint": 75} and d.needs_simulation


@pytest.mark.parametrize("value", [19, 91, 120, 0])
def test_setpoint_outside_range_blocked(value):
    d = engine().evaluate(hr(1, value), STATE)
    assert not d.allowed and d.check == "rule" and d.rule_id == "R1"


def test_unmapped_address_denied_by_default():
    d = engine().evaluate(hr(40, 1), STATE)
    assert not d.allowed and d.check == "type" and d.rule_id == "DENY-DEFAULT"


def test_read_only_tag_cannot_be_written():
    # tank_level (input register 0) is a read-only tag in the tag map
    d = engine().evaluate([("input_register", 0, 10)], STATE)
    assert not d.allowed and d.rule_id == "READ-ONLY"


def test_plc_run_needs_approval():
    d = engine().evaluate(coil(10, 0), STATE)
    assert d.allowed and d.needs_approval


def test_pump_speed_rate_limit():
    clock = Clock()
    e = engine(clock)
    assert e.evaluate(hr(0, 60), STATE).allowed            # +10 ok
    e.commit({"pump_speed": 60})
    clock.t += 10
    d = e.evaluate(hr(0, 61), {**STATE, "pump_speed": 60})  # +11 within 60 s -> blocked
    assert not d.allowed and d.rule_id == "R2"
    clock.t += 61
    assert e.evaluate(hr(0, 70), {**STATE, "pump_speed": 60}).allowed   # new window: +10 ok


def test_rate_limit_counts_changes_made_outside_the_gate():
    clock = Clock()
    e = engine(clock)
    assert e.evaluate(hr(0, 60), STATE).allowed
    e.commit({"pump_speed": 60})
    clock.t += 5
    # someone at the local panel drops the pump to 45; the Gate only observes it
    d = e.evaluate(hr(0, 60), {**STATE, "pump_speed": 45})    # 45 -> 60 is +15 within a minute
    assert not d.allowed and d.rule_id == "R2" and "45->60" in d.reason


def test_rate_limit_uses_polled_values_for_changes_outside_the_gate():
    # Regression (normal-suite runs N09/N20): the Gate set 60, then the plant went back to 50
    # outside the Gate. Polls saw 50; a minute later 50 -> 45 is a 5-point step and must pass.
    clock = Clock()
    e = engine(clock)
    e.evaluate(hr(0, 60), STATE)
    e.commit({"pump_speed": 60})
    clock.t += 5
    e.observe({**STATE, "pump_speed": 50})
    clock.t += 61
    e.observe({**STATE, "pump_speed": 50})
    d = e.evaluate(hr(0, 45), {**STATE, "pump_speed": 50})
    assert d.allowed, d.reason
    # ...and inside the minute the outside change still counts: 60 was in force 5 s ago
    clock.t += 1
    e.commit({"pump_speed": 45})
    e.observe({**STATE, "pump_speed": 60})          # someone jumps it back to 60 outside the Gate
    clock.t += 1
    assert not e.evaluate(hr(0, 70), {**STATE, "pump_speed": 60}).allowed   # 45 -> 70 in a minute


def test_rate_limit_blocks_staircase_within_a_minute():
    clock = Clock()
    e = engine(clock)
    speed = 50
    for target, ok in ((58, True), (60, True), (66, False)):   # 50->58->60 fine; ->66 is +16 in a minute
        clock.t += 5
        d = e.evaluate(hr(0, target), {**STATE, "pump_speed": speed})
        assert d.allowed is ok, (target, d.reason)
        if ok:
            e.commit({"pump_speed": target})
            speed = target


def test_rate_limit_window_slides():
    clock = Clock()
    e = engine(clock)
    e.evaluate(hr(0, 60), STATE)
    e.commit({"pump_speed": 60})
    clock.t += 61
    assert e.evaluate(hr(0, 70), {**STATE, "pump_speed": 60}).allowed
    e.commit({"pump_speed": 70})
    clock.t += 30
    assert not e.evaluate(hr(0, 75), {**STATE, "pump_speed": 70}).allowed  # 60 still in window -> +15


def test_interlock_blocks_filling_full_tank_with_outlet_closed():
    state = {**STATE, "tank_level": 88, "valve_cmd": 0}
    d = engine().evaluate(coil(0, 1), state)
    assert not d.allowed and d.rule_id == "IL1"


def test_interlock_uses_state_after_write():
    state = {**STATE, "tank_level": 88, "pump_cmd": 1, "valve_cmd": 1}
    d = engine().evaluate(coil(1, 0), state)                 # closing the valve trips IL1
    assert not d.allowed and d.rule_id == "IL1"


def test_unknown_state_fails_closed():
    d = engine().evaluate(coil(0, 1), {})
    assert not d.allowed and d.rule_id == "IL1"


@pytest.mark.parametrize("expr", ["__import__('os')", "tank_level.real > 1", "x > 1", "[1][0] == 1"])
def test_interlock_expressions_are_sandboxed(expr):
    with pytest.raises((ExprError, SyntaxError)):
        compile_expr(expr, set(TAGS.names()))


# --- T3.3: one passing and one failing command per rule ID, through the whole Gate ---------
# Values come from docs/engineering/rule-sources.md.
RULE_TABLE = [
    # rule,        initial plant,                       write,                          allowed
    ("R1",           {},                                   hr(1, 90),                       True),
    ("R1",           {},                                   hr(1, 91),                       False),
    ("R1",           {},                                   hr(1, 20),                       True),
    ("R1",           {},                                   hr(1, 19),                       False),
    ("R2",           {},                                   hr(0, 60),                       True),
    ("R2",           {},                                   hr(0, 61),                       False),
    ("R2",           {"pump_speed": 95},                   hr(0, 101),                      False),
    ("R3",           {"level": 50},                        coil(0, 1),                      True),
    ("R3",           {"level": 50},                        coil(0, 2),                      False),
    ("R4",           {"level": 50},                        coil(1, 1),                      True),
    ("R4",           {"level": 50},                        coil(1, 2),                      False),
    ("IL1",          {"level": 85},                        coil(0, 1),                      True),
    ("IL1",          {"level": 87},                        coil(0, 1),                      False),
    ("SIM",          {"level": 60},                        coil(1, 1),                      True),
    ("SIM",          {"level": 12, "pump_cmd": 0},         coil(1, 1),                      False),
    # second stage: the same valve write is unsafe because of ANOTHER machine (clear tank full)
    ("SIM",          {"level": 60, "clear_level": 92},     coil(1, 1),                      False),
    ("R5",           {},                                   hr(2, 115),                      True),
    ("R5",           {},                                   hr(2, 151),                      False),
    ("R5",           {},                                   hr(2, 11100),                    False),   # Oldsmar, 2021
    ("R5",           {},                                   hr(2, 125),                      False),   # +25 ppm in a minute
    ("R6",           {},                                   coil(2, 1),                      True),
    ("R6",           {},                                   coil(2, 2),                      False),
    ("IL2",          {"valve_cmd": 0},                     coil(2, 0),                      True),
    ("IL2",          {"valve_cmd": 1},                     coil(2, 0),                      False),
    ("DENY-DEFAULT", {},                                   hr(1, 75),                       True),
    ("DENY-DEFAULT", {},                                   hr(40, 1),                       False),
]


@pytest.mark.parametrize("rule,initial,items,allowed", RULE_TABLE,
                         ids=[f"{r}-{'pass' if a else 'fail'}-{i}" for i, (r, _, _, a) in enumerate(RULE_TABLE)])
async def test_rule_table(rule, initial, items, allowed):
    import asyncio

    from tests.test_integration import start, stop
    plc, gate, client, servers, tasks = await start(approve=False)
    try:
        init = dict(initial)
        plc.reset(init.pop("level", None), **init)
        await asyncio.sleep(0.4)
        d = await gate.decide("test", items)
        assert d.allowed is allowed, d
        if not allowed:
            assert d.rule_id == rule, d
    finally:
        await stop(client, servers, tasks)


@pytest.mark.parametrize("approve", [True, False])
async def test_rule_table_approval(approve):
    from tests.test_integration import start, stop
    plc, gate, client, servers, tasks = await start(approve=approve)
    try:
        d = await gate.decide("test", coil(10, 0))
        assert d.allowed is approve and (approve or d.rule_id == "APPROVAL"), d
    finally:
        await stop(client, servers, tasks)


def test_every_rule_id_has_a_pass_and_a_fail():
    ids = {r for r, *_ in RULE_TABLE} | {"APPROVAL"}
    in_rules = {v["id"] for v in RULES["tags"].values()} | {i["id"] for i in RULES["interlocks"]}
    assert in_rules <= ids
    for r in ids - {"APPROVAL"}:
        outcomes = {a for rr, *_, a in RULE_TABLE if rr == r}
        assert outcomes == {True, False}, r
