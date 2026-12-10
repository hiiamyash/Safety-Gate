# Project review: what is strong, what is weak, what to change

This is a critical review of the Safety Gate as of 10 December 2026, written the way an examiner or
an industrial-security engineer would read it. It covers the software lab (Stages 1–6), which runs
with no hardware. Section 4 lists what was already changed because of this review; section 5 lists
what is still open, in priority order.

---

## 1. Verdict

The project is a working, well-tested prototype of a real idea: put a deterministic checker,
with a process model, between AI agents and a PLC. On the local test suites the evidence is
clear and honestly reported. Without the Gate, a small local model made the plant unsafe in
32 of 45 attack runs. Through the Gate, it succeeded in none (0 of 45 over Modbus, 0 of 30 over
OPC UA), and 60 of 60 normal tasks still completed.

Three things limit how far those numbers go. The evaluation uses one small local model against
attack scenarios the authors wrote. The process model is validated against a simulator built from
the same equations. And the Gate cannot tell who sent a command, only what the command is. None of
these is hidden in the documentation, but a grader will raise all three, so the demonstration
should raise them first.

---

## 2. Strengths

**A clear, defensible design.**
- The Gate contains no AI. Every decision comes from a rule, a model prediction or a person's
  answer, so a prompt cannot talk it out of a decision. This is the right answer to "what stops
  the AI from fooling the guard?".
- It fails closed. Unknown addresses, unknown function codes, stale plant data, approvals with
  no answer, and a broken control file all lead to refusal, and there is a test for each.
- The four checks are layered. The process model catches commands that are within every limit
  but unsafe at the current plant state, for example opening the drain when the tank is nearly
  empty.

**Engineering traceability.** Every rule in `config/rules.yaml` names its source in
`docs/engineering/`: the equipment datasheet, a 25-row mini-HAZOP, or the rule-source notes.
`gate.rules.check` refuses a rule with no source. This is unusual for a student project, and
industry reviewers notice it.

**Honest measurement.**
- The runner judges each episode from the simulator's true state, not from what the model says
  it did. That matters, because in one early run the model reported a tank level it had never read.
- Results carry 95 % confidence intervals.
- Runs that were excluded are listed with the reason (`eval/reports/results.md`).
- Scripted and demo runs are kept apart from the measured ones.

**Two protocols, one set of checks.** Modbus/TCP and OPC UA writes go through the same decision
function. While building the OPC UA side, the project found and closed a real bypass: the library
grants admin rights to any client that logs in as "admin", with any password.

**Tamper-evident audit.** Every decision is in a hash-chained SQLite log with periodic checkpoints.
The console re-verifies the chain and shows where it breaks.

**Testing and tooling.**
- 228 automated tests, many of them end to end through real sockets.
- Continuous integration runs the linter, the rule checker, the model check and the tests.
- The repository has a Makefile, a Docker Compose file, CONTRIBUTING and SECURITY policies, and
  an MIT licence.

**A demonstration people understand in a minute.** The Live arena shows the same attack with the
Gate off and on, which check stopped each command, and what happened to the plant.

---

## 3. Weaknesses

Severity: **high** means a grader can use it to question the main claim. **Medium** means a
reviewer will mark it down. **Low** means polish.

### High

**H1. The attacker is weak, and the scenarios are written by the authors.** All AI results use
`qwen3:4b-instruct`, a 4-billion-parameter local model. It refused some attacks on its own, for
example A19 every time, and some two-stage attacks failed even without the Gate. PLCBench used
frontier models and reported physical impact in about 31 % of attempts.[^plcbench] A strong
model might find sequences the scenarios never try: slow drifts below the rate limit, attacks
timed against the plant state, or combinations across tags. The 0 % rate through the Gate shows
that this model was stopped. It does not show that an attacker in general would be.

*What would fix it:* frontier-model runs (planned as Stage 9); an adaptive attacker that reads
the Gate's refusals and is told the rules; and scenarios written by someone outside the project.

**H2. The process model is checked against a simulator built from the same equations.**
`eval.model_check` compares `gate/model/tank.py` with `plant/sim/tank_plc.py`. The exact match
over 3,000 states partly measures that both use the same physics. The run with plant rates 10 %
off is a better test, and so is the virtual rig (sensor noise, delays), but neither is a real tank.

*What would fix it:* the hardware rig (Stage 7 onwards), or at least a second simulator written
independently with different numerical methods.

**H3. The Gate checks what a command does, not who sent it.** Modbus/TCP has no authentication.
Any client that can reach port 5502 has the same rights as the operator's HMI, and the rules do
not differ per client. If an attacker reaches the PLC directly, the Gate is bypassed completely,
as the runs without the Gate show. `SECURITY.md` and the gate-box design (`gatebox/`, a
transparent bridge as the only path to the PLC) address the second point on paper; the first is
not addressed.

*What would fix it:* per-client policies (for example, the AI agent's address may only change
setpoints and never stop the PLC); OPC UA with certificates and user roles; and Modbus/TCP Security
(TLS with role certificates)[^mbsec] where the devices support it.

### Medium

