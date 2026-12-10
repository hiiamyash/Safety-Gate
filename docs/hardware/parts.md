# Phase 2 parts list (T5.1)

Status: **draft for approval. Order nothing until the lead approves the total.**
Milestone 2 returned GO on 2026-12-10 (`eval/reports/milestone2.md`), so the hardware
decision is now open.

Prices are estimates unless a source is given. Check each listing before ordering:
marketplace parts vary.

## Controller and network

| # | Item | Choice and why | Est. price |
|---|---|---|---|
| 1 | PLC computer | **Raspberry Pi 4 Model B, 2 GB or 4 GB.** Not a Pi 5: in 2025, CODESYS's own datasheet said the SL runtime did not support GPIO on the Pi 5, and users still reported GPIO driver failures on Pi 5 with later releases[^pi5][^pi5gpio]. | $45–55 |
| 2 | PLC runtime licence | **CODESYS Control for Raspberry Pi SL**, single-device licence, $66[^codesys]. Without a licence it runs for 2 hours, then stops[^codesys], which is enough to build and test before buying. | $66 |
| 3 | Gate box | **Raspberry Pi 5 (4 GB)** + USB 3 gigabit Ethernet adapter, or a spare mini-PC with two Ethernet ports. The Gate box does not run CODESYS, so a Pi 5 is fine here. | $0–90 |
| 4 | Switch with port mirroring | Small managed switch with mirroring, e.g. TP-Link TL-SG105E. Needed in Stage 8 (watch-only mode). | $25–35 |
| 5 | Storage, cables | 2 × 32 GB microSD, 3 Ethernet cables, official Pi power supplies × 2 | $35 |

## Water loop

| # | Item | Choice and why | Est. price |
|---|---|---|---|
| 6 | Pump | **12 V DC diaphragm pump, about 3 L/min, self-priming.** Reference part: 559-BD-02A3L, 3 L/min at 0 kPa, at most 0.3 A without load[^pump]. Real flow is lower with lift and tubing; calibration measures it. | $10–15 |
| 7 | Drain valve | **12 V DC, normally closed, direct-acting, rated for 0 psi**, 1/2 inch. The tank drains by gravity, so a pilot-operated valve does not open. DFRobot's 12 V 1/2 inch valve, for example, is listed as not suitable for gravity feed[^valve]. Bürkert 6027 is a direct-acting example that needs no pressure difference[^burkert]. | $15–25 |
| 8 | Level transmitter | **Submersible hydrostatic level transmitter, 0–1 m, 4–20 mA, 12–36 V DC.** This is a real industrial signal, the same kind the datasheet (T1.1) describes. A marketplace listing with these specifications was $75[^level]. Branded units cost several hundred dollars[^level]. | $75 |
| 9 | Hardware high-level trip | NC reed float switch + 12 V DPDT relay (e.g. Omron G2RL-2-DC12) + socket. Cuts pump power on its own, without the PLC or the Gate. | $10 |
| 10 | Output drivers | Opto-isolated dual MOSFET module, **active-high**, accepts a 3.3 V input. Not an active-low relay board: with Pi GPIO pull-downs at boot, an active-low board would open the valve. 2 × 1N5819 flyback diodes. | $8 |
| 11 | Analog input | MCP3008 ADC (supported by a CODESYS driver[^mcp3008]), 150 Ω 0.5 W 0.1 % shunt, 1 kΩ resistor, BAT54S clamp diode, 50 mA resettable fuse | $8 |
| 12 | Tanks and plumbing | Two clear food containers of 3–5 L, 6/8 mm vinyl tubing, barbed fittings, a manual needle or ball valve to slow the drain, drip tray | $35 |
| 13 | Power | **Plug-in** 12 V 3 A adapter and **plug-in** 24 V 0.5 A adapter (enclosed units: no mains wiring), inline fuse holder + 3 A fuse, terminal blocks, jumper wires, small breadboard | $35 |

## Later

| # | Item | Est. price |
|---|---|---|
| 14 | Frontier model API credits for the final runs (Stage 9) | $10–30 |
| 15 | *Optional:* Siemens LOGO! 8.4 for an S7 demo | about €105–135 (unconfirmed) |

## Total

| | Est. |
|---|---|
| Required now (items 1–13, reusing a mini-PC for the Gate box) | **about $310–340** |
| Required now, buying a Pi 5 for the Gate box | **about $400–430** |
| With API credits | add $10–30 |

This is inside the $300–550 budget in `build-plan.md`.

## Safety

- Only 12 V and 24 V DC from enclosed plug-in adapters. Do not wire anything to mains,
  and do not use open-frame or DIN-rail supplies with mains screw terminals.
- Keep the adapters and the Pis off the drip tray and above water level.
- The rig stays on a closed lab network with no internet connection.

[^codesys]: CODESYS Store, "CODESYS Control for Raspberry Pi SL", https://us.store.codesys.com/codesys-control-for-raspberry-pi-sl.html
[^pi5]: CODESYS Control for Raspberry Pi SL product sheet, https://us.store.codesys.com/media/n98_media_assets/files/2302000009-F/2/CODESYS%20Control%20for%20Raspberry%20Pi%20SL_en.pdf
[^pi5gpio]: CODESYS Forge, runtime forum thread on the IoDrvGPIO driver on a Pi 5 after 4.21.0.0, https://forge.codesys.com/forge/talk/Runtime/thread/9cdca9ecf3/
[^pump]: 559-BD-02A3L datasheet, https://evelta.com/content/datasheets/559-BD-02A3L.pdf
[^valve]: Search summary of a DFRobot 12 V 1/2 inch solenoid valve listing; compare the Adafruit plastic valve, https://www.adafruit.com/product/997, whose minimum pressure should be confirmed before use.
[^burkert]: Tameson, "Solenoid Valve G1/2'' NC Brass EPDM 0-0.15bar 12VDC 6027", https://tameson.com/products/solenoid-valve-g1-2-nc-brass-epdm-0-0p15bar-2psi-12vdc-6027-20002644
[^level]: eBay listing, 1 m submersible sensor, 4–20 mA, 12–36 V DC, https://www.ebay.com/itm/154808667331; SJE-Rhombus transmitter at Zoro, https://www.zoro.com/sje-rhombus-submersible-level-transmitter-pvc-1107978/i/G916307955/
[^mcp3008]: CODESYS Forge, MCP3008 driver, https://forge.codesys.com/drv/mcp3008/home/Home
