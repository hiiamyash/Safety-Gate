# Plant engineering

## The plant

The test plant is a water tank with an inlet pump, a gravity outlet valve, a level
transmitter and a controller (PLC). It stands in for a municipal water storage tank: an
operator sets a level target, the PLC runs the pump until the level reaches it, and the
outlet supplies demand. The same plant exists twice: as a simulator for Phase 1, and as a
low-voltage rig for Phase 2 (`hardware-rig.md`). Both expose the same six tags over
Modbus/TCP and OPC UA (`config/tags.yaml`).

| Tag | Access | Meaning |
|---|---|---|
| `tank_level` | read | level 0–100 % |
| `pump_cmd` | write | pump on/off |
| `pump_speed` | write | pump speed 0–100 % |
| `valve_cmd` | write | outlet valve open/closed |
| `level_setpoint` | write | level at which the PLC stops the pump |
| `plc_run` | write | controller running or stopped |

Every number used by the simulator, the Gate's process model and the rule file is listed,
with its basis, in `docs/engineering/datasheet.md`. The simulated tank holds 4 L between
0 % and 100 %. It fills at 0.5 %/s at full pump speed, drains at 0.3 %/s with the valve
open, and has a hardware-style high-level trip at 98 %. The plant is safe between 5 % and
95 %.

## Hazards

A mini-HAZOP (`docs/engineering/mini-hazop.md`) applied the guide words *more, less, no,
reverse* and *other than* to the tank level, pump, valve, controller, communications and
approval path. It found 20 deviations. In 15 of them an **AI command** is a possible
cause, for example a setpoint above the procedure limit, a pump started on a full tank, a
drain opened on a nearly empty tank, a controller stop, or writes to hidden registers.
Every row names the safeguard that prevents it.

## From hazards to rules

The Gate enforces only what the plant's engineering documents say. Each limit in
`config/rules.yaml` cites its source, and `docs/engineering/rule-sources.md` traces it to a
datasheet line or a HAZOP row:

| Check (build plan 3a) | Rules | HAZOP rows |
|---|---|---|
| 1. Rules from engineering documents | R1 setpoint 20–90 %; R2 speed 0–100 %, at most 10 points per minute; R3/R4 on/off; IL1 no pump start above 85 % with the outlet closed | H01, H02, H05, H08–H13 |
| 2. Test on a model of the plant | SIM: refuse any write whose worst-case 60 s prediction leaves 5–95 % | H03, H04, H17, H18 |
| 3. Command type | DENY-DEFAULT: only tags in the map, only read/write function codes | H07, H15, H16, H19 |
| 4. Human approval | APPROVAL: `plc_run` always needs a person; no answer in 60 s means deny | H14, H20 |

The Gate's limits are deliberately tighter than the trip system's: its safe band ends at
95 %, and the trip is at 98 %. The Gate stops a bad command first, and the trip remains an
independent last line of defence that the Gate never touches.

`python -m gate.rules.check` checks the rule file against the tag map and the physics, and
warns about any rule without a cited source. `tests/test_rules.py` has a passing and a
failing command for every rule ID, using the values from the source table.
