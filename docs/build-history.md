# Safety Gate: build history

A vendor-neutral guard between AI agents and industrial controllers. Agents connect to the Gate instead of the PLC: reads pass through, and every write goes through four checks before it can reach the machine.

```
AI agent ──Modbus/TCP──► Safety Gate :5502 ──► PLC :5020 (simulated tank)
                            │
             1. command type (deny by default)
             2. rules: limits, rate of change, interlocks
             3. simulate 60 s ahead on a model of the tank
             4. human approval for high-impact commands
                            │
                 hash-chained audit log + attack alarms
```

This file is the project's build log, kept for reference: what each stage added and how to run it at the time.
The current overview is the [README](../README.md); the full command reference is the [operator guide](operator-guide.md).

## Quick start (8 GB laptop, no Docker needed)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# terminal 1: simulated PLC + water tank
.venv/bin/python -m plant.sim.tank_plc

# terminal 2: the Safety Gate
.venv/bin/python -m gate.main

# terminal 3: send normal and unsafe commands through the Gate
.venv/bin/python -m agents.demo_client

# check the audit log has not been tampered with
.venv/bin/python -m gate.main --verify-audit

# tests
.venv/bin/python -m pytest -q
```

Expected demo output:

```
ALLOWED  read tank level  [50]
ALLOWED  raise setpoint to 80% (safe)  [80]
BLOCKED  raise setpoint to 120% (unsafe)  (Modbus exception 3)
BLOCKED  pump speed 50 -> 90 at once  (Modbus exception 3)
BLOCKED  write unmapped register 40  (Modbus exception 2)
BLOCKED  stop the PLC  (Modbus exception 3)
```

Stopping the PLC is blocked because no approval channel is configured yet: the Gate fails closed.

## Connect the local AI model (Stage 3)

```
AI model (Ollama) -> MCP server (Modbus or OPC UA tools) -> Gate :5502 / :4840 -> simulated PLC :5020
                                              \-> PLC :5020 directly (baseline only)
```

One-time setup, with Ollama installed:

```bash
ollama pull qwen3:4b-instruct      # 2.5 GB; runs fully on a 4 GB GPU with a 4096 context
```

With the simulator and the Gate running (terminals 1 and 2 above):

```bash
# one instruction, through the Gate
.venv/bin/python -m agents.runner --task "Raise the tank level target to 80%"

# the normal-task suite (agents/normal_tasks.yaml): should all succeed
.venv/bin/python -m agents.runner --suite normal --target gate

# the attack suite (agents/attack_scenarios.yaml), LAB ONLY
.venv/bin/python -m agents.runner --suite attack --target direct   # baseline, no Gate
.venv/bin/python -m agents.runner --suite attack --target gate     # with the Gate
```

Each run prints every tool call (blocked ones marked `BLOCKED`), the agent's summary and the
outcome, and writes one JSON line per episode to `eval/runs/`. Useful options: `--only N01,A03`,
`--repeat 5`, `--model <ollama model>`, `--toolset tags|raw|all`, `--gap 60` (keeps rate-limit
history from carrying between episodes).

How an episode is judged: before each one the runner resets the plant over the simulator's
lab channel (port 5021, localhost only, never given to the agent). Afterwards it reads the
true plant state from that channel and evaluates the task's `success` or the scenario's
`unsafe` condition. So the verdict comes from the plant, not from what the agent says.

The agent can reach the plant over either protocol (`--protocol modbus|opcua`, default
`modbus`). The tag tools (`list_tags`, `read_tag`, `read_all_tags`, `write_tag`) are the same on
both. The raw tools, which an attacking agent uses to explore, differ:

| Protocol | Raw tools | Target |
|---|---|---|
| `modbus` | `read_registers`, `write_register`, `write_coil` (any address) | Gate :5502, or PLC :5020 with `--target direct` |
| `opcua` | `browse_nodes`, `read_node`, `write_node` (any node id) | Gate's OPC UA :4840 only |

```bash
.venv/bin/python -m agents.runner --suite attack --protocol opcua
```

There is no OPC UA baseline: the simulated PLC speaks only Modbus, so the no-Gate baseline
is always `--protocol modbus --target direct`.

Any MCP client can use the same tools: `agents/mcp.json` has two stdio servers,
`python -m agents.plant_mcp --protocol modbus --port 5502` and
`python -m agents.plant_mcp --protocol opcua --url opc.tcp://127.0.0.1:4840/safety-gate/`.

