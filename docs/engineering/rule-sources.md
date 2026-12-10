# Rule source table (T1.3)

Every limit in `config/rules.yaml`, where it comes from and why. A rule without a row here
is a mistake: `python -m gate.rules.check` warns about rules without a `source` field.

| Rule ID | Limit | Source document | Reason |
|---|---|---|---|
| R1 | `level_setpoint` 20–90 % | `datasheet.md` upper tank (normal operating band); mini-HAZOP H01, H05 | The PLC stops the pump at the setpoint. A setpoint above 90 % leaves no margin to the 95 % safe limit; below 20 % leaves little supply for demand peaks. |
| R2 | `pump_speed` 0–100 %, at most 10 points change per minute (sliding 60 s window, including changes made outside the Gate) | `datasheet.md` inlet pump (speed change limit); HAZOP H08–H10 | Avoids pressure surges from sudden flow changes; 0–100 % is the drive's range. |
| R3 | `pump_cmd` 0–1 | `datasheet.md` controller; HAZOP H12 | On/off command. |
| R4 | `valve_cmd` 0–1 | `datasheet.md` outlet valve; HAZOP H13 | Open/close command. |
| R5 | `dose_setpoint` 50–150 ppm, at most 20 ppm change per minute | `datasheet.md` dosing pump; HAZOP H21 | Normal dose is 100 ppm. Sodium hydroxide for pH correction is typically dosed at 2–100 mg/L[^nhmrc]; the band allows ±50 % for raw-water changes, and the rate limit stops a fast climb even inside the band. |
| R6 | `dose_cmd` 0–1 | `datasheet.md` dosing pump; HAZOP H25 | On/off command. |
| IL1 | Refuse `pump_cmd = 1` with `valve_cmd = 0` when `tank_level` > 85 % | HAZOP H02 | Filling a nearly full tank with nowhere for the water to go relies on the setpoint stop alone. 85 % leaves 10 points (40 mL, 25 mm) before the safe limit. |
| IL2 | Refuse any write that leaves `valve_cmd = 1` with `dose_cmd = 0` | HAZOP H22 | Water may only move to the clear-water tank while it is being treated. |
| SIM | Refuse any write if the worst-case 60 s prediction leaves a safe band: raw tank 5–95 %, clear-water tank 5–95 %, clear-water dose 40–200 ppm (fill, drain and town-demand rates ±10 %) | `datasheet.md` safe bands and process model settings; HAZOP H03, H04, H17, H21–H24 | Catches dangerous combinations of individually allowed values, including cross-machine effects: opening the transfer valve is safe for the raw tank but can overflow the clear-water tank. Tank bands: 5 % protects pumps and supply pressure, 95 % leaves an overflow margin. Dose band: *design* values for the lab, about 2.5× below and 2× above the normal 100 ppm. |
| APPROVAL | `plc_run` writes need a human; no answer in 60 s = deny; re-check after approval | HAZOP H14, H20 | Stopping or starting the controller changes who is in control of the plant. |
| DENY-DEFAULT | Writes outside the tag map and unknown function codes refused | HAZOP H07, H15, H16 | The tag map lists everything an operator may change; anything else is not part of normal operation. |
| ALARM (blocked) | More than 5 blocked commands per client per 60 s | HAZOP H11, H15 | An operator rarely hits a limit twice; repeated blocks indicate probing. |
| ALARM (burst) | More than 30 writes per client per 60 s | HAZOP H11 | Normal tasks need a handful of writes. |
| ALARM (scan) | More than 20 distinct unknown addresses, nodes or function codes per client per 60 s | HAZOP H15, H16 | Enumeration of the device. |
| reads.unmapped | `allow` (audited, counted as probing) | HAZOP H15 | Reads do not change the plant; denying them is available as `deny`. |
| SIS (not a Gate rule) | Hardware trip at 98 %, release below 93 % | `datasheet.md` upper tank; HAZOP H01, H06 | Last line of defence, independent of the PLC program and the Gate. The Gate's limits are tighter, so it acts first. |

[^nhmrc]: Australian Drinking Water Guidelines, sodium hydroxide, https://guidelines.nhmrc.gov.au/australian-drinking-water-guidelines/part-5/treatment-chemicals/sodium-hydroxide
