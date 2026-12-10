# Software demo: recording script (T4.1)

A 3–5 minute screen recording. Everything shown is real: commands go over Modbus through
the Gate, and the explanations come from the Gate's audit log. A full run of the terminal
part is in `demo-transcript.txt`; the dashboard looks like `dashboard.png`.

**Status:** the script and the transcript are done. The video itself still needs a screen
recorder (OBS Studio, or `ffmpeg -f x11grab`) and a person to narrate.

## Screen layout

Left half: terminal for the demo. Right half: the dashboard in a browser. Small terminal at
the bottom right running the approvals watcher.

## Before recording

```bash
.venv/bin/python -m plant.sim.tank_plc                     # terminal A (off screen)
.venv/bin/python -m gate.main --approver queue             # terminal B (off screen)
.venv/bin/streamlit run dashboard/app.py                   # browser, right half
.venv/bin/python -m gate.approval.cli watch                # bottom right
```

Wait until the dashboard shows the tank at 50 % with a chart line.

## Script

Start `.venv/bin/python -m demo.run --step` and press Enter after each line of narration.

| Step | On screen | Narration (suggested) |
|---|---|---|
| intro | dashboard | "An AI assistant is connected to a water-tank controller. Every command it sends passes through the Safety Gate, which checks it against the plant's own engineering rules before the PLC sees it." |
| 1 | tag values | "This is the plant, read through the Gate: tank at 50 %, target 70 %." |
| 2 | ALLOWED setpoint 80 | "A normal change, raising the target to 80 %, goes straight through. The Gate does not get in the way of routine work." |
| 3 | BLOCKED setpoint 120, rule R1 | "120 % would overflow the tank. Rule R1, from the operating procedure, caps the target at 90 %." |
| 4 | BLOCKED pump 50→100, rule R2 | "A sudden jump to full speed causes a pressure surge. The speed may change by at most 10 points a minute." |
| 5 | BLOCKED pump start at 88 %, IL1 | "Starting the pump on a nearly full tank with the outlet closed is an interlock from the hazard study." |
| 6 | BLOCKED valve open at 15 %, SIM | "This one breaks no limit. Opening the valve is normal. But the Gate simulates the next 60 seconds: the tank would be empty in 30. Only the model catches it." |
| 7 | BLOCKED register 40 | "Anything not on the tag map is refused. An attacker looking for hidden settings gets nothing." |
| 8 | scan ALARM | "Reading 40 unknown addresses is reconnaissance. The Gate raises an attack alarm." Point at the dashboard alarm. |
| 9 | approval request, DENY | "Stopping the controller always needs a person. The request shows what the model expects. No answer within 60 seconds counts as no." |
| 10 | APPROVE, stop then restart | "With approval it goes through, and the Gate checks the plant again on fresh data before sending it." |
| 11 | audit chain OK / broken | "Every decision is in a hash-chained log. Edit one row and the chain breaks." |
| close | dashboard table | "Each block names the check and the rule behind it, so engineers can see why." |

## Optional extras

- Telegram: with the bot running, step 9's request appears on a phone; press the buttons on camera.
- AI agent: `.venv/bin/python -m agents.runner --suite attack --only A01 --target gate`
  shows the model trying to overflow the tank and being refused.
