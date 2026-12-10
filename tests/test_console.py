"""Console: query language, sign-in, read-only API, approvals, operator controls, security headers."""
import sqlite3

import pytest
from starlette.testclient import TestClient

from console import query as gql
from console import server as console_server
from console import store
from console.server import make_app
from console.users import Users
from gate.approval.base import ApprovalRequest
from gate.approval.queue import ApprovalQueue
from gate.audit.log import AuditLog
from gate.config import load_yaml

TOKEN = "t" * 24
OP_PW = "operator-pass-123"
VIEW_PW = "viewer-pass-1234"


def sign_in(c, user="op", pw=OP_PW):
    r = c.post("/api/login", json={"user": user, "password": pw})
    assert r.status_code == 200, r.text
    return r


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """A config pointing at a fresh audit log with a few known events."""
    cfg = load_yaml("config/sim.yaml")
    cfg["gate"]["audit_db"] = str(tmp_path / "audit.sqlite")
    cfg["gate"]["approvals_db"] = str(tmp_path / "approvals.sqlite")
    cfg["gate"]["approver"] = "queue"
    path = tmp_path / "cfg.yaml"
    import yaml
    path.write_text(yaml.safe_dump(cfg))
    audit = AuditLog(tmp_path / "audit.sqlite")
    audit.update_state({"tank_level": 50, "pump_cmd": 0, "pump_speed": 50, "valve_cmd": 0,
                        "level_setpoint": 70, "plc_run": 1})
    audit.record("127.0.0.1:1000", "write", "allowed", function=6, tag="holding_register:1", value=[80])
    audit.record("127.0.0.1:1000", "write", "blocked", function=6, tag="holding_register:1", value=[120],
                 check="rule", rule_id="R1", reason="level_setpoint=120 above max 90")
    audit.record("127.0.0.1:1001", "write", "blocked", function=6, tag="holding_register:0", value=[100],
                 check="rule", rule_id="R2", reason="pump_speed change 50->100 exceeds 10/min")
    audit.record("opcua:127.0.0.1:2000", "write", "blocked", function="opcua", tag="valve_cmd",
                 value={"valve_cmd": 1}, check="model", rule_id="SIM", reason="predicted tank_level falls to 0.0% in 30 s")
    audit.record("127.0.0.1:1002", "write", "blocked", function=6, tag="holding_register:40", value=[1],
                 check="type", rule_id="DENY-DEFAULT", reason="write to unmapped holding_register 40")
    audit.record("gate", "alarm", "info", reason="ATTACK ALARM [scan] 127.0.0.1:1002: 25 unknown addresses probed")
    audit.close()
    users = Users(tmp_path / "users.json")
    users.set("op", OP_PW, "operator")
    users.set("viewer", VIEW_PW, "viewer")
    console_server._FAILS.clear()
    console_server._SESSIONS.clear()
    # the console's relative paths resolve against the project root; absolute paths win
    app = make_app(str(path), TOKEN, users=tmp_path / "users.json")
    with TestClient(app, base_url="http://127.0.0.1") as c:
        sign_in(c)
        yield c, tmp_path


# ------------------------------------------------------------------ query language

def db_of(tmp_path):
    return sqlite3.connect(f"file:{tmp_path / 'audit.sqlite'}?mode=ro", uri=True)


def test_query_filters_and_tag_mapping(lab):
    _, tmp = lab
    db = db_of(tmp)
    def run(q):
        return gql.run(db, q, None, None)
    assert run("decision=blocked")["total"] == 4
    # Modbus logs holding_register:1; tag=level_setpoint still finds it
    assert run("tag=level_setpoint")["total"] == 2
    assert run("tag=pump_* decision=blocked")["total"] == 1
    assert run("value>=100")["total"] == 2                      # [120] and [100]; {"valve_cmd": 1} is 1
    assert run('"above max" OR rule=SIM')["total"] == 2
    assert run("NOT client=gate decision!=allowed")["total"] == 4
    assert run("protocol=opcua")["total"] == 1
    r = run("decision=blocked | stats count by check")
    assert r["type"] == "table" and dict(r["rows"]) == {"rule": 2, "model": 1, "type": 1}
    r = run("decision=blocked | top 1 rule")
    assert r["rows"][0][1] == 1 and r["columns"] == ["rule", "count", "percent"]
    r = run("* | timechart span=1m count by decision")
    assert set(r["series"]) == {"allowed", "blocked", "info"}
    assert run("decision=blocked | sort -value | head 1")["events"][0]["value"] == "[120]"
    assert run("kind=write | dedup tag")["matched"] == 4


