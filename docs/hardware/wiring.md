# Rig wiring and build (T5.2)

> **Safety:** only 12 V and 24 V DC from enclosed plug-in adapters. Never wire anything to
> mains. Unplug both adapters before changing any wiring. Keep all water on the tray and
> the electronics above it. The rig stays on a closed lab network.

## How it works

```
             +--------- upper tank (the tank the PLC controls) ---------+
             |   level transmitter on the bottom      float switch at 98%|
             +-----^--------------------------------------------+--------+
                   | pump (12 V, speed by time-proportioning)   | drain valve (12 V, NC, gravity)
                   |                                            | + manual needle valve to slow it
             +-----+--------------------------------------------v--------+
             |                     lower tank (sump)                     |
             +-----------------------------------------------------------+
```

The marks on the upper tank set the scale: **0 %** is a little above the transmitter, and
**100 %** is just below the rim. Mount the float switch at **98 %**
(`physics.sis_trip_level`). The pump moves water up; the open valve lets it fall back.

## Raspberry Pi (PLC) pins

| Signal | BCM GPIO | Header pin | Connects to |
|---|---|---|---|
| Pump output | 17 | 11 | MOSFET module input 1 |
| Valve output | 27 | 13 | MOSFET module input 2 |
| High float OK | 22 | 15 | SIS relay contact 2 (NO); 10 kΩ from GPIO22 to GND |
| SPI MOSI | 10 | 19 | MCP3008 DIN (pin 11) |
| SPI MISO | 9 | 21 | MCP3008 DOUT (pin 12) |
| SPI clock | 11 | 23 | MCP3008 CLK (pin 13) |
| SPI CE0 | 8 | 24 | MCP3008 CS (pin 10) |
| 3.3 V | — | 1 | MCP3008 VDD (16) and VREF (15); SIS relay contact 2 (COM); MOSFET module logic supply if it needs one |
| GND | — | 6 | MCP3008 AGND (14) and DGND (9); MOSFET module input ground; 24 V adapter minus |

GPIO 17, 22 and 27 have pull-downs at power-up, so with an **active-high** driver the pump
and valve stay off while the Pi boots, resets or crashes.

## Circuits

**Pump (12 V).** 12 V adapter + → 3 A fuse → SIS relay contact 1 (COM → NO) → pump + →
pump − → MOSFET channel 1 load −. 1N5819 across the pump (band toward +).

**Valve (12 V).** 12 V + → fuse → valve → MOSFET channel 2 load −. 1N5819 across the coil
(band toward +).

**Hardware high-level trip (SIS).** 12 V + → float switch (closed while the water is below
it) → relay coil → 12 V −. Diode across the coil. The relay is energised in normal
operation. When the float rises, a wire breaks or the float fails open, the relay drops,
pump power is cut, and GPIO22 goes low. This works with no PLC, Gate or software.

**Level transmitter (4–20 mA, 24 V).** 24 V adapter + → 50 mA resettable fuse →
transmitter + → transmitter − → top of the 150 Ω shunt → bottom of the shunt → 24 V −
(= Pi GND). The shunt top also goes through 1 kΩ to MCP3008 CH0 (pin 1). A BAT54S clamps
CH0 to 3.3 V and GND. 4 mA gives 0.6 V, 20 mA gives 3.0 V. The fuse and the 1 kΩ protect
the ADC if the transmitter shorts.

The 12 V side and the Pi share no ground: the MOSFET module is opto-isolated, and the
relay contact is dry. Only the 24 V loop shares the Pi's ground.

## Build order

1. Draw the final wiring on paper with your actual parts and check every polarity.
2. **Dry test, no water:** pump and valve unplugged from the plumbing. Power up and check:
   lifting the float by hand clicks the relay off; GPIO22 follows it.
3. Install CODESYS and the program (`plc/codesys/README.md`). In CODESYS, check that
   pump_cmd and valve_cmd switch the MOSFET channels (LEDs) and that pump_speed 50
   gives a 0.5 s on / 0.5 s off pattern.
4. **With water:** fill the sump only. Run the pump by hand from CODESYS for a few seconds,
   check for leaks, then the valve.
5. Mark 0 % and 100 % on the upper tank. Record the loop current at each (diagnostic input
   register 100, in 0.01 mA) and enter it in `GVL_Param` (`rEmpty_mA`, `rFull_mA`).
6. Raise the water past the float by hand-filling: the pump must stop even with pump_cmd = 1.
7. Run `tools/plc_conformance.py`, then `tools/calibrate.py` (T5.3).

Done when (T5.2): the pump and valve switch from the Pi, and the level reading changes as
the tank fills.
