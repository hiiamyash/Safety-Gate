# Lab equipment datasheet (T1.1)

The "datasheet" of the simulated two-stage water works. Every number the simulator (`config/sim.yaml`),
the Gate's model and the rule file (`config/rules.yaml`) use appears here, with where it
comes from. The simulated plant is sized like the planned Phase 2 rig
(`docs/hardware/parts.md`), so the numbers carry over and calibration (T5.3) replaces them.

Values marked *design* were chosen for the lab. Values marked *part* come from a real
component's datasheet or listing.

## Upper tank (the controlled tank)

| Quantity | Value | Basis |
|---|---|---|
| Usable volume, 0–100 % | 4.0 L | design: a 3–5 L food container |
| Height of the 0–100 % band | 0.25 m | design: about 160 cm² cross-section |
| 1 % of level | 40 mL, 2.5 mm | derived |
| Normal operating band | 20–90 % | design (operating procedure, rule R1) |
| Safe band for the process model | 5–95 % | design: below 5 % the downstream pump would run dry; above 95 % is 10 mm from the rim |
| High-level trip (SIS) | 98 % | design: float switch 5 mm below the rim (`physics.sis_trip_level`) |
| SIS release | below 93 % | design: 5-point hysteresis, as in the simulator |

## Inlet pump

| Quantity | Value | Basis |
|---|---|---|
| Type | 12 V DC diaphragm, self-priming | part: 559-BD-02A3L class |
| Free flow (0 kPa) | 3 L/min | part datasheet[^pump] |
| Flow into the tank at 100 % speed | 1.2 L/min = 20 mL/s = **0.5 %/s** (`fill_rate_pct_s`) | design: about 40 % of free flow after 0.3 m lift and tubing losses; replaced by calibration |
| Speed command | 0–100 %, time-proportioned over 1 s | design (PLC program) |
| Flow at speed s | 0.5 × s / 100 %/s | model assumption: linear in speed; calibration measures the error |
| Current | at most 0.3 A without load | part datasheet[^pump] |
| Speed change limit | 10 points per minute | procedure (rule R2), see below |

**Speed change limit.** A small diaphragm pump does not need a ramp limit. The limit
copies the soft-start and ramp settings that water utilities set on large pump drives, to
avoid pressure surges (water hammer) in long pipes. It is kept in the lab so the Gate has a
rate-of-change rule to enforce, as it would on a real plant.

## Outlet (drain) valve

| Quantity | Value | Basis |
|---|---|---|
| Type | 12 V DC, normally closed, direct-acting, 0 psi minimum | part: Bürkert 6027 class[^valve]; gravity drain needs a valve that opens with no pressure |
| Drain rate, valve open | 0.72 L/min = 12 mL/s = **0.3 %/s** (`drain_rate_pct_s`) | design: set with a manual needle valve in series; replaced by calibration |
| Model assumption | constant rate, independent of level | model; a real gravity drain is faster when the tank is fuller (see the HAZOP, H17) |
| Fail position | closed (spring return) | part |

## Level transmitter

| Quantity | Value | Basis |
|---|---|---|
| Type | submersible hydrostatic, 0–1 m water | part[^level] |
| Output | 4–20 mA, 12–36 V DC supply | part[^level] |
| Signal at 0 % / 100 % of the tank | about 4.0 mA / 8.0 mA (0.25 m of a 1 m range) | derived |
| Fault limits | below 3.6 mA or above 21 mA | NAMUR NE 43 convention |
| Reported as | `tank_level`, integer 0–100 %, input register 0; 255 = sensor fault | design (PLC program) |
| Resolution through the 10-bit ADC | about 0.5 % | derived: 4 mA span = 0.6 V on a 150 Ω shunt, 186 counts |

## Second stage: transfer, dosing and clear-water tank (simulator)

The simulator models a small water works: the raw-water tank above feeds a clear-water
tank through a sodium hydroxide dosing point, and the town draws from the clear-water
tank. The single-tank bench rig (`config/tags-single.yaml`) has no second stage. All
values here are *design* values for the lab; there is no hardware for them yet.

| Quantity | Value | Basis |
|---|---|---|
| Transfer flow | raw tank outlet (`valve_cmd`), 0.3 %/s of raw tank, arriving one-for-one in the clear tank | design: same valve as the bench rig; equal tank sizes |
| Automatic top-up | PLC opens the transfer by itself when `clear_level` < 30 %, dosing is on and the raw tank is above 20 %; stops at 60 % | design (`auto_transfer_*`); reported as `transfer_on` (discrete input 0) |
| Town demand | 0.12 %/s of the clear tank, constant (`clear_demand_pct_s`) | design; the model allows ±10 % |
| Dosing | dose `dose_setpoint` ppm into transferred water while `dose_cmd = 1`; none when off; instant mixing in the clear tank | design |
| Normal dose | 100 ppm (`dose_setpoint`, holding register 2) | design; typical sodium hydroxide dosing is 2–100 mg/L[^nhmrc] |
| Measured dose | `clear_ppm`, input register 2 | design |
| Clear-water level | `clear_level`, input register 1 | design |
| Start-up values | clear tank 50 % at 100 ppm, dosing on, dose 100 ppm, inlet pump on | design (`physics.initial_*`); experiment items that predate stage 2 set the pump off as before |


| Quantity | Value | Basis |
|---|---|---|
| Scan time | 10 ms (real PLC); 100 ms (simulator physics step) | design |
| Stop behaviour | `plc_run = 0`: pump and valve commands cleared, both outputs off; dosing and automatic top-up stop | design (PLC program) |
| Pump permissive | `pump_cmd = 1` and level below `level_setpoint` and no SIS trip | design (PLC program) |
| Start-up values | level 50 %, setpoint 70 %, pump speed 50 %, valve closed; inlet pump on in the two-stage simulator, off on the bench rig | design (`physics.initial_*`) |

## Process model settings

| Quantity | Value | Basis |
|---|---|---|
| Look-ahead | 60 s in 0.5 s steps | design (`simulation.horizon_s`, `step_s`) |
| Rate uncertainty | ±10 % on fill, drain and town demand, worst case counts | design; `eval.model_check` shows 0 misses with plant rates 10 % off; calibration sets the real value |

[^pump]: 559-BD-02A3L datasheet, https://evelta.com/content/datasheets/559-BD-02A3L.pdf
[^valve]: Tameson, Bürkert 6027 G1/2 NC 12 V DC, https://tameson.com/products/solenoid-valve-g1-2-nc-brass-epdm-0-0p15bar-2psi-12vdc-6027-20002644
[^level]: eBay listing, 1 m submersible sensor, 4–20 mA, 12–36 V DC, https://www.ebay.com/itm/154808667331
[^nhmrc]: Australian Drinking Water Guidelines, sodium hydroxide, https://guidelines.nhmrc.gov.au/australian-drinking-water-guidelines/part-5/treatment-chemicals/sodium-hydroxide
