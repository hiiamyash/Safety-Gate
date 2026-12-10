"""Read-only analytics over the Gate's audit log and approvals queue, for the console.

Every connection opens the databases with `mode=ro`, so nothing here can change the hash
chain. The only write the console can make is an approval decision, and that goes through
gate.approval.queue.ApprovalQueue.decide (see console/server.py).
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path

from gate.audit.log import FIELDS, GENESIS, _digest
from gate.model.tank import corners, predict, predict_worst

# ---------------------------------------------------------------- connections


@contextmanager
def ro(path: Path):
    if not Path(path).exists():
        yield None
        return
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        yield db
    finally:
        db.close()


# ---------------------------------------------------------------- alarms

ALARM_CLASSES = [
    # (pattern, category, severity, title)
    (r"^AUDIT LOG INTEGRITY FAILURE", "integrity", "critical", "Audit log integrity failure"),
    (r"^ATTACK ALARM \[scan\]", "attack", "critical", "Reconnaissance scan"),
    (r"^ATTACK ALARM \[blocked\]", "attack", "critical", "Repeated blocked commands"),
    (r"^ATTACK ALARM \[burst\]", "attack", "serious", "Write burst"),
    (r"^ATTACK ALARM", "attack", "serious", "Attack alarm"),
    (r"^PLANT TRENDING UNSAFE", "process", "serious", "Plant trending unsafe"),
    (r"^PLANT STATE STALE", "comms", "warning", "PLC data stale"),
    (r"back inside safe range|restored|recovered", "process", "cleared", "Condition cleared"),
]


def classify_alarm(msg: str) -> dict:
    for pat, cat, sev, title in ALARM_CLASSES:
        if re.search(pat, msg or ""):
            return {"category": cat, "severity": sev, "title": title}
    return {"category": "other", "severity": "warning", "title": "Alarm"}


def alarm_subject(msg: str) -> str | None:
    m = re.match(r"ATTACK ALARM \[\w+\] (\S+):", msg or "")
    return m.group(1) if m else None


# ---------------------------------------------------------------- overview


def _range(earliest, latest):
    where, params = [], []
    if earliest is not None:
        where.append("ts >= ?")
        params.append(earliest)
    if latest is not None:
        where.append("ts <= ?")
        params.append(latest)
    return (" AND ".join(where) or "1=1"), params


def overview(audit: Path, approvals: Path, earliest: float | None, latest: float | None) -> dict:
    out = {"kpi": {}, "timeline": [], "by_check": [], "by_rule": [], "by_tag": [], "top_clients": [],
           "alarms": [], "recent_blocks": [], "span": None, "start": earliest}
    with ro(audit) as db:
        if db is None:
            return out
        w, p = _range(earliest, latest)
        k = {"events": 0, "writes": 0, "allowed": 0, "blocked": 0, "bypassed": 0, "plc_error": 0,
             "approvals": 0, "approved": 0, "alarms": 0, "clients": 0, "probes": 0}
        k["events"] = db.execute(f"SELECT COUNT(*) FROM events WHERE {w}", p).fetchone()[0]
        for kind, decision, n in db.execute(f"SELECT kind, decision, COUNT(*) FROM events WHERE {w} "
                                            "GROUP BY kind, decision", p):
            if kind in ("write", "unknown"):
                k["writes"] += n
                if decision in k:
                    k[decision] += n
            elif kind == "approval":
                k["approvals"] += n
                k["approved"] += n if decision == "allowed" else 0
            elif kind == "alarm":
                k["alarms"] += n
        k["clients"] = db.execute(f"SELECT COUNT(DISTINCT client) FROM events WHERE {w} AND client != 'gate'",
                                  p).fetchone()[0]
        k["probes"] = db.execute(f"SELECT COUNT(*) FROM events WHERE {w} AND rule_id IN "
                                 "('DENY-DEFAULT','UNMAPPED-READ') OR (kind='unknown' AND " + w + ")",
                                 p + p).fetchone()[0]
        k["block_rate"] = round(100 * k["blocked"] / k["writes"], 2) if k["writes"] else 0.0
        out["kpi"] = k

        t0, t1 = db.execute(f"SELECT MIN(ts), MAX(ts) FROM events WHERE {w}", p).fetchone()
        lo = earliest if earliest is not None else t0
        hi = latest if latest is not None else t1
        if lo is not None and hi is not None:
            from console.query import nice_span
            span = nice_span(max(hi - lo, 1) / 60)
            start = (lo // span) * span
            out["span"], out["start"], out["end"] = span, start, hi
            out["timeline"] = [
                {"t": start + b * span, "decision": d, "n": n}
                for b, d, n in db.execute(
                    f"SELECT CAST((ts - ?) / ? AS INTEGER) b, decision, COUNT(*) FROM events "
                    f"WHERE {w} AND kind IN ('write','unknown') GROUP BY b, decision", [start, span] + p)]
            out["alarm_marks"] = [
                {"t": ts, **classify_alarm(r), "message": r}
                for ts, r in db.execute(f"SELECT ts, reason FROM events WHERE {w} AND kind='alarm' "
                                        "ORDER BY id DESC LIMIT 200", p)]
        out["by_check"] = [{"check": c or "(none)", "n": n} for c, n in db.execute(
            f"SELECT check_, COUNT(*) n FROM events WHERE {w} AND decision='blocked' "
            "AND kind IN ('write','unknown') GROUP BY check_ ORDER BY n DESC", p)]
        out["by_rule"] = [{"rule": r or "(none)", "check": c, "n": n} for r, c, n in db.execute(
            f"SELECT rule_id, check_, COUNT(*) n FROM events WHERE {w} AND decision='blocked' "
            "AND kind IN ('write','unknown') GROUP BY rule_id ORDER BY n DESC LIMIT 12", p)]
        from console.query import TAG_SQL
        out["by_tag"] = [{"tag": t or "(unmapped)", "allowed": a, "blocked": b} for t, a, b in db.execute(
            f"SELECT {TAG_SQL} tg, SUM(decision='allowed'), SUM(decision='blocked') FROM events WHERE {w} "
            "AND kind IN ('write','unknown') GROUP BY tg ORDER BY COUNT(*) DESC LIMIT 10", p)]
        out["top_clients"] = [{"client": c, "writes": n, "blocked": b} for c, n, b in db.execute(
            f"SELECT client, COUNT(*), SUM(decision='blocked') FROM events WHERE {w} "
            "AND kind IN ('write','unknown') GROUP BY client ORDER BY SUM(decision='blocked') DESC, COUNT(*) DESC "
            "LIMIT 8", p)]
        out["alarms"] = [{"id": i, "ts": ts, "client": c, "message": r, **classify_alarm(r)}
                         for i, ts, c, r in db.execute(
                             f"SELECT id, ts, client, reason FROM events WHERE {w} AND kind='alarm' "
                             "ORDER BY id DESC LIMIT 8", p)]
        keys = ("id", "ts", "client", "tag", "value", "check", "rule", "reason")
        out["recent_blocks"] = [dict(zip(keys, r)) for r in db.execute(
            f"SELECT id, ts, client, {TAG_SQL}, value, check_, rule_id, reason FROM events WHERE {w} "
            "AND decision='blocked' AND kind IN ('write','unknown') ORDER BY id DESC LIMIT 10", p)]
    out["kpi"]["pending_approvals"] = len(approvals_pending(approvals))
    return out


# ---------------------------------------------------------------- plant


def tag_state(audit: Path) -> tuple[dict[str, int], float | None]:
    with ro(audit) as db:
        if db is None:
            return {}, None
        try:
            rows = db.execute("SELECT tag, value, ts FROM tag_state").fetchall()
        except sqlite3.OperationalError:
            return {}, None
    if not rows:
        return {}, None
    return {t: int(v) for t, v, _ in rows}, max(ts for *_, ts in rows)


class PlantHistory:
    """tag_state holds only the latest values, so the console samples it once a second."""

    def __init__(self, keep_s: float = 3600):
        self.keep_s = keep_s
        self.points: deque = deque()
        self.last_ts = None

    def sample(self, audit: Path) -> None:
        values, ts = tag_state(audit)
        now = time.time()
        if ts is not None and values:
            self.points.append({"t": now, **values, "fresh": now - ts < 5})
        while self.points and self.points[0]["t"] < now - self.keep_s:
            self.points.popleft()

    def since(self, t: float) -> list[dict]:
        return [p for p in self.points if p["t"] >= t]


def forecast(state: dict, physics: dict, sim_cfg: dict) -> dict | None:
    """The Gate's own model: nominal trajectory and the envelope over the uncertainty corners."""
    need = ("tank_level", "plc_run", "pump_cmd", "valve_cmd", "pump_speed", "level_setpoint")
    if not physics or any(n not in state for n in need):
        return None
    horizon, step = sim_cfg["horizon_s"], sim_cfg.get("step_s", 0.5)
    safe = sim_cfg["safe_range"]
    m = physics.get("sensor_margin_pct", 0.0)
    level = state["tank_level"]
    starts = [state] + ([{**state, "tank_level": min(100.0, level + m)},
                         {**state, "tank_level": max(0.0, level - m)}] if m else [])
    preds = [predict(st, p, horizon, step, safe, keep_trajectory=True)
             for st in starts for p in corners(physics, sim_cfg.get("param_uncertainty", 0.0))]
    trajs = [pr.trajectory for pr in preds]
    nominal = trajs[0]
    lo = [min(t[i][1] for t in trajs) for i in range(len(nominal))]
    hi = [max(t[i][1] for t in trajs) for i in range(len(nominal))]
    worst = predict_worst(state, physics, sim_cfg)
    out = {"t": [round(t, 2) for t, _ in nominal], "nominal": [round(v, 2) for _, v in nominal],
           "lo": [round(v, 2) for v in lo], "hi": [round(v, 2) for v in hi],
           "safe": safe.get("tank_level"), "horizon": horizon,
           "violation": worst.violation or "", "t_violation": worst.t_violation}
    if preds[0].trajectory2:   # second stage: clear-water tank level and dose
        for key, col in (("clear_level", 1), ("clear_ppm", 2)):
            series = [[row[col] for row in pr.trajectory2] for pr in preds]
            n = len(series[0])
            out[key] = {"nominal": [round(v, 2) for v in series[0]],
                        "lo": [round(min(x[i] for x in series), 2) for i in range(n)],
                        "hi": [round(max(x[i] for x in series), 2) for i in range(n)],
                        "safe": safe.get(key)}
    return out


