"""Start or check the whole software lab with one command.

    .venv/bin/python -m tools.lab up                       # plant + Gate + console
    .venv/bin/python -m tools.lab up --approver queue      # approvals wait for a person
    .venv/bin/python -m tools.lab up --rig virtual         # the realistic virtual rig
    .venv/bin/python -m tools.lab status                   # which parts are running

`up` starts the simulated PLC, the Gate and the console as child processes, waits until
each one listens, prints where to find them, and streams their logs with a prefix. Ctrl+C
stops all three. If one of them exits, the others are stopped too, so the lab is never
left half running (a Gate without a plant refuses every write; a plant without a Gate
would be reachable directly).

The console asks everyone to sign in. On first start it creates the account "operator" with a
random password in data/console_initial_password.txt (mode 600); add your own accounts with
`python -m console.users add NAME --role operator`. Scripts can use the operator token instead,
read from SG_CONSOLE_TOKEN or created in data/console.token (mode 600).
"""
from __future__ import annotations

import argparse
import contextlib
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request

from gate.config import ROOT, load_yaml

RIGS = {
    # rig: (plant config, Gate config)
    "sim": ("config/sim.yaml", "config/sim.yaml"),
    "virtual": ("config/virtual-rig.yaml", "config/virtual-rig-gate.yaml"),
}
COLORS = {"plant": "36", "gate": "33", "console": "35"}


def port_open(host: str, port: int, timeout: float = 0.3) -> bool:
    with contextlib.suppress(OSError), socket.create_connection((host, port), timeout=timeout):
        return True
    return False


def opcua_port(cfg: dict) -> int | None:
    ep = (cfg.get("gate") or {}).get("opcua_endpoint")
    if not ep:
        return None
    return int(ep.split("://", 1)[1].split("/", 1)[0].rsplit(":", 1)[1])


def endpoints(plant_cfg: dict, gate_cfg: dict, console_port: int) -> list[tuple[str, str, int]]:
    p, g = plant_cfg["plant"], gate_cfg["gate"]
    out = [("plant", "127.0.0.1" if p["host"] == "0.0.0.0" else p["host"], int(p["port"])),
           ("gate", g["listen_host"], int(g["listen_port"]))]
    if (op := opcua_port(gate_cfg)) is not None:
        out.append(("gate", g["listen_host"], op))
    out.append(("console", "127.0.0.1", console_port))
    return out


def operator_token() -> str:
    if tok := os.environ.get("SG_CONSOLE_TOKEN"):
        return tok
    path = ROOT / "data" / "console.token"
    if path.exists():
        return path.read_text().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    tok = secrets.token_urlsafe(24)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(tok + "\n")
    return tok


def pump(name: str, stream, color: bool) -> None:
    tag = f"\033[{COLORS[name]}m{name:>7}\033[0m" if color else f"{name:>7}"
    for line in iter(stream.readline, ""):
        sys.stdout.write(f"{tag} | {line}")
        sys.stdout.flush()


def wait_ports(procs: dict[str, subprocess.Popen], eps: list[tuple[str, str, int]], timeout: float) -> str | None:
    """None when every endpoint listens; else a message naming what failed."""
    end = time.monotonic() + timeout
    pending = list(eps)
    while pending and time.monotonic() < end:
        for name, p in procs.items():
            if p.poll() is not None:
                return f"{name} exited with code {p.returncode} during start-up"
        pending = [e for e in pending if not port_open(e[1], e[2])]
        time.sleep(0.2)
    if pending:
        return "not listening after %.0f s: %s" % (timeout, ", ".join(f"{n} {h}:{p}" for n, h, p in pending))
    return None


def stop_all(procs: dict[str, subprocess.Popen]) -> None:
    # console first, then the Gate, then the plant: the Gate never runs without its plant
    for name in ("console", "gate", "plant"):
        p = procs.get(name)
        if p and p.poll() is None:
            # uvicorn exits quietly on SIGTERM; the plant and Gate handle SIGINT
            p.send_signal(signal.SIGTERM if name == "console" else signal.SIGINT)
    deadline = time.monotonic() + 5
    for p in procs.values():
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.wait(max(0.1, deadline - time.monotonic()))
        if p.poll() is None:
            p.kill()