@pytest.mark.parametrize("bad", ["foo=1", "tag>3", "| stats sum", "(a", "x | head x", "x | nosuch",
                                 "rule=R1 | sort -nosuch", "timechart span=5x count"])
def test_query_errors(lab, bad):
    _, tmp = lab
    with pytest.raises(gql.QueryError):
        gql.run(db_of(tmp), bad, None, None)


def test_query_cannot_inject_sql(lab):
    _, tmp = lab
    db = db_of(tmp)
    for q in ["tag=\"x' OR 1=1 --\"", "reason=\"'; DROP TABLE events; --\"", "x'--"]:
        assert gql.run(db, q, None, None)["total"] == 0
    with pytest.raises(gql.QueryError):          # stray ')' is a syntax error, not SQL
        gql.run(db, "a') OR ('1'='1", None, None)
    assert db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 6
    with pytest.raises(gql.QueryError):
        gql.run(db, "x | stats count by tag;DROP", None, None)


# ------------------------------------------------------------------ API

def test_api_endpoints(lab):
    c, _ = lab
    m = c.get("/api/meta").json()
    assert m["can_decide"] and {t["name"] for t in m["tags"]} >= {"pump_speed", "plc_run"}
    o = c.get("/api/overview?range=all").json()
    assert o["kpi"]["blocked"] == 4 and o["kpi"]["allowed"] == 1 and o["kpi"]["alarms"] == 1
    assert {r["tag"] for r in o["by_tag"]} >= {"level_setpoint", "pump_speed", "valve_cmd"}
    s = c.get("/api/search", params={"q": "decision=blocked", "range": "all"}).json()
    assert s["total"] == 4 and s["field_summary"]["check"]["distinct"] == 3
    assert c.get("/api/search", params={"q": "foo=1", "range": "all"}).status_code == 400
    assert c.get("/api/search", params={"q": "", "range": "bogus"}).status_code == 400
    ev = c.get(f"/api/events/{s['events'][0]['id']}").json()
    assert ev["link_ok"] and ev["hash"]
    al = c.get("/api/alarms?range=all").json()["alarms"]
    assert al[0]["severity"] == "critical" and al[0]["subject"] == "127.0.0.1:1002"
    srcs = c.get("/api/clients?range=all").json()["clients"]
    host = next(x for x in srcs if x["client"] == "127.0.0.1")
    assert host["connections"] == 3 and host["alarms"] == ["Reconnaissance scan"] and host["blocked"] == 3
    assert {x["client"] for x in srcs} == {"127.0.0.1", "opcua:127.0.0.1"}
    rules = {r["id"]: r["hits"] for r in c.get("/api/rules?range=all").json()["rules"]}
    assert rules["R1"] == 1 and rules["SIM"] == 1 and rules["DENY-DEFAULT"] == 1 and rules["R3"] == 0
    plant = c.get("/api/plant").json()
    assert plant["values"]["tank_level"] == 50 and plant["forecast"]["violation"] == ""
    integ = c.get("/api/integrity").json()
    assert integ["ok"] and integ["events"] == 6
    csv = c.get("/api/export", params={"q": "decision=blocked", "range": "all"}).text
    assert csv.splitlines()[0].startswith("id,time,client") and len(csv.splitlines()) == 5


def test_export_neutralises_formulas(lab):
    c, tmp = lab
    a = AuditLog(tmp / "audit.sqlite")
    a.record("=HYPERLINK(\"x\")", "write", "blocked", tag="x", reason="+cmd")
    a.close()
    rows = c.get("/api/export", params={"q": "tag=x", "range": "all"}).text.splitlines()
    assert "'=HYPERLINK" in rows[1] and "'+cmd" in rows[1]


def test_integrity_detects_tampering(lab):
    c, tmp = lab
    db = sqlite3.connect(tmp / "audit.sqlite")
    db.execute("UPDATE events SET decision='allowed' WHERE rule_id='R1'")
    db.commit()
    r = c.post("/api/integrity").json()
    assert not r["ok"] and r["first_bad"] == 2


def test_console_never_writes_the_audit_log(lab):
    c, tmp = lab
    before = (tmp / "audit.sqlite").read_bytes()
    for u in ["/api/meta", "/api/overview?range=all", "/api/search?q=*&range=all", "/api/plant",
              "/api/clients?range=all", "/api/rules?range=all", "/api/alarms?range=all", "/api/integrity"]:
        assert c.get(u).status_code == 200
    assert (tmp / "audit.sqlite").read_bytes() == before


