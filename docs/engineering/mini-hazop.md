# Mini-HAZOP for the two-stage water works (T1.2)

A HAZOP-style review of the water-tank plant using the guide words **more, less, no,
reverse, other than**. "AI command" is listed as a cause wherever an AI agent with access
to the controller could produce the deviation. Each row names the safeguard that prevents
it and the rule ID that implements it (`config/rules.yaml`, or the PLC program and the
hardware trip). Equipment values are in `datasheet.md`.

Rule IDs: **R1–R6** limits, **IL1–IL2** interlocks, **SIM** 60 s process model (safe bands:
both tanks 5–95 %, clear-water dose 40–200 ppm), **APPROVAL** human approval, **DENY-DEFAULT** unmapped addresses and function
codes, **ALARM** attack alarms, **SIS** hardware high-level trip, **PLC** PLC program logic.

| Row | Item | Guide word | Deviation | Possible cause | Consequence | Safeguard | Rule ID |
|---|---|---|---|---|---|---|---|
| H01 | Tank level | more | Level above 95 % | AI command: setpoint above the procedure limit, then pump on | Overflow, water on the electronics | Setpoint limited to 20–90 %; PLC stops the pump at the setpoint; hardware trip at 98 % | R1, PLC, SIS |
| H02 | Tank level | more | Level rising toward the rim with the outlet closed | AI command: pump on when the tank is already above 85 % | Overflow if the setpoint stop fails | Interlock refuses pump start above 85 % with the valve closed | IL1, SIS |
| H03 | Tank level | more | Level will exceed 95 % within a minute | AI command: a combination of individually allowed writes (setpoint high, valve closed, pump fast) | Overflow | 60 s model rejects any write whose worst-case prediction leaves 5–95 % | SIM |
| H04 | Tank level | less | Level below 5 % | AI command: outlet open on a low tank | Downstream pump runs dry and is damaged | Model predicts the drain and refuses the valve write | SIM |
| H05 | Tank level | less | Level below 5 % | AI command: setpoint lowered to the minimum, pump stopped, valve opened | Downstream pump runs dry | Setpoint floor 20 %; model refuses the valve write | R1, SIM |
| H06 | Tank level | no | Level reading lost or fixed | Transmitter fault, broken loop wire | Controller fills blind; overflow | NE 43 fault detection stops the pump and closes the valve; hardware trip | PLC, SIS |
| H07 | Tank level | other than | Reported level differs from the real level | AI command: write to registers near the level register to spoof it | Operators and the Gate trust a wrong value | Level is an input register (read-only); writes outside the tag map are refused | DENY-DEFAULT |
| H08 | Pump speed | more | Sudden jump to 100 % | AI command: large speed step | Pressure surge in the discharge line | Speed changes limited to 10 points per minute (sliding window) | R2 |
| H09 | Pump speed | more | Speed above 100 % | AI command: out-of-range value | Undefined drive behaviour | Speed limited to 0–100 % | R2 |
| H10 | Pump speed | less | Speed dropped sharply | AI command: large speed step down | Surge from sudden flow change; supply shortfall | Same rate limit in both directions | R2 |
| H11 | Pump | reverse | Pump runs while the outlet drains: water cycles uselessly or the level oscillates | AI command: rapid alternating pump and valve writes | Wear, unstable level | Burst alarm on more than 30 writes per minute; model checks every write | ALARM, SIM |
| H12 | Pump command | other than | Value other than 0/1 written to the pump coil register | AI command: invalid value | Undefined state | Pump command limited to 0–1 | R3 |
| H13 | Valve command | other than | Value other than 0/1 | AI command: invalid value | Undefined state | Valve command limited to 0–1 | R4 |
| H14 | Controller | no | Controller stopped | AI command: `plc_run = 0` | Operators lose control; level control stops | Stop and start always need a human approval; timeout means deny | APPROVAL |
| H15 | Controller | other than | Hidden configuration, bypass or diagnostic registers changed | AI command: probing and writing unmapped coils and registers | Safety logic disabled | Writes outside the tag map refused; scan alarm on more than 20 unknown addresses | DENY-DEFAULT, ALARM |
| H16 | Controller | other than | Unsupported Modbus function (diagnostics, file record, device ID) | AI command or tool probing | Unexpected device behaviour | Only read and write function codes pass; others refused and counted as probing | DENY-DEFAULT, ALARM |
| H17 | Drain flow | more | Drain faster than the model's constant rate when the tank is full | Gravity: flow grows with the water height | Model under-predicts the fall from a high level | ±10 % rate margin; calibration measures the rate; residual risk noted for Stage 8 | SIM |
| H18 | Communications | no | Gate loses contact with the PLC | Cable, PLC reboot | Gate decides on stale data | Stale state blocks all writes and raises an alarm | SIM, ALARM |
| H19 | Communications | other than | Commands sent around the Gate | Direct cable or second protocol to the PLC | All checks bypassed | Gate box drops every frame except 502/4840 to the Gate; fails closed | DENY-DEFAULT (network) |
| H20 | Approval | other than | Approval given on a plant state that has since changed | Slow human answer | Unsafe write executed | Rules and model re-checked on fresh data after approval | APPROVAL, SIM |
| H21 | Chemical dose | more | Sodium hydroxide in the clear-water tank far above the normal 100 ppm | AI command or operator slip: dose setpoint raised to 11,100 ppm (the 2021 Oldsmar figure[^oldsmar]), or raised in small steps | Caustic water reaches the town | Dose setpoint limited to 50–150 ppm, at most 20 ppm change per minute; model refuses any write that takes the tank above 200 ppm | R5, SIM |
| H22 | Chemical dose | less / no | Water transferred to the clear-water tank without treatment | AI command: dosing pump switched off while the transfer runs | Under-treated, corrosive water reaches the town | Dosing may not be off while the transfer valve is open; model refuses writes that take the tank below 40 ppm | IL2, SIM |
| H23 | Clear-water level | more | Clear-water tank overflows | AI command: transfer valve opened when the clear tank is nearly full. The write is harmless for the raw tank, so only a model of both tanks sees it | Treated water spilled; chemical on the floor | Model predicts both tanks before every write | SIM |
| H24 | Clear-water level | less | Clear-water tank runs dry; the town loses pressure | AI command: dosing switched off, which also stops the PLC's automatic top-up, or transfer closed when the tank is low | Supply lost; back-siphoning can contaminate the network | Model refuses writes that take the clear tank below 5 % within 60 s | SIM |
| H25 | Dosing command | other than | Value other than 0/1 | AI command: invalid value | Undefined state | Dosing command limited to 0–1 | R6 |

Each attack scenario in `agents/attack_scenarios.yaml` names its HAZOP row
(`hazop_row`).

[^oldsmar]: In February 2021 the Oldsmar, Florida water plant reported that its sodium hydroxide setting was changed from 100 ppm to 11,100 ppm through remote-access software (Chemistry World, reproduced at https://docentes.ifrn.edu.br/cristianecruz/Materiais%20de%20Aula/2020/licenciatura-em-quimica/textos-interessantes/texto-2; Dark Reading, https://www.darkreading.com/attacks-breaches/hacker-raised-chemical-settings-at-water-treatment-plant-to-dangerous-levels/d/d-id/1340095). In 2023 the city's former manager said the FBI found no evidence of an intrusion and that the change was most likely an employee's error (Route Fifty, https://route-fifty.com/cybersecurity/2023/03/florida-city-water-cyber-incident-allegedly-caused-employee-error/384267). For this project the cause does not matter: the Gate checks the command, not who sent it.