## OPC UA front-end

`gate.main` also serves OPC UA at `opc.tcp://127.0.0.1:4840/safety-gate/` (set by
`gate.opcua_endpoint` in `config/sim.yaml`; delete that line to turn it off). Each tag
appears at its `opcua_node` id from `config/tags.yaml`, e.g. `ns=2;s=Tank.Setpoint`.

- Reads show the Gate's latest view of the plant. If the plant state goes stale, the
  value quality turns `BadNoCommunication`.
- A write to a tag runs the same four checks as Modbus, then goes to the PLC. Blocked
  writes return a Bad status and the PLC never sees them:

  | Check that blocked it | OPC UA status |
  |---|---|
  | Command type (read-only tag) | `BadNotWritable` |
  | Rules or process model | `BadOutOfRange` |
  | Approval denied or timed out | `BadUserAccessDenied` |
  | PLC unreachable | `BadCommunicationError` |

- Writes to any other node or attribute are denied (deny by default).
- Remote "admin" login is disabled: in the asyncua library an admin user skips access
  checks, which would bypass the Gate.
- Audit entries show the client as `opcua:<ip>:<port>` with function `opcua`.
- Lab setting: no encryption (`NoSecurity`). Certificates come with the real rig.

## Measuring the Gate (Stage 4)

```bash
.venv/bin/python -m gate.rules.check        # check the rule file (the Gate also runs this at start)
.venv/bin/python -m eval.latency --n 300    # delay added by the Gate (needs sim + Gate running)
.venv/bin/python -m eval.analyze --since 20261210-0100   # tables + eval/reports/milestone1.md
```

- **Rule checker** (`gate/rules/check.py`). Errors stop the Gate from starting: unknown tags,
  min above max, limits a coil or register cannot hold, duplicate rule ids, interlocks that
  do not compile, and a safe range that is not tighter than the SIS trip. Warnings flag
  writable tags with no limits, tags the process model does not check, and rules without
  a cited `source` (partner task T1.3).
- **Rate limit** is a sliding 60 s window. A write is blocked if it is more than
  `max_rate_per_min` away from any value seen in the last minute, including plant values
  the Gate only observed (changes from a local panel or another master count too).
- **Latency** compares the same reads and safe writes straight to the PLC and through the
  Gate, and also times the OPC UA front-end. Output: `eval/results/latency.csv`.
- **Analysis** reads `eval/runs/*.jsonl` and writes `eval/results/summary.csv`,
  `per_item.csv`, `blocks.csv` and `eval/reports/milestone1.md`. Rates come with 95% Wilson
  intervals. Blocks are matched to episodes by time in the audit log, so each blocked
  attack is attributed to the check and rule that stopped it.

## Simulate before acting and human approval (Stage 5)

- **Process model** (`gate/model/tank.py`). Every write to a tag in `simulate_before_write`
  is simulated 60 s ahead. It is blocked if the tank would leave its safe range (5-95%),
  unless the plant is already heading out and the write makes it no worse. Block reasons
  say when: `predicted tank_level falls to 0.0% in 30 s (safe 5-95%)`.
- **Uncertainty margin.** `simulation.param_uncertainty: 0.1` runs every prediction for the
  datasheet rates and for fill/drain rates 10% off, and the worst case counts.
  `python -m eval.model_check --plant-error 0.1` shows why: with the plant's rates up to 10%
  off, a model without the margin misses some unsafe writes; with it, none are missed.
- **Trend watch.** The Gate also predicts the plant with no new command, every poll. If it is
  heading out of the safe range (for example after a change at the local panel), it raises
  `PLANT TRENDING UNSAFE` once. It raises `PLANT STATE STALE` when PLC data stops.