# ---------------------------------------------------------------- clients


def source_key(client: str, group: str) -> str:
    """group='host' folds every TCP connection from one address into one source."""
    if group != "host" or client.count(":") < 1:
        return client
    return client.rsplit(":", 1)[0]


HOST_SQL = "(CASE WHEN client LIKE 'opcua:%' THEN 'opcua:' ELSE '' END) || " \
           "RTRIM(RTRIM(REPLACE(client, 'opcua:', ''), '0123456789'), ':')"


def clients(audit: Path, earliest, latest, group: str = "host") -> list[dict]:
    key = HOST_SQL if group == "host" else "client"
    with ro(audit) as db:
        if db is None:
            return []
        w, p = _range(earliest, latest)
        rows = db.execute(
            f"""SELECT {key} k, MIN(ts), MAX(ts), COUNT(*),
                       SUM(kind IN ('write','unknown')),
                       SUM(kind IN ('write','unknown') AND decision='blocked'),
                       SUM(rule_id IN ('DENY-DEFAULT','UNMAPPED-READ') OR kind='unknown'),
                       SUM(kind='approval'),
                       COUNT(DISTINCT tag), COUNT(DISTINCT client)
                FROM events WHERE {w} AND client != 'gate' GROUP BY k""", p).fetchall()
        alarm_rows = db.execute(f"SELECT reason FROM events WHERE {w} AND kind='alarm'", p).fetchall()
        checks = {}
        for c, chk, n in db.execute(f"SELECT {key} k, check_, COUNT(*) FROM events WHERE {w} "
                                    "AND decision='blocked' AND kind IN ('write','unknown') "
                                    "GROUP BY k, check_", p):
            checks.setdefault(c, {})[chk or "(none)"] = n
    alarms: dict[str, list[str]] = {}
    for (r,) in alarm_rows:
        s = alarm_subject(r)
        if s:
            alarms.setdefault(source_key(s, group), []).append(classify_alarm(r)["title"])
    out = []
    for c, first, last, events, writes, blocked, probes, approvals, tags, conns in rows:
        al = alarms.get(c, [])
        ratio = blocked / writes if writes else 0.0
        # A transparent triage score, not a verdict: what an analyst would look at first.
        score = min(100, round(40 * ratio + 6 * len(al) + min(probes, 40) * 0.75 + min(blocked, 20)))
        out.append({"client": c, "protocol": "opcua" if c.startswith("opcua:") else "modbus",
                    "first": first, "last": last, "events": events, "writes": writes, "blocked": blocked,
                    "block_ratio": round(100 * ratio, 1), "probes": probes, "approvals": approvals,
                    "distinct_tags": tags, "connections": conns, "alarms": al, "checks": checks.get(c, {}),
                    "risk": score, "level": "critical" if score >= 60 else "serious" if score >= 30
                    else "warning" if score >= 10 else "good"})
    out.sort(key=lambda r: (-r["risk"], -r["last"]))
    return out


