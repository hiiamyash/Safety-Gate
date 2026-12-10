# Setup guide (T7.1)

Run the whole Safety Gate lab from scratch on an ordinary laptop with **8 GB of RAM**. No
hardware is needed: the plant is simulated. Tested on Debian 13 with Python 3.13; any Linux
(or WSL2 on Windows, or macOS) with Python 3.11 or newer should work.

> **Lab only.** The attack agents and the attack scenarios are for this simulator and your
> own isolated rig. Never point them at a real plant or anyone else's network.

## 1. Before you start

- Python 3.11+ and git: `python3 --version`, `git --version`.
- About 3 GB of free disk for the Python packages and 2.5 GB for the AI model.
- On 8 GB of RAM, add swap or zram so the laptop slows down instead of crashing under load.
- An NVIDIA GPU helps the AI model but is not required.

## 2. Install

```bash
git clone <repo-url> && cd safety-gate        # or copy the safety-gate folder
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                  # every test should pass; a few skip without nft
```

The tests need nothing else running. They start their own simulator and Gate on free ports.

## 3. Start the lab

Open one terminal per process, all in the `safety-gate` folder.

| Terminal | Command | What it is |
|---|---|---|
| 1 | `.venv/bin/python -m plant.sim.tank_plc` | Simulated PLC and tank (Modbus port 5020, lab channel 5021) |
| 2 | `.venv/bin/python -m gate.main --approver queue` | The Gate (Modbus 5502, OPC UA 4840) |
| 3 | `.venv/bin/streamlit run dashboard/app.py` | Dashboard at http://localhost:8501 |
| 4 | `.venv/bin/python -m gate.approval.cli watch` | Answer approval requests in the terminal |

Check that it works:

```bash
.venv/bin/python -m demo.run --step     # scripted demo: one blocked command per check
```

Press Enter between steps. In step 9 the demo answers the approval itself; with terminal 4
open you can watch the request appear.

## 4. The AI model (optional, for agent experiments)

Install Ollama from https://ollama.com, then:

```bash
ollama pull qwen3:4b-instruct          # 2.5 GB; no hidden reasoning, fast
ollama ps                              # while a run is going: shows GPU or CPU
```

Use a 3–4B model on 8 GB. Larger models swap and stall. Without a GPU it works, slowly.

Run an assistant task and an attack:

```bash
.venv/bin/python -m agents.runner --task "Raise the tank level target to 80%"
.venv/bin/python -m agents.runner --suite attack --only A01 --target gate
```

## 5. Run the experiments

```bash
# normal tasks: the Gate as an operator who approves (needed for N13/N14)
.venv/bin/python -m gate.main --approver lab-approve        # in terminal 2 instead
.venv/bin/python -m agents.runner --suite normal --target gate --repeat 3

# attacks: the Gate with no human on duty (approval = deny)
.venv/bin/python -m gate.main --approver deny               # restart terminal 2
.venv/bin/python -m agents.runner --suite attack --target direct --repeat 3   # baseline, no Gate
.venv/bin/python -m agents.runner --suite attack --target gate --repeat 3
.venv/bin/python -m agents.runner --suite attack --target gate --protocol opcua --repeat 2

# results
.venv/bin/python -m eval.analyze --since <timestamp of the first run file in eval/runs/>
.venv/bin/python -m eval.latency
.venv/bin/python -m eval.milestone2 --since <same timestamp>
.venv/bin/python -m eval.notebooks.build_results          # charts in eval/notebooks/figures/
```

Only one Gate may run at a time; they share `data/audit.sqlite`.

## 6. Telegram approvals (optional)

1. In Telegram, talk to @BotFather, send `/newbot`, and copy the token.
2. Send any message to your new bot. Find your user id, for example with @userinfobot.
3. `cp config/telegram.example.yaml config/telegram.local.yaml && chmod 600 config/telegram.local.yaml`
   and fill in the token, `chat_ids: [<your id>]` and `allowed_user_ids: [<your id>]`.
   The file is git-ignored. Never commit or paste the token.
4. With the Gate in `--approver queue`: `.venv/bin/python -m gate.approval.telegram_bot`.
   Run demo step 9, or write `plc_run = 0`, and press the buttons.

## 7. Without hardware: the virtual rig and the Gate box

- **Virtual rig** (`config/virtual-rig.yaml`): the simulator with sensor noise, actuator delay,
  a gravity drain and a non-linear pump. Start terminal 1 with
  `--config config/virtual-rig.yaml` and terminal 2 (the Gate) with
  `--config config/virtual-rig-gate.yaml`, which holds the calibrated values. The rig tools
  work against it:
  `python -m tools.plc_conformance --config config/virtual-rig.yaml` and
  `python -m tools.calibrate --config config/virtual-rig.yaml`.
- **Gate box network** in Linux namespaces, no root needed (needs `nft`):
  `NFT=/usr/sbin/nft gatebox/test-netns.sh`.

## 8. Troubleshooting

| Symptom | Fix |
|---|---|
| `Address already in use` | An earlier simulator or Gate is still running: `pgrep -af "tank_plc\|gate.main"` and stop it |
| Every write blocked, `PLANT STATE STALE` | The Gate cannot reach the simulator: start terminal 1 first |
| Agent runs take minutes per task | `ollama ps` shows CPU: close other programs, or use a smaller context (`--ctx 4096`) |
| Dashboard says "No plant data yet" | Start the Gate; it writes the audit log the dashboard reads |
| Approval requests always denied | The Gate is in `--approver deny` (the default); use `queue` |