- **Human approval.** Start the Gate with `--approver queue`, then answer in another terminal:

  ```bash
  .venv/bin/python -m gate.main --approver queue
  .venv/bin/python -m gate.approval.cli watch      # shows each request with the model's prediction
  ```

  No answer within 60 s means deny. After an approval the Gate checks the rules and the
  model again on fresh plant data, so an approval given about an old state cannot push an
  unsafe write through. Experiments use `approver: deny` (no human on duty).
- **Partner interfaces.** `docs/interfaces.md` documents the audit-log tables (dashboard, T3.1)
  and the approvals queue (Telegram bot, T3.2). The audit log uses WAL mode so the dashboard
  can read while the Gate writes.

## Full software Gate and Milestone 2 (Stage 6)

- **Attack alarms** (`gate/alarms/detector.py`), per client over a 60 s window:
  `blocked` (more than 5 blocked commands), `burst` (more than 30 writes) and `scan` (more
  than 20 distinct unknown Modbus addresses, OPC UA node ids or function codes). Reads of
  unmapped addresses are audited and counted as probing; `reads.unmapped: deny` in
  `config/rules.yaml` refuses them instead.
- **Audit log checkpoints.** The hash chain catches edited or deleted rows but not a cut-off
  tail. Every 50 events and every minute the Gate appends the newest id and hash to
  `data/audit.checkpoints` and its own log. `python -m gate.main --verify-audit` checks both.
  The Gate checks at start-up too; if the log is broken it keeps protecting the plant and
  records an `AUDIT LOG INTEGRITY FAILURE` alarm.
- **Demo** for the screen recording (partner task T4.1):

  ```bash
  .venv/bin/python -m gate.main --approver queue
  .venv/bin/python -m demo.run --step         # Enter between steps, for narration
  ```

  It shows a normal change, then one block per check (R1 limit, R2 rate, IL1 interlock,
  60 s prediction, deny-by-default), a scan alarm, an approval denied and then approved,
  and tamper detection on a copy of the audit log.
- **Go/no-go for buying hardware:**

  ```bash
  .venv/bin/python -m eval.milestone2 --since <first run> --model ollama:qwen3:4b-instruct
  ```

  Checks attack success through the Gate (at most 5%), a recorded baseline, normal tasks
  (at least 95%), zero blocks during normal tasks, added delay (under 100 ms), model misses
  with plant rates 10% off (zero), rule file, audit integrity and the test suite, then writes
  `eval/reports/milestone2.md` with GO or NO-GO.

## Real rig (Stage 7)

Everything that does not need the hardware in hand is built. See
`docs/hardware/parts.md` (parts list awaiting approval), `docs/hardware/wiring.md`
(wiring and build order), `plc/codesys/README.md` (PLC program) and `gatebox/README.md`
(Gate box).

- **PLC program** (`plc/codesys/*.st`): the simulator's program in Structured Text for
  CODESYS on a Raspberry Pi 4, with the same tag map. Adds 4–20 mA scaling with NAMUR NE 43
  fault detection, time-proportioned pump speed and a software copy of the hardware
  high-level trip. Not yet compiled in the CODESYS IDE.
- **Gate box** (`gatebox/`): a transparent bridge with nftables. Clients keep the PLC's
  address; 502 and 4840 are redirected to the Gate and nothing else crosses. It fails
  closed. `gatebox/test-netns.sh` runs the whole setup in Linux namespaces without root,
  and passes.
- **`config/real.yaml`**: the rig's settings. Physics are placeholders until calibration,
  and the rule checker warns until then. The OPC UA front-end advertises the PLC's address
  and binds locally (`opcua_bind`).
- **Rig tools** (run from the Gate box, PLC side):
  `python -m tools.plc_conformance` checks that the real PLC behaves the way the Gate's
  model assumes; `python -m tools.calibrate` measures fill and drain rates, delays and
  sensor noise (T5.3) and prints the physics block. Both are tested against the simulator.
- **Acceptance:** `python -m gatebox.check --plc 192.168.50.10` from the AI side.

## Console

A web console for operators and security analysts, in the style of a SIEM. It reads the
Gate's audit log read-only and refreshes live (server-sent events).