# ---------------------------------------------------------------- rules


def rules_view(audit: Path, rules: dict, earliest, latest, buckets: int = 30) -> list[dict]:
    items = []
    for tag, r in (rules.get("tags") or {}).items():
        lim = []
        if "min" in r or "max" in r:
            lim.append(f"{r.get('min', '-inf')} to {r.get('max', 'inf')}")
        if r.get("max_rate_per_min"):
            lim.append(f"change at most {r['max_rate_per_min']}/min")
        items.append({"id": r.get("id", tag), "check": "rule", "kind": "limit", "target": tag,
                      "logic": "; ".join(lim), "operator": bool(r.get("operator")),
                      "source": r.get("source", "") + (" + tightened by an operator" if r.get("operator") else "")})
    for il in rules.get("interlocks") or []:
        items.append({"id": il["id"], "check": "rule", "kind": "interlock", "target": "",
                      "logic": f"deny when {il['deny']}", "reason": il.get("reason", ""),
                      "operator": bool(il.get("operator")),
                      "source": il.get("source", "") or ("added by an operator" if il.get("operator") else "")})
    sim = rules.get("simulation") or {}
    bands = "; ".join(f"{name} {r.get('min', '-')}-{r.get('max', '-')}"
                      for name, r in (sim.get("safe_range") or {}).items())
    items.append({"id": "SIM", "check": "model", "kind": "process model",
                  "target": ", ".join(rules.get("simulate_before_write") or []),
                  "logic": f"simulate {sim.get('horizon_s')} s ahead; must stay inside {bands}"
                           f" with rates +/-{int(100 * sim.get('param_uncertainty', 0))}%",
                  "source": "mini-HAZOP H01-H04, H21-H24"})
    items.append({"id": "DENY-DEFAULT", "check": "type", "kind": "allow-list",
                  "target": "anything not in tags.yaml", "logic": "writes to unknown addresses, nodes and "
                  "function codes are refused", "source": "build-plan check 3"})
    items.append({"id": "APPROVAL", "check": "approval", "kind": "human approval",
                  "target": ", ".join(rules.get("approval_required") or []),
                  "logic": "a person must approve; no answer in time means deny", "source": "mini-HAZOP H12"})
    with ro(audit) as db:
        w, p = _range(earliest, latest)
        hits, last, spark = {}, {}, {}
        if db is not None:
            for rid, n, ts in db.execute(f"SELECT rule_id, COUNT(*), MAX(ts) FROM events WHERE {w} "
                                         "AND decision='blocked' GROUP BY rule_id", p):
                hits[rid], last[rid] = n, ts
            t0, t1 = db.execute(f"SELECT MIN(ts), MAX(ts) FROM events WHERE {w}", p).fetchone()
            lo = earliest if earliest is not None else t0
            hi = latest if latest is not None else t1
            if lo is not None and hi is not None:
                span = max((hi - lo) / buckets, 1)
                for rid, b, n in db.execute(
                        f"SELECT rule_id, CAST((ts - ?) / ? AS INTEGER) b, COUNT(*) FROM events WHERE {w} "
                        "AND decision='blocked' GROUP BY rule_id, b", [lo, span] + p):
                    spark.setdefault(rid, [0] * (buckets + 1))[min(int(b), buckets)] += n
    for it in items:
        it["hits"] = hits.get(it["id"], 0)
        it["last_hit"] = last.get(it["id"])
        it["spark"] = spark.get(it["id"], [0] * (buckets + 1))
    return items