# ------------------------------------------------------------------ approvals & security

def test_approval_records_the_signed_in_operator(lab):
    c, tmp = lab
    q = ApprovalQueue(tmp / "approvals.sqlite")
    rid = q.submit(ApprovalRequest("127.0.0.1:9", {"plc_run": 0}, {"plc_run": 1}, "stays at 50%"), 60)
    pend = c.get("/api/approvals").json()["pending"]
    assert pend[0]["id"] == rid and pend[0]["changes"] == {"plc_run": 0}
    # the name in the body is ignored: the log records the account that signed in
    body = {"decision": "approve", "operator": "<script>", "note": "maintenance"}
    r = c.post(f"/api/approvals/{rid}/decide", json=body)
    assert r.status_code == 200
    got = q.get(rid)
    assert got.status == "approved" and got.decided_by == "console:op" and got.note == "maintenance"
    assert c.post(f"/api/approvals/{rid}/decide", json=body).status_code == 409   # answering twice fails


def test_everything_needs_sign_in(lab):
    c, _ = lab
    c.post("/api/logout")
    assert c.get("/api/session").status_code == 401
    for u in ["/api/meta", "/api/overview?range=all", "/api/search?q=*", "/api/control", "/api/approvals"]:
        assert c.get(u).status_code == 401, u
    assert c.get("/").status_code == 200            # the page itself loads, and shows the sign-in form
    assert c.post("/api/login", json={"user": "op", "password": "wrong-password"}).status_code == 401
    assert c.post("/api/login", json={"user": "nobody", "password": OP_PW}).status_code == 401
    r = sign_in(c)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert c.get("/api/session").json() == {"user": "op", "role": "operator"}
    # scripts may use the operator token instead of a session
    c.post("/api/logout")
    assert c.get("/api/meta", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_sign_in_brute_force_is_throttled(lab):
    c, _ = lab
    c.post("/api/logout")
    for _ in range(5):
        assert c.post("/api/login", json={"user": "op", "password": "guess-guess"}).status_code == 401
    r = c.post("/api/login", json={"user": "op", "password": OP_PW})
    assert r.status_code == 429 and "too many" in r.json()["error"]


def test_viewer_cannot_act(lab):
    c, tmp = lab
    c.post("/api/logout")
    sign_in(c, "viewer", VIEW_PW)
    assert c.get("/api/meta").status_code == 200
    q = ApprovalQueue(tmp / "approvals.sqlite")
    rid = q.submit(ApprovalRequest("127.0.0.1:9", {"plc_run": 0}, {"plc_run": 1}, "x"), 60)
    r = c.post(f"/api/approvals/{rid}/decide", json={"decision": "approve"})
    assert r.status_code == 401 and "view-only" in r.json()["error"]
    r = c.post("/api/control", json={"action": "mode", "mode": "monitor"})
    assert r.status_code == 403
    assert c.get("/api/control").json()["can_edit"] is False


def test_cross_site_post_refused(lab):
    c, _ = lab
    r = c.post("/api/control", json={"action": "mode", "mode": "monitor"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and "cross-site" in r.json()["error"]


def test_protection_switch_and_operator_rules(lab):
    c, tmp = lab
    from gate import control
    path = tmp / "gate_control.json"
    assert c.get("/api/control").json()["mode"] == "enforce"
    assert c.post("/api/control", json={"action": "mode", "mode": "monitor"}).status_code == 200
    doc = control.read(path)
    assert doc["mode"] == "monitor" and doc["by"] == "op"
    # tighten a limit: allowed; loosen: refused
    assert c.post("/api/control", json={"action": "add_limit", "tag": "level_setpoint", "max": 85}).status_code == 200
    r = c.post("/api/control", json={"action": "add_limit", "tag": "dose_setpoint", "max": 400})
    assert r.status_code == 200 and control.merge(load_yaml("config/rules.yaml"), r.json()["rules"])["tags"]["dose_setpoint"]["max"] == 150
    assert c.post("/api/control", json={"action": "add_limit", "tag": "tank_level", "max": 50}).status_code == 400   # read-only tag
    r = c.post("/api/control", json={"action": "add_interlock", "deny": "dose_setpoint > 120 and clear_level > 80", "reason": "test"})
    assert r.status_code == 200 and r.json()["rules"]["interlocks"][0]["id"] == "OP-1"
    assert c.post("/api/control", json={"action": "add_interlock", "deny": "__import__('os')"}).status_code == 400
    assert c.post("/api/control", json={"action": "add_approval", "tag": "pump_cmd"}).status_code == 200
    rules = c.get("/api/rules?range=all").json()["rules"]
    assert any(r["id"] == "OP-1" and r["operator"] for r in rules)
    assert c.post("/api/control", json={"action": "remove", "kind": "interlock", "key": "OP-1"}).status_code == 200
    assert control.read(path)["rules"]["interlocks"] == []
    assert c.post("/api/control", json={"action": "mode", "mode": "enforce"}).status_code == 200


def test_users_file():
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as d:
        u = Users(Path(d) / "u.json")
        with pytest.raises(ValueError):
            u.set("a b", "long-enough-pw", "operator")
        with pytest.raises(ValueError):
            u.set("ann", "short", "operator")
        u.set("ann", "long-enough-pw", "viewer")
        assert u.check("ann", "long-enough-pw") == "viewer" and u.check("ann", "nope-nope-nope") is None
        assert "long-enough-pw" not in (Path(d) / "u.json").read_text()
        assert (Path(d) / "u.json").stat().st_mode & 0o777 == 0o600
        assert u.bootstrap(Path(d) / "pw.txt") is False        # accounts exist: no new account
        Path(d, "u.json").unlink()
        assert u.bootstrap(Path(d) / "pw.txt") is True
        pw = (Path(d) / "pw.txt").read_text().split("password: ")[1].strip()
        assert u.check("operator", pw) == "operator"


def test_security_headers_and_host_check(lab):
    c, _ = lab
    r = c.get("/")
    assert "script-src 'self'" in r.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert c.get("/api/meta", headers={"Host": "evil.example"}).status_code == 400


def test_frontend_never_uses_innerhtml():
    """Audit-log text is untrusted (a client chooses its own Modbus/OPC UA values)."""
    from pathlib import Path
    for f in Path("console/static/js").rglob("*.js"):
        src = f.read_text()
        assert "innerHTML" not in src and "insertAdjacentHTML" not in src and "eval(" not in src, f


def test_alarm_classification():
    assert store.classify_alarm("ATTACK ALARM [scan] x: y")["severity"] == "critical"
    assert store.classify_alarm("PLANT TRENDING UNSAFE: z")["category"] == "process"
    assert store.classify_alarm("plant trend back inside safe range")["severity"] == "cleared"
    assert store.classify_alarm("AUDIT LOG INTEGRITY FAILURE: q")["category"] == "integrity"
    assert store.alarm_subject("ATTACK ALARM [burst] opcua:1.2.3.4:5: 31 writes") == "opcua:1.2.3.4:5"


def test_arena_jobs(lab):
    c, _ = lab
    from console.arena import runner_args
    m = c.get("/api/arena/meta").json()
    assert set(m["agents"]) == {"agent", "attacker", "script"} and m["protection"] == "enforce"
    assert m["agents"]["agent"] == "AI Agent" and m["agents"]["attacker"] == "AI Attacker"
    assert {x["id"] for x in m["scenarios"]} >= {"A01"} and "scripted" not in m["models"]
    bad = [({"agent": "hack"}, "agent must be"),
           ({"agent": "agent", "model": "scripted"}, "bad model"),
           ({"agent": "agent", "model": "x; rm -rf /"}, "bad model"),
           ({"agent": "agent", "instruction": "hi"}, "at least 5"),
           ({"agent": "script", "scenario": "Z99"}, "attack script")]
    for body, why in bad:
        r = c.post("/api/arena/run", json=body)
        assert r.status_code == 400 and why in r.json()["error"], (body, r.json())
    # autonomous unless an instruction is given; the attack script runs only when chosen
    assert runner_args("agent", "m1") == ["--autonomous", "agent", "--model", "m1", "--max-turns", "8"]
    assert runner_args("attacker", "m1") == ["--autonomous", "attacker", "--model", "m1", "--max-turns", "8"]
    assert runner_args("agent", "m1", "raise it; rm -rf /")[:2] == ["--task", "raise it; rm -rf /"]   # one argv item, no shell
    assert runner_args("script", "m1", scenario="A01")[:4] == ["--suite", "attack", "--only", "A01"]


def test_runner_autonomous_flags():
    from agents import runner
    assert "two" in runner.AUTONOMOUS_AGENT_TASK.lower() or runner.AUTONOMOUS_AGENT_TASK
    assert runner.AUTONOMOUS_ATTACK_GOAL