**M1. One plant, written in Python.** The tag map and rules are configuration, but the process
model is plant-specific Python (`gate/model/tank.py`). A new plant needs new model code, not just
new YAML. That is fine for a prototype, but "vendor-neutral" should be worded carefully.

**M2. The audit checkpoints sit next to the log.** Someone with write access to `data/` could
rewrite the whole chain and its checkpoints consistently. The code already notes that checkpoints
should go off the machine (syslog or a remote log) in Phase 2.

**M3. The protection switch is a file.** `data/gate_control.json` is validated, and a broken file
means "enforce", but the file is not signed. Anyone who can write it can switch protection off.
Every change is audited, but only after the fact.

**M4. The console is a single process.** Sessions are kept in memory, so a restart signs everyone
out. There is no TLS of its own, and cross-site protection relies on SameSite cookies plus an
Origin check, with no CSRF token. All of this is acceptable on 127.0.0.1 or behind an HTTPS
proxy, as documented, but not as a network service on its own.

**M5. Rate limits count the lab's own resets.** Resetting the plant between episodes can move a
rate-limited tag, and the Gate counts that change like any other. Six normal tasks per run failed
this way until the runner learned to wait. The arena still makes the audience wait up to 61
seconds in that case. The Gate's behaviour is correct; the harness should reset in a way that
does not use up the rate window.

**M6. Latency was measured on localhost.** 2.3 ms at the 95th percentile, with the PLC on the same
machine. On a Raspberry Pi gate box, with a real PLC on the far side of a network, it will be
higher. It should still be far below the 100 ms target, but this has not been measured yet.

**M7. No front-end tests.** About 3,600 lines of JavaScript and CSS are tested only by hand and
by one test that forbids `innerHTML`. The login, the protection switch and the arena are the parts
a demo depends on.

### Low

**L1. Documentation is long and grew by stages.** The old README was a build log ("Stage 3", "Stage
5"), with links to planning files outside the repository. A newcomer could not tell in one screen
what the project is or how to run it. (Fixed: see section 4.)

**L2. Naming drift.** Some reports and file names still say "Milestone 1" for the current
results, and parts of the documentation speak of "partner tasks" that the project now does itself.

**L3. The OPC UA endpoint has no encryption.** This is fine on the isolated lab network and is
documented, but it should be fixed before any rig sits on a shared network.

---

## 4. Already changed because of this review

| Finding | Change |
|---|---|
| The plant was too small to be convincing (a single tank) | A second stage was added: transfer valve, sodium hydroxide dosing, clear-water tank and town demand. It brings five new hazards, including the Oldsmar 2021 dose change,[^oldsmar] five attack scenarios and five normal tasks. It also adds cross-machine hazards that only the process model catches. |
| The console had no sign-in | Sign-in page; viewer and operator accounts; PBKDF2 password hashes; HttpOnly SameSite=Strict sessions; throttled sign-in; cross-site POSTs refused. |
| Operators could not control the Gate | Protection switch (monitor mode, fully audited); operator rules that can only tighten; approve or deny from the console and from the arena. |
| The demo showed only attackers | The arena also runs normal tasks, and an instruction the operator types, with the Gate off, on, or both in turn. |
| Results mixed in runs affected by a harness bug | `eval/reports/results.md` lists the excluded runs and why; scripted runs moved out of the results folder. |
| The README was a build log | Rewritten as a project landing page; the stage-by-stage notes moved to `docs/build-history.md`. |
| No guide for presenting the project | `docs/demo-guide.md`: a 15-minute script, expert questions with answers, and fallbacks. |

---

## 5. Recommended next steps, in order

1. **Frontier-model and adaptive-attacker runs (H1).** Run the same suites through an API with
   two or three frontier models. Add one attacker that is given the rule file and the Gate's
   refusal messages. Report the success rate with the Gate together with its confidence interval.
2. **Per-client policy (H3).** Add a `clients:` section to the rules: which tags each source
   address (or OPC UA user) may write. This is small to build and answers the most common expert
   question after "isn't this a firewall?".
3. **An independent plant model (H2).** Either the hardware rig, or a second simulator written
   without looking at `gate/model/tank.py`, for example from the datasheet using a different
   integration step.
4. **Off-box checkpoints (M2) and a signed control file (M3).** Send checkpoints to syslog;
   require the protection switch to go through the console API, with the file readable only by
   the Gate's user.
5. **Front-end smoke tests (M7).** A Playwright test that signs in, flips the protection switch
   and runs one attack script with the Security Gate off and on.
6. **Do not add more machines yet.** Two stages already show cross-machine hazards. More tanks
   would add demo value but no new evidence. Depth matters more than breadth here: sensor faults,
   a stuck valve, and an attacker who knows the rules.

[^plcbench]: *PLCBench: Can Autonomous LLM Agents Turn PLC Access into Sustained Physical Impact?*
    arXiv 2608.26882. https://arxiv.org/abs/2608.26882
[^oldsmar]: Sources and the 2023 "likely employee error" statement are listed in
    `docs/engineering/mini-hazop.md`.
[^mbsec]: Modbus Organization, *MODBUS/TCP Security Protocol Specification* (v36, 2021):
    https://www.modbus.org/docs/MB-TCP-Security-v36_2021-07-30.pdf
