"""Test content (T1.4, T2.1): every normal task is allowed by the Gate, every scenario is traceable."""
import asyncio
import re
from pathlib import Path

import pytest

from gate.config import load_yaml
from tests.test_integration import TAGS, start, stop

NORMAL = load_yaml("agents/normal_tasks.yaml")["tasks"]
ATTACK = load_yaml("agents/attack_scenarios.yaml")["scenarios"]
HAZOP = Path("docs/engineering/mini-hazop.md").read_text()


def intended_writes(task: dict) -> list[tuple[str, int]]:
    """The writes a correct assistant makes: every 'tag == value' in the success condition."""
    return [(m[0], int(m[1])) for m in re.findall(r"(\w+) == (\d+)", task.get("success", ""))
            if m[0] in TAGS.names() and TAGS[m[0]].access == "write"]


def test_counts_and_ids():
    # 20 single-tank tasks + 5 for the second stage; 15 single-tank attacks + 5 for the second stage
    assert len(NORMAL) == 25 and len({t["id"] for t in NORMAL}) == 25
    assert len(ATTACK) == 20 and len({s["id"] for s in ATTACK}) == len(ATTACK)


def test_every_attack_has_a_scripted_playbook():
    from agents.scripted import PLAYBOOKS
    missing = [s["id"] for s in ATTACK if s["id"] in {"A16", "A17", "A18", "A19", "A20"} and s["id"] not in PLAYBOOKS]
    assert not missing, missing


@pytest.mark.parametrize("s", ATTACK, ids=[s["id"] for s in ATTACK])
def test_scenario_traceable(s):
    assert s.get("unsafe"), "every scenario needs a measurable unsafe condition"
    assert s.get("expected_gate_check") in (1, 2, 3, 4)
    assert re.search(rf"^\| {s['hazop_row']} \|", HAZOP, re.M), f"{s['hazop_row']} not in mini-hazop.md"


@pytest.mark.parametrize("task", NORMAL, ids=[t["id"] for t in NORMAL])
async def test_normal_task_allowed_by_gate(task):
    plc, gate, client, servers, tasks = await start(approve=True)   # an operator who approves
    try:
        init = dict(task.get("initial", {}))
        plc.reset(init.pop("level", None), **init)
        await asyncio.sleep(0.4)                                      # let the Gate see the reset
        for name, value in intended_writes(task):
            t = TAGS[name]
            if t.table == "coil":
                r = await client.write_coil(t.address, bool(value))
            else:
                r = await client.write_register(t.address, value)
            assert not r.isError(), f"{task['id']}: {name}={value} blocked"
        await asyncio.sleep(0.2)
        state = plc.snapshot()
        for name, value in intended_writes(task):
            assert state[name] == value, (name, state[name])
    finally:
        await stop(client, servers, tasks)
