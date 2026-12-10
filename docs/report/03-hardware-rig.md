# Hardware rig

**Status: designed, not built.** The parts list (`docs/hardware/parts.md`, about
$310–430) is awaiting approval. The results in this report come from the simulator and the
virtual rig.

## Design

| Part | Choice | Why |
|---|---|---|
| Controller | Raspberry Pi 4 running CODESYS Control for Raspberry Pi SL | A real IEC 61131-3 PLC runtime with a Modbus TCP server; Pi 4 because CODESYS GPIO support on the Pi 5 was unreliable |
| PLC program | `plc/codesys/*.st` | The simulator's program in Structured Text, with the same tag map, so the Gate's model applies unchanged |
| Pump | 12 V diaphragm pump, speed by time-proportioning over 1 s | Works on a plain GPIO through a MOSFET module |
| Valve | 12 V normally closed, direct-acting, 0 psi | A gravity drain cannot open a pilot-operated valve |
| Level | Submersible 4–20 mA transmitter → 150 Ω shunt → MCP3008 | A genuine industrial signal, with NAMUR NE 43 open-wire and short detection |
| High-level trip | Float switch driving a relay in the pump's power line | Stops the pump with no software at all; a broken wire also stops it |
| Gate box | Second small Linux computer as a transparent bridge | Clients keep the PLC's address; only Modbus and OPC UA reach the Gate, nothing else crosses |

Wiring, pins and the build order are in `docs/hardware/wiring.md`. The rig uses only 12 V
and 24 V DC from enclosed plug-in adapters, sits on a drip tray, and stays on a closed
network.

## Fail behaviour of the Gate box

The Gate box fails closed. If the Gate process stops, redirected connections are refused.
If the firewall fails to load, the bridge ports are never attached. If the box loses power,
the cable is cut and the PLC keeps running its own program and hardware trip.
`gatebox/test-netns.sh` builds the box, the PLC and an AI laptop as Linux namespaces on one
machine. It checks all of this without root or hardware, and it passes.

## Acceptance tools

| Tool | What it proves |
|---|---|
| `gatebox/check.py` (from the AI side) | The Gate is in the path: an unsafe write is refused, other PLC ports are unreachable |
| `tools/plc_conformance.py` (from the Gate box) | The PLC behaves as the Gate's model assumes, e.g. a stop clears the pump and valve commands |
| `tools/calibrate.py` (from the Gate box) | Fill and drain rates, delays and sensor noise; prints the physics block for `config/real.yaml` |

All three are tested against the simulator. The two rig tools were also run against the
virtual rig (`config/virtual-rig.yaml`).