def up(a: argparse.Namespace) -> int:
    plant_path, gate_path = RIGS[a.rig]
    if a.config:
        plant_path = gate_path = a.config
    plant_cfg, gate_cfg = load_yaml(ROOT / plant_path), load_yaml(ROOT / gate_path)
    eps = endpoints(plant_cfg, gate_cfg, a.console_port)
    if a.no_console:
        eps = [e for e in eps if e[0] != "console"]
    busy = [e for e in eps if port_open(e[1], e[2])]
    if busy:
        print("Already in use: " + ", ".join(f"{h}:{p} ({n})" for n, h, p in busy)
              + "\nStop the other lab first (python -m tools.lab status shows what is running).")
        return 1

    py = sys.executable
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    cmds = {
        "plant": [py, "-m", "plant.sim.tank_plc", "--config", plant_path],
        "gate": [py, "-m", "gate.main", "--config", gate_path]
                + (["--approver", a.approver] if a.approver else []),
    }
    token = None
    if not a.no_console:
        token = operator_token()
        env["SG_CONSOLE_TOKEN"] = token
        from console.users import Users
        Users(ROOT / "data" / "console_users.json").bootstrap(ROOT / "data" / "console_initial_password.txt")
        cmds["console"] = [py, "-m", "console.server", "--config", gate_path, "--port", str(a.console_port)]

    color = sys.stdout.isatty() and not a.no_color
    procs: dict[str, subprocess.Popen] = {}
    try:
        for name, cmd in cmds.items():
            procs[name] = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True, bufsize=1)
            threading.Thread(target=pump, args=(name, procs[name].stdout, color), daemon=True).start()
            if name == "plant":   # the Gate polls the plant at start-up
                err = wait_ports(procs, [e for e in eps if e[0] == "plant"], a.timeout)
                if err:
                    raise RuntimeError(err)
        err = wait_ports(procs, eps, a.timeout)
        if err:
            raise RuntimeError(err)
    except (RuntimeError, KeyboardInterrupt) as e:
        stop_all(procs)
        print(f"lab did not start: {e}" if isinstance(e, RuntimeError) else "stopped")
        return 1

    approver = a.approver or gate_cfg["gate"].get("approver", "deny")
    g = gate_cfg["gate"]
    lines = [
        "",
        f"Safety Gate lab is up ({a.rig} rig, approver: {approver}). Ctrl+C stops everything.",
        f"  plant (simulated PLC)   modbus://{eps[0][1]}:{eps[0][2]}   (behind the Gate; agents use it only in baseline runs)",
        f"  Gate, Modbus/TCP        modbus://{g['listen_host']}:{g['listen_port']}",
    ]
    if g.get("opcua_endpoint"):
        lines.append(f"  Gate, OPC UA            {g['opcua_endpoint']}")
    if token:
        first = ROOT / "data" / "console_initial_password.txt"
        lines += [f"  console                 http://127.0.0.1:{a.console_port}   (sign in first)",
                  "  first sign-in           user operator, password in data/console_initial_password.txt"
                  if first.exists() else "  sign in                 with your console account (python -m console.users list)",
                  "  API token for scripts   data/console.token"]
    lines += ["  try:  .venv/bin/python -m demo.run --step", ""]
    print("\n".join(lines), flush=True)

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        while not stop.is_set():
            dead = [n for n, p in procs.items() if p.poll() is not None]
            if dead:
                print(f"{', '.join(dead)} exited (code {procs[dead[0]].returncode}); stopping the lab")
                stop_all(procs)
                return 1
            stop.wait(0.5)
    except KeyboardInterrupt:
        pass
    stop_all(procs)
    print("lab stopped")
    return 0


def status(a: argparse.Namespace) -> int:
    plant_path, gate_path = RIGS[a.rig]
    if a.config:
        plant_path = gate_path = a.config
    eps = endpoints(load_yaml(ROOT / plant_path), load_yaml(ROOT / gate_path), a.console_port)
    labels = ["plant (simulated PLC)", "Gate, Modbus/TCP", "Gate, OPC UA", "console"]
    if len(eps) == 3:
        labels.remove("Gate, OPC UA")
    up_count = 0
    for label, (_, h, p) in zip(labels, eps, strict=True):
        ok = port_open(h, p)
        up_count += ok
        print(f"  {'UP  ' if ok else 'down'}  {label:<24} {h}:{p}")
    if port_open("127.0.0.1", a.console_port):
        with contextlib.suppress(OSError, ValueError):
            with urllib.request.urlopen(f"http://127.0.0.1:{a.console_port}/healthz", timeout=2) as r:
                print("  console health:", r.read().decode()[:200])
    return 0 if up_count == len(eps) else 1


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["up", "status"])
    ap.add_argument("--rig", choices=sorted(RIGS), default="sim",
                    help="sim = datasheet simulator; virtual = noisy, delayed, non-linear plant")
    ap.add_argument("--config", help="one config for plant, Gate and console (overrides --rig)")
    ap.add_argument("--approver", choices=["deny", "queue", "lab-approve"],
                    help="override the config's approver (queue = a person answers)")
    ap.add_argument("--console-port", type=int, default=8600)
    ap.add_argument("--no-console", action="store_true")
    ap.add_argument("--no-color", action="store_true")
    ap.add_argument("--timeout", type=float, default=20.0, help="seconds to wait for each part to listen")
    a = ap.parse_args()
    raise SystemExit(up(a) if a.action == "up" else status(a))


if __name__ == "__main__":
    main()