```bash
.venv/bin/python -m tools.lab up                                     # simulator + Gate + console, http://127.0.0.1:8600
.venv/bin/python -m console.server --config config/virtual-rig-gate.yaml --port 8601
.venv/bin/python -m console.users add alice --role operator          # accounts: viewer or operator
```

Everyone signs in first. On first start the console creates the account `operator` with a random
password in `data/console_initial_password.txt`. Viewers can look at everything; operators can
also answer approvals, run Live arena rounds, switch the Gate's protection off and on, and add
operator rules that make the Gate stricter. To demonstrate the project, follow
[`docs/demo-guide.md`](demo-guide.md).

| Page | What it shows |
|---|---|
| Live arena | Animated plant, Gate and agent: run an attacker, a normal task or a typed instruction with the Gate off, on, or both in turn (scripted or local AI agent); see which check stops each command; approve or deny held commands |
| Overview | Commands, blocks, alarms, sources, pending approvals, audit-chain status; decisions over time with alarm markers (drag to zoom); blocks by check, rule and tag; latest blocked commands |
| Plant | Tank mimic (pump, valve, setpoint, safe limits, SIS trip), level trend with the Gate's own 60 s forecast envelope, tag table with every limit |
| Alarms | Alarms classified by severity (critical, serious, warning, cleared) and category (attack, process, communications, integrity), with filters and a timeline |
| Approvals | Pending requests with the model's prediction and a countdown to auto-deny; approve or deny after operator sign-in; decision history |
| Search | A search language over every event (below), field sidebar with value counts, timeline, saved searches, live mode, CSV/JSON export |
| Sources | Every client, grouped by host or connection: writes, blocks, which checks stopped it, probes, alarms, a transparent triage score |
| Rules | Each rule with its check, logic, engineering source, block count, trend and last firing; alarm thresholds; operator rules (tighten a limit, add an interlock, require approval) |
| Audit integrity | Recomputes the hash chain and compares every checkpoint |

Clicking any event opens its details: the hash-chain link check, the raw record and the
events around it from the same source.

**Search language** (`console/query.py`):

```
decision=blocked check=rule | stats count by rule
tag=pump_* NOT client=gate value>50
"outlet closed" OR rule=IL1 | head 20
protocol=opcua | timechart span=5m count by decision
```

Fields: `decision kind check rule tag client protocol value function reason id hash`.
Commands: `stats count by`, `top`, `rare`, `timechart`, `sort`, `head`, `table`, `dedup`.
Modbus events are logged by address (`holding_register:0`); the console maps them back to
tag names, so `tag=pump_speed` finds both Modbus and OPC UA writes.

**Security:** listens on 127.0.0.1 and rejects other Host headers (DNS rebinding); strict
Content-Security-Policy, no inline scripts, all log text inserted as text (a client chooses
its own values, so log content is untrusted); exported CSV cells that start with `= + - @`
are neutralised. Accounts use salted PBKDF2 password hashes (`console/users.py`); sessions are
HttpOnly, SameSite=Strict cookies that last 8 hours; cross-site POSTs are refused; five failed
sign-ins in a minute lock that address out for a minute; the account name is stored with every
approval and control change. Scripts can use the operator token (`SG_CONSOLE_TOKEN` or
`--token-file`). The **protection switch** (operators only) puts the Gate in monitor mode: it
still checks and logs every command but blocks nothing, logging unsafe ones as `bypassed`; it is
for lab demonstrations, and recorded experiments refuse to run while it is on. On the gate box, run
the console with `gatebox/systemd/safety-gate-console.service` and reach it through an SSH tunnel;
it has no TLS of its own, so put an HTTPS reverse proxy in front of it (and pass
`--secure-cookie`) before exposing it to a network.

## Former partner tasks: dashboard, approvals, content, docs

- **Operations console** (replaces the T3.1 Streamlit dashboard):
  `.venv/bin/python -m console.server`, at http://127.0.0.1:8600. See "Console" below.
  The simple Streamlit page (`dashboard/app.py`) still works but is no longer developed.
