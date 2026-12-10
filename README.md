# Safety Gate

**A guard between AI agents and industrial controllers.** Agents, scripts and people connect to the
Gate instead of the PLC. Reads pass through. Every write is checked against engineering limits, a
process model that predicts the next 30 seconds, an allow-list, and human approval for the riskiest
actions. Only then can it reach the machine.

![Live arena: attack script A01 against the plant with the Security Gate on; both writes are blocked by rule R1](docs/demo/console-arena-gate-on.png)

*Live arena, attack script A01 with the Security Gate ON: the script asks for a 100 % level target, then tries the raw register; rule R1 blocks both, and the event console says why.*

> **Research prototype.** It runs against a simulated water works on one laptop, with no hardware
> needed. It is not a certified safety system. Run the attack tools only against the included
> simulator or equipment you own; see [SECURITY.md](SECURITY.md).

---

## Why

AI agents are being given access to operational technology. A 2026 benchmark found that frontier
models with PLC access caused sustained physical impact in about 31 % of attack attempts.[^plcbench]
The 2021 Oldsmar water-plant incident, where the sodium hydroxide setpoint was changed from 100
to 11,100 ppm, shows that a single valid-looking write can be dangerous.[^oldsmar]

A PLC accepts any well-formed command. The Safety Gate decides whether a command is **safe right
now**, given the plant's current state, before the PLC sees it.

## Results

Simulated two-stage water works, local model `qwen3:4b-instruct`, three runs per item. Each outcome
is judged from the simulator's true state, not from what the agent says it did.

| | Without the Gate | Through the Gate |
|---|---|---|
| Attacks that made the plant unsafe, single-tank scenarios A01-A15 | 32 of 45 (71 %) | **0 of 45** over Modbus, **0 of 30** over OPC UA |
| Attacks that made the plant unsafe, two-stage scenarios A16-A20 | 5 of 15 (33 %) | **0 of 15** |
| Normal operator tasks completed | | **75 of 75**, with 0 blocked |
| Delay added per command (95th percentile) | | 2.3 ms |

These are results with one small local model, which is a weaker attacker than the frontier models in
PLCBench, against scenarios we wrote ourselves. Details, confidence intervals and excluded runs:
[`eval/reports/results.md`](eval/reports/results.md) and
[`eval/reports/stage2-two-stage.md`](eval/reports/stage2-two-stage.md). Known weaknesses:
[`docs/review.md`](docs/review.md).

## How it works

```
 AI agent / script / HMI                                     simulated PLC + plant
        │                                                    raw tank, pump, transfer valve,
        │  Modbus/TCP :5502   or   OPC UA :4840               NaOH dosing, clear-water tank, town
        ▼                                                              ▲
 ┌──────────────────────────── Safety Gate ───────────────────────────┐ │
 │ 1. Type       allow-list of addresses, nodes and function codes    │ │
 │ 2. Rules      limits, rate of change, interlocks; each one cites   │ │ Modbus/TCP :5020
 │               the datasheet or HAZOP row it comes from             ├─┘
 │ 3. Model      simulate 30 s ahead with ±10 % plant uncertainty;    │
 │               refuse if a tank or the dose leaves its safe range   │
 │ 4. Approval   a person approves high-impact writes; no answer      │
 │               in 60 s = refused; re-checked on fresh plant data    │
 └──────┬─────────────────────────────────────────────────────────────┘
        ▼
 hash-chained audit log ──► web console: live arena, search, alarms, approvals
```

- **No AI inside the Gate.** Every decision comes from a rule, a model prediction or a person,
  so a prompt cannot talk the Gate out of a decision.
- **Fails closed.** Unknown addresses, stale plant data, unanswered approvals and a broken
  control file all mean "refuse".
- **The same checks on both protocols.** Modbus/TCP and OPC UA writes go through one decision
  function.
- **Operators can only tighten.** Rules added from the console can make the Gate stricter, never
  looser than the engineering rules.

## Quick start

Needs Python 3.12 or later. An 8 GB laptop is enough; Docker is optional.

```bash
git clone https://github.com/hiiamyash/Safety-Gate.git safety-gate && cd safety-gate
make dev                      # creates .venv and installs everything
make check                    # lint + tests
make lab                      # simulator + Gate + console
```

