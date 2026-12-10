# Interfaces for the dashboard (T3.1) and the approval bot (T3.2)

Both read and write SQLite files in `data/`. Neither needs to import the Gate or talk to it
over the network. Open the audit log **read-only**, and write only to the approvals table.

## 1. Audit log: `data/audit.sqlite` (read-only for everyone except the Gate)

Open it read-only so the hash chain can never be touched by mistake:

```python
import sqlite3
db = sqlite3.connect("file:data/audit.sqlite?mode=ro", uri=True, timeout=5)
```

The Gate uses WAL mode, so reading while it writes is safe.

### Table `events`: one row per decision, approval or alarm

| Column | Type | Meaning |
|---|---|---|
| `id` | int | Increasing event number |
| `ts` | real | Unix time |
| `client` | text | Who sent it: `ip:port` (Modbus), `opcua:ip:port`, or `gate` for the Gate's own alarms |
| `kind` | text | `write`, `unknown` (bad request), `approval`, `alarm` |
| `function` | int/text | Modbus function code (5, 6, 15, 16, 23) or `opcua` |
| `tag` | text | Tag name(s), comma-separated; for unmapped writes `table:address` |
| `value` | text | Value(s) written, as text/JSON |
| `decision` | text | `allowed`, `blocked`, `plc_error`, `info` (alarms) |
| `check_` | text | Which check blocked it: `type`, `rule`, `model`, `approval`, `plc` |
| `rule_id` | text | `R1`, `R2`, `IL1`, `SIM`, `DENY-DEFAULT`, `READ-ONLY`, `APPROVAL`, ... |
| `reason` | text | Human-readable explanation, e.g. `level_setpoint=120 above max 90` or `predicted tank_level falls to 2.1% in 31 s (safe 5-95%)` |
| `prev_hash`, `hash` | text | Hash chain. Do not display; `python -m gate.main --verify-audit` checks it |

Alarm rows (`kind='alarm'`) have the message in `reason`. Messages start with:
- `ATTACK ALARM` (too many blocked writes or a write burst from one client);
- `PLANT TRENDING UNSAFE` (the model predicts the safe range will be left with no new command);
- `PLANT STATE STALE` (no fresh PLC data; all writes are failing closed).

### Table `tag_state`: latest plant values (updated every second)

| Column | Meaning |
|---|---|
| `tag` | Tag name from `config/tags.yaml` |
| `value` | Latest value the Gate read from the PLC |
| `ts` | Unix time of that read |

If the newest `ts` is more than a few seconds old, show the values as stale.

### Useful queries

```sql
-- latest 50 commands with their result
SELECT ts, client, tag, value, decision, check_, rule_id, reason
FROM events WHERE kind IN ('write','unknown','approval') ORDER BY id DESC LIMIT 50;

-- counters for the last hour
SELECT decision, COUNT(*) FROM events
WHERE kind='write' AND ts > strftime('%s','now') - 3600 GROUP BY decision;

-- active alarms (last 10 minutes)
SELECT ts, client, reason FROM events WHERE kind='alarm' AND ts > strftime('%s','now') - 600;
```

The level chart needs history, which `tag_state` does not keep: sample `tag_state` every
2 s in the dashboard process and keep the last 10 minutes in memory.

## 2. Approvals: `data/approvals.sqlite`

Start the Gate with `--approver queue` (or `gate.approver: queue` in the config). When a
command needs a human (today: stopping the PLC), the Gate adds a row and waits up to
`approval_timeout_s` (60 s). No answer means **deny**.

Use the helper class instead of raw SQL:

```python
from gate.approval.queue import ApprovalQueue
q = ApprovalQueue("data/approvals.sqlite")

for a in q.pending():          # unanswered, not expired
    a.id, a.client, a.changes, a.current, a.prediction, a.expires
    # changes:    {"plc_run": 0}            what the command wants
    # current:    {"plc_run": 1, ...}       plant state when asked
    # prediction: "tank_level stays 49-50% over the next 60 s (ends near 50%)"

q.decide(a.id, approve=True, by="telegram:123456789")   # False if expired or already answered
```

Columns: `id, created, expires, client, changes (JSON), current (JSON), prediction, status
(pending | approved | denied | expired), decided_by, decided_at, note`.

Rules for any approval front-end:
- **Only allow-listed people may answer.** The Telegram bot must check the sender's user id
  against a list in its config, and ignore everyone else.
- Put who answered in `by` (e.g. `telegram:<user id>`).
- Show the prediction and the time left. Never approve automatically.
- A late answer is refused by `decide()`; tell the person it expired.
- After an approval the Gate checks the rules and the model again on fresh plant data, so
  an approved command can still be blocked (`approved, but no longer safe: ...` in the audit log).

A terminal version exists for testing: `python -m gate.approval.cli watch`.