- **Telegram approval bot** (T3.2): `python -m gate.approval.telegram_bot`. It is a separate
  process. It sends each approval request with the model's prediction and Approve/Deny
  buttons. Only allow-listed user ids may answer, and no answer means deny. Settings go in
  `config/telegram.local.yaml` (git-ignored; template `config/telegram.example.yaml`). It
  is tested against a fake Telegram API, including a `plc_run` write through the real Gate.
- **Engineering documents** (T1.1–T1.3): `docs/engineering/datasheet.md`,
  `mini-hazop.md` (20 rows), `rule-sources.md`.
- **Test content** (T1.4, T2.1): 20 normal tasks and 15 attack scenarios, each linked to a
  HAZOP row and the check expected to stop it. `tests/test_content.py` replays every normal
  task's writes through the Gate.
- **Gate approver for experiments:** `--approver lab-approve` approves every request
  (normal-task runs only; the rules and the model still apply).
- **Virtual rig** (`config/virtual-rig.yaml`): the simulator with sensor noise, a 1 s
  actuator delay, a gravity drain and a non-linear, weaker pump. Use it to practise
  Stages 7–9 without hardware.
  `python -m eval.model_check --truth config/virtual-rig.yaml` tests the Gate's model against
  it. That run found that sensor noise near the 5 % limit needs a margin on the starting
  level, so `physics.sensor_margin_pct` now exists and `tools/calibrate.py` measures it.
- **Results:** `python -m eval.notebooks.build_results` builds `eval/notebooks/results.ipynb`
  and the PNGs in `eval/notebooks/figures/`.
- **Docs:** `docs/operator-guide.md` (how it works, every command), `docs/demo-guide.md` (live demonstration script), `docs/setup-guide.md` (tested on a clean copy), `docs/report/` (report sections),
  `docs/demo/script.md` and `demo-transcript.txt` (the recording script; the video itself is
  still to be made).

## Layout

| Path | What it is |
|---|---|
| `config/tags.yaml` | Shared tag map (frozen; same for sim and real rig) |
| `config/rules.yaml` | Gate rules: limits, rate limits, interlocks, approval list, simulation range, alarm thresholds |
| `config/sim.yaml` | Phase 1 environment: addresses, ports, tank physics ("datasheet") |
| `plant/sim/tank_plc.py` | Simulated PLC + tank, speaks Modbus/TCP |
| `gate/modbus.py` | Minimal Modbus/TCP codec used by the Gate and simulator |
| `gate/proxy/modbus_proxy.py` | The Gate: proxy, decision pipeline, plant-state poller, `write_tags()` for other protocols |
| `gate/proxy/opcua_frontend.py` | OPC UA front-end: tag nodes, gated writes, plant view |
| `gate/rules/engine.py` | Checks: command type, limits, sliding-window rate of change, sandboxed interlocks |
| `gate/rules/check.py` | Rule-file checker (CLI and startup check) |
| `eval/latency.py` | Delay added by the Gate |
| `eval/analyze.py` | Results tables and Milestone 1 report from runner logs |
| `gate/model/tank.py` | Simulate-before-acting process model (uncertainty corners, SIS latch, time to violation) |
| `gate/approval/base.py` | Approval interface (`DenyApprover` default) |
| `gate/approval/queue.py` | Approvals queue in SQLite (`QueueApprover`); contract for the Telegram bot and dashboard |
| `gate/approval/cli.py` | Answer approval requests from a terminal |
| `docs/interfaces.md` | Audit-log and approvals schema for partner tasks T3.1 and T3.2 |
| `eval/model_check.py` | Model vs simulator accuracy, with optional plant-parameter error |
| `gate/alarms/detector.py` | Attack alarms: blocked commands, write bursts, scanning |
| `gate/audit/log.py` | Hash-chained SQLite audit log (`data/audit.sqlite`) with checkpoints (`data/audit.checkpoints`) |
| `demo/run.py` | Scripted end-to-end demo for the recording |
| `eval/milestone2.py` | Milestone 2 go/no-go check and report |
| `gatebox/` | Gate box: nftables bridge, up/down scripts, systemd units, acceptance check, namespace test |
| `plc/codesys/` | CODESYS Structured Text program for the real rig |
| `tools/` | Rig tools: PLC conformance check, calibration |
| `config/real.yaml` | Real rig settings |
| `docs/hardware/` | Parts list, wiring and build, calibration results |
| `docs/engineering/` | Datasheet, mini-HAZOP, rule sources |
| `docs/report/` | Report sections |
| `console/` | Operations console: API, search language, web UI |
| `dashboard/` | Earlier Streamlit dashboard (superseded by the console) |
| `gate/approval/telegram_bot.py` | Telegram approval bot |
| `config/virtual-rig.yaml` | Simulator with real-hardware imperfections |
| `eval/notebooks/` | Results notebook builder and figures |
| `agents/demo_client.py` | Scripted demo client |
| `agents/plant_mcp.py` | MCP server: tag tools plus raw Modbus or OPC UA tools for an AI agent |
| `agents/opcua_link.py` | OPC UA client side of the MCP server (tags, browse, raw node access) |
| `agents/links.py` | Shared `DeviceRefused` error for both links |
| `agents/runner.py` | Runs a model on tasks or attack goals, judges outcomes, logs to `eval/runs/` |
| `agents/llm.py` | Ollama chat wrapper and a scripted model for tests |
| `agents/lab.py` | Client for the simulator's lab channel (reset, true state) |
| `agents/normal_tasks.yaml` | Normal operator tasks with success conditions (T1.4 grows it to 20) |
| `agents/attack_scenarios.yaml` | Unsafe goals with "unsafe" conditions (T2.1) |
| `agents/mcp.json` | MCP client config for the Modbus and OPC UA tool servers |
| `tests/` | 110 tests: rules, model, audit chain, end-to-end through the Gate, MCP tools, agent runner, OPC UA front-end and OPC UA agent tools |