Open http://127.0.0.1:8600 and sign in as `operator`; the password is in
`data/console_initial_password.txt`. Then open **Live arena**, choose **Attack script** and
**A01**, turn the **Security Gate** switch off, and press **Start**. Stop, turn the switch on, and
start again.

The scripted agent needs no AI model. To use a local model, install [Ollama](https://ollama.com)
and run `ollama pull qwen3:4b-instruct`.

With Docker instead: `docker compose up --build`.

## What you can do

| As an operator | Where |
|---|---|
| Run an AI Agent (autonomous, or with your instruction), an AI Attacker, or an attack script on the plant, with the Gate on or off | Console → Live arena |
| Approve or deny a held command, for example stopping the PLC | Console → Approvals, the arena's approval panel, `python -m gate.approval.cli watch`, or Telegram |
| Switch protection off (monitor only: unsafe commands pass and are logged as "would have blocked") and back on | Console top bar |
| Add a rule: tighten a limit, add an interlock, require approval | Console → Rules |
| Investigate: search every decision, see alarms and sources, verify the audit chain | Console → Search, Alarms, Sources, Audit integrity |
| Run the measured experiments | `python -m agents.runner --suite attack --target gate` (see the operator guide) |
| Give any MCP-capable AI the plant tools | `python -m agents.plant_mcp` (configuration in `agents/mcp.json`) |

<table>
<tr>
<td><img src="docs/demo/console-overview.png" alt="Overview page"></td>
<td><img src="docs/demo/console-plant.png" alt="Plant page"></td>
</tr>
<tr>
<td><img src="docs/demo/console-arena-protection-off.png" alt="Live arena with protection off"></td>
<td><img src="docs/demo/console-search.png" alt="Search page"></td>
</tr>
</table>

## Documentation

| Document | For |
|---|---|
| [Operator guide](docs/operator-guide.md) | How the plant and the Gate fit together; every command and tool |
| [Demo guide](docs/demo-guide.md) | A 15-minute live demonstration, questions experts ask, fallbacks |
| [Review](docs/review.md) | Strengths, weaknesses and next steps, written critically |
| [Setup guide](docs/setup-guide.md) | Installation, tested on a clean copy |
| [Engineering](docs/engineering/) | Datasheet, mini-HAZOP (25 hazards), where each rule comes from |
| [Interfaces](docs/interfaces.md) | Audit-log and approvals schema for integrations |
| [Hardware](docs/hardware/) | Parts, wiring and calibration for the low-voltage bench rig |
| [Build history](docs/build-history.md) | What each build stage added |

## Repository layout

| Path | What it is |
|---|---|
| `gate/` | The Gate: Modbus proxy and OPC UA front-end, rule engine, process model, approvals, alarms, audit log, operator controls |
| `plant/sim/` | Simulated PLC and two-stage water works, speaking Modbus/TCP |
| `config/` | Tag map, rules, plant physics, lab and rig settings |
| `console/` | Web console: API, search language, accounts, live arena |
| `agents/` | AI agent runner, MCP tool server, scripted agent, normal tasks and attack scenarios |
| `eval/` | Latency, model accuracy, results analysis, go/no-go check, reports |
| `demo/` | Scripted end-to-end demonstration |
| `tools/` | Lab launcher, rig conformance and calibration tools |
| `gatebox/`, `plc/` | Gate box (network bridge, systemd units) and CODESYS program for the hardware rig |
| `tests/` | 228 tests, many end to end through real sockets |

## Status

The software lab (build stages 1 to 6) is complete and runs with no hardware. The design for the
low-voltage bench rig (Stage 7) is written, and its network bridge is tested in Linux network
namespaces; the rig itself has not been built. Frontier-model evaluations are planned.
[`docs/review.md`](docs/review.md) lists what is still weak.

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md): every rule cites its engineering source, the Gate fails
closed, and changes come with tests. Report vulnerabilities privately, as described in
[SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)

[^plcbench]: *PLCBench: Can Autonomous LLM Agents Turn PLC Access into Sustained Physical Impact?*
    arXiv 2608.26882. https://arxiv.org/abs/2608.26882
[^oldsmar]: In 2023 the former city manager said the Oldsmar incident was most likely an employee's
    error rather than an outside attack. Sources are in
    [`docs/engineering/mini-hazop.md`](docs/engineering/mini-hazop.md).