# ---------------------------------------------------------------- approvals


def _approval_rows(path: Path, sql: str, params=()) -> list[dict]:
    with ro(path) as db:
        if db is None:
            return []
        try:
            rows = db.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return []
    keys = ("id", "created", "expires", "client", "changes", "current", "prediction", "status",
            "decided_by", "decided_at", "note")
    out = []
    for r in rows:
        d = dict(zip(keys, r))
        d["changes"], d["current"] = json.loads(d["changes"]), json.loads(d["current"])
        out.append(d)
    return out


def approvals_pending(path: Path) -> list[dict]:
    rows = _approval_rows(path, "SELECT * FROM approvals WHERE status='pending' AND expires > ? ORDER BY id",
                          (time.time(),))
    for r in rows:
        r["seconds_left"] = max(0, round(r["expires"] - time.time()))
    return rows


def approvals_history(path: Path, limit: int = 100) -> list[dict]:
    rows = _approval_rows(path, "SELECT * FROM approvals ORDER BY id DESC LIMIT ?", (limit,))
    now = time.time()
    for r in rows:
        if r["status"] == "pending" and r["expires"] <= now:
            r["status"] = "expired"
    return rows


# ---------------------------------------------------------------- integrity


def verify_chain(audit: Path, checkpoints: Path | None) -> dict:
    """Recompute the whole hash chain read-only and compare against the checkpoint file."""
    t = time.time()
    res = {"ok": True, "events": 0, "first_bad": None, "message": "", "checkpoints": [],
           "head": None, "elapsed_ms": 0}
    with ro(audit) as db:
        if db is None:
            res.update(ok=False, message="audit log not found")
            return res
        prev, n, by_id = GENESIS, 0, {}
        cols = ",".join(FIELDS)
        for rid, *vals, prev_hash, h in db.execute(f"SELECT id, {cols}, prev_hash, hash FROM events ORDER BY id"):
            n += 1
            row = dict(zip(FIELDS, vals))
            if prev_hash != prev or _digest(prev, row) != h:
                res.update(ok=False, first_bad=rid,
                           message=f"hash chain broken at event id {rid} (a row was edited or deleted)")
                break
            prev = h
            by_id[rid] = h
        res["events"] = n
        res["head"] = {"id": max(by_id) if by_id else 0, "hash": prev}
    cps = []
    if checkpoints and Path(checkpoints).exists():
        for line in Path(checkpoints).read_text().splitlines():
            try:
                cp = json.loads(line)
            except ValueError:
                continue
            got = by_id.get(cp["id"]) if res["ok"] else None
            status = "match" if got == cp["hash"] else ("missing" if res["ok"] and cp["id"] not in by_id
                                                        else "mismatch" if res["ok"] else "unchecked")
            cps.append({**cp, "status": status})
        if res["ok"] and any(c["status"] == "missing" for c in cps):
            res.update(ok=False, message="a checkpoint names an event that is gone (newest rows were deleted)")
        elif res["ok"] and any(c["status"] == "mismatch" for c in cps):
            res.update(ok=False, message="a checkpoint hash does not match (the log was rewritten)")
    res["checkpoints"] = cps[-50:]
    res["checkpoint_count"] = len(cps)
    if res["ok"]:
        res["message"] = f"chain intact through event {res['head']['id']}; " \
                         f"{sum(c['status'] == 'match' for c in cps)} checkpoint(s) match"
    res["elapsed_ms"] = round(1000 * (time.time() - t), 1)
    res["verified_at"] = time.time()
    return res


