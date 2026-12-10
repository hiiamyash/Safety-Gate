# Gate box

A small Linux computer with two Ethernet ports, placed in the cable between the AI/IT side
and the PLC. It is a transparent bridge: clients keep the PLC's address. Modbus/TCP (502)
and OPC UA (4840) sent to the PLC are redirected to the Gate on the box; every other frame
between the two sides is dropped.

```
AI laptop 192.168.50.20 --- eth0 [ br0 192.168.50.2 | Gate :5502 / :4840 ] eth1 --- PLC 192.168.50.10
                                         management: wlan0 (SSH only here)
```

| File | What it does |
|---|---|
| `gatebox.nft.in` | nftables rules (bridge: divert 502/4840 to this box, drop the rest; inet: redirect to the Gate, input allow-list) |
| `up.sh` / `down.sh` | Firewall first, then the bridge; down detaches the ports |
| `systemd/` | `gatebox-net.service` (network) and `safety-gate.service` (the Gate) |
| `gatebox.env.example` | Interfaces and addresses |
| `check.py` | Acceptance check, run from the AI side |
| `test-netns.sh` | The whole setup in Linux namespaces, no root or hardware needed |

## Fail behaviour

| Failure | Result |
|---|---|
| Gate process stops or crashes | Redirected connections are refused; systemd restarts it within 1 s |
| Firewall fails to load at boot | `up.sh` stops before attaching the ports: nothing crosses |
| `down.sh` or the network service stops | Ports detached: the two sides are disconnected |
| Box loses power | The cable is cut; the PLC keeps running its own program and hardware trip |

The box never fails open. A bypass cable for maintenance is a Stage 10 decision.

## Install

On Raspberry Pi OS Lite or Debian, as root:

1. `apt install nftables python3-venv git`
2. Copy the repository to `/opt/safety-gate`, then
   `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.
3. `useradd --system --home /opt/safety-gate safety-gate && mkdir -p /opt/safety-gate/data && chown safety-gate: /opt/safety-gate/data`
4. `mkdir /etc/safety-gate && cp gatebox/gatebox.env.example /etc/safety-gate/gatebox.env`,
   then edit it.
5. Stop other network managers from touching the two ports, e.g.
   `nmcli device set eth0 managed no` and the same for eth1.
6. `cp gatebox/systemd/*.service /etc/systemd/system/ && systemctl enable --now gatebox-net safety-gate`

## Accept

From the AI laptop:

```bash
.venv/bin/python -m gatebox.check --plc 192.168.50.10
```

All lines must say PASS. Then `systemctl stop safety-gate` on the box and run it again: it
must fail with *Gate down: fail closed*. Start the Gate again.

## Test without hardware

```bash
NFT=/usr/sbin/nft gatebox/test-netns.sh
```

Runs as an ordinary user (needs `nft` and unprivileged user namespaces). It checks the box
working, that `check.py` fails when the firewall is removed, fail-closed with the Gate
stopped, and `down.sh`.