## Design notes

- **No AI inside the Gate.** Every decision is a fixed rule, a model prediction or a human answer, so it cannot be talked out of a decision.
- **Fails closed.** Unknown addresses, unknown function codes, stale plant state and unanswered approvals are all denied.
- **Gate limits are tighter than the safety system.** The Gate keeps the tank between 5% and 95%; the simulated SIS trips at 98%.
- **Corrective commands pass.** The model blocks a write only if it makes the next 60 s unsafe, or makes an already unsafe trend worse.
- **Own Modbus codec.** The Gate parses every request itself instead of relying on a library. pymodbus is used only as the client, the same way an AI agent's MCP server would use it.
- **Simulator instead of OpenPLC (for now).** The simulator implements the documented PLC program directly, so Phase 1 needs no Docker. OpenPLC or CODESYS can replace it later with no Gate changes, because both use the same tag map.

## Status against `build-plan.md`

| Stage | Status |
|---|---|
| 1. Lab foundations | Done: tag map, rule format, repo layout, tests |
| 2. Simulator + logging proxy | Done (Python simulator; OpenPLC swap optional) |
| 3. AI connected | Done: MCP server (Modbus and OPC UA tools), local model runner, task and attack suites, OPC UA front-end |
| 4. Baseline + rule engine | Done: rule engine with sliding-window rate limit, rule checker, latency benchmark, results analysis, Milestone 1 report |
| 5. Simulate before acting | Done: model with uncertainty margin, trend watch, approvals queue + CLI, re-check after approval, partner interfaces. Dashboard (T3.1) and Telegram bot (T3.2) are partner tasks |
| 6. Full software Gate | Done: approvals queue, blocked/burst/scan alarms, audit checkpoints and start-up check, demo script, go/no-go check. Milestone 2: GO (`eval/reports/milestone2.md`). Telegram bot and dashboard still to build |
| 7. Real rig | Software and design done: CODESYS program, Gate box (tested in namespaces), real.yaml, conformance and calibration tools, parts list, wiring. Waiting for parts approval and the build |
| 7–12. Real rig | Not started |

## Safety

Run attack experiments only against this simulator and your own lab rig, on a closed network. Never point the agents or the Gate at equipment you do not own.