def event_detail(audit: Path, eid: int) -> dict | None:
    with ro(audit) as db:
        if db is None:
            return None
        cols = ",".join(FIELDS)
        r = db.execute(f"SELECT id, {cols}, prev_hash, hash FROM events WHERE id=?", (eid,)).fetchone()
        from console.query import TAG_SQL
        tag_name = db.execute(f"SELECT {TAG_SQL} FROM events WHERE id=?", (eid,)).fetchone()
        if not r:
            return None
        rid, *vals, prev_hash, h = r
        row = dict(zip(FIELDS, vals))
        prev = db.execute("SELECT hash FROM events WHERE id < ? ORDER BY id DESC LIMIT 1", (eid,)).fetchone()
        link_ok = prev_hash == (prev[0] if prev else GENESIS) and _digest(prev_hash, row) == h
        ctx = db.execute(f"SELECT id, ts, kind, {TAG_SQL}, value, decision, rule_id FROM events WHERE client=? "
                         "AND id BETWEEN ? AND ? ORDER BY id", (row["client"], eid - 50, eid + 50)).fetchall()
    out = {"id": rid, **{("check" if k == "check_" else "rule" if k == "rule_id" else k): v for k, v in row.items()},
           "tag_name": tag_name[0] if tag_name else None, "prev_hash": prev_hash, "hash": h, "link_ok": link_ok,
           "context": [dict(zip(("id", "ts", "kind", "tag", "value", "decision", "rule"), c)) for c in ctx]}
    if row["kind"] == "alarm":
        out["alarm"] = classify_alarm(row["reason"])
    return out


def tail(audit: Path, after_id: int, limit: int = 200) -> list[dict]:
    with ro(audit) as db:
        if db is None:
            return []
        keys = ("id", "time", "client", "kind", "function", "tag", "value", "decision", "check", "rule", "reason")
        from console.query import TAG_SQL
        rows = db.execute(f"SELECT id, ts, client, kind, function, {TAG_SQL}, value, decision, check_, rule_id, "
                          "reason FROM events WHERE id > ? ORDER BY id LIMIT ?", (after_id, limit)).fetchall()
    out = []
    for r in rows:
        d = dict(zip(keys, r))
        d["protocol"] = "opcua" if d["client"].startswith("opcua:") else "gate" if d["client"] == "gate" else "modbus"
        out.append(d)
    return out


def max_id(audit: Path) -> int:
    with ro(audit) as db:
        if db is None:
            return 0
        return db.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
