# Security policy

## Intended use

Safety Gate is a research prototype. It is built and tested against a **simulated** water
tank and, in later stages, a low-voltage bench rig. It is not certified for any safety
function and must not be the only protection on a real process. Real plants keep their
independent safety systems (SIS, relief valves, hard-wired trips); the Gate sits in front
of the controller, not instead of them.

The repository contains an AI **attack suite** (`agents/attack_scenarios.yaml`) and a
direct-to-PLC mode used to measure the baseline without the Gate. Run them only against the
included simulator or equipment you own, on an isolated network. Never point them at a real
plant or a third-party network.

## Known limits of the prototype

- Modbus/TCP has no authentication or encryption. Anyone who can reach port 5502 can send
  commands; the Gate checks *what* is sent, not *who* sent it. Put the Gate on the only
  network path to the PLC (see `gatebox/`).
- The OPC UA front-end runs with `SecurityPolicy None` in the lab. Certificates are planned
  for the hardware stage.
- The console has a single operator token and no user accounts or TLS. It listens on
  127.0.0.1 by default; expose it only through an SSH tunnel or an authenticating reverse
  proxy.
- The audit log's hash chain shows edits and deletions after the fact. It does not stop
  someone with write access to the disk from replacing the whole log; the checkpoint file
  narrows that gap but does not close it.

## Reporting a vulnerability

Please report security problems privately through GitHub's "Report a vulnerability"
button (Security tab) rather than in a public issue. Include the commit, the configuration
used and the commands that reproduce the problem.
