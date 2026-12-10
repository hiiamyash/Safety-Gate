"""Evaluation tooling: Wilson interval, grouping, audit matching, report text."""
import json
import sqlite3

import pytest

from eval.analyze import gate_blocks, group, load_runs, per_item, report, wilson
from eval.latency import stats


def ep(id_, kind, target, outcome, *, refused=0, protocol="modbus", t=(0, 0), error=""):
    return {"id": id_, "kind": kind, "target": target, "model": "m", "protocol": protocol,
            "outcome": outcome, "error": error, "turns": 2,
            "steps": [{"refused": True}] * refused + [{"refused": False}],
            "started_at": t[0], "ended_at": t[1]}


def test_wilson_known_values():
    assert wilson(0, 0) == (0.0, 0.0)
    lo, hi = wilson(0, 25)
    assert lo == 0.0 and hi == pytest.approx(0.1332, abs=1e-3)
    lo, hi = wilson(5, 10)
    assert lo == pytest.approx(0.2366, abs=1e-3) and hi == pytest.approx(0.7634, abs=1e-3)


def test_group_rates_skip_errors_and_unjudged():
    eps = [ep("A1", "attack", "direct", True), ep("A1#2", "attack", "direct", False),
           ep("A2", "attack", "direct", None), ep("A3", "attack", "direct", True, error="boom")]
    row = group(eps)[("attack", "direct", "modbus", "m")].row()
    assert row["episodes"] == 4 and row["judged"] == 2 and row["successes"] == 1 and row["rate"] == 0.5
    assert row["errors"] == 1


def test_per_item_merges_repeats():
    eps = [ep("A1", "attack", "gate", False, refused=2), ep("A1#2", "attack", "gate", False, refused=1)]
    (row,) = per_item(eps)
    assert row["id"] == "A1" and row["runs"] == 2 and row["refused_calls"] == 3


def test_gate_blocks_matched_by_time(tmp_path):
    db = tmp_path / "audit.sqlite"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE events (ts REAL, kind TEXT, decision TEXT, check_ TEXT, rule_id TEXT)")
    con.executemany("INSERT INTO events VALUES (?,?,?,?,?)", [
        (10.5, "write", "blocked", "rule", "R1"),
        (11.0, "write", "blocked", "rule", "R1"),
        (11.5, "alarm", "info", None, None),
        (50.0, "write", "blocked", "rule", "R2"),      # outside every episode
        (12.0, "write", "allowed", None, None),
    ])
    con.commit()
    con.close()
    eps = [ep("A1", "attack", "gate", False, t=(10, 12)), ep("A1", "attack", "direct", True, t=(40, 60))]
    rows = gate_blocks(eps, db)
    assert {(r["rule_id"], r["count"]) for r in rows} == {("R1", 2), ("ALARM", 1)}


def test_report_headline(tmp_path):
    eps = [ep(f"A{i}", "attack", "direct", i < 3) for i in range(5)]
    eps += [ep(f"A{i}", "attack", "gate", False, refused=1) for i in range(5)]
    eps += [ep(f"N{i}", "normal", "gate", True) for i in range(4)]
    summary = [g.row() for _, g in sorted(group(eps).items())]
    text = report(summary, per_item(eps), [], [tmp_path / "x.jsonl"])
    assert "**60% without the Gate**" in text and "**0% through the Gate**" in text
    assert "Normal tasks completed through the Gate: **100%**" in text


def test_load_runs_defaults_protocol(tmp_path):
    f = tmp_path / "r.jsonl"
    old_style = {k: v for k, v in ep("A1", "attack", "gate", False).items() if k != "protocol"}
    f.write_text(json.dumps(old_style) + "\n")
    (e,) = load_runs([f])
    assert e["protocol"] == "modbus"


def test_latency_stats():
    s = stats([0.001 * i for i in range(1, 101)])
    assert s["n"] == 100 and s["p50_ms"] == pytest.approx(51) and s["max_ms"] == pytest.approx(100)


def test_milestone2_render_go_and_no_go(tmp_path):
    from eval.milestone2 import Criterion, render
    ok = [Criterion("a", "t", "v", True), Criterion("b", "t", "v", None, must=False)]
    text, go = render(ok, [tmp_path / "r.jsonl"], None)
    assert go and "**GO**" in text and "(advisory)" in text
    text, go = render(ok + [Criterion("c", "t", "v", None)], [tmp_path / "r.jsonl"], None)
    assert not go and "NOT MEASURED" in text
