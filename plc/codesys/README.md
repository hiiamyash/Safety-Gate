# CODESYS program for the real rig

The Structured Text files here are the water-tank controller for the Raspberry Pi 4. The
program is the simulator's PLC program (`plant/sim/tank_plc.py`) on real I/O, so the Gate's
process model and tag map work unchanged.

| File | What it is |
|---|---|
| `GVL_Modbus.st` | The Modbus image the Gate sees; addresses match `config/tags.yaml` |
| `GVL_IO.st` | GPIO and ADC variables |
| `GVL_Param.st` | Rig constants: sensor scaling, SIS level, pump time-proportioning period |
| `FB_LevelScale.st` | 4–20 mA → %, with NAMUR NE 43 open-wire/short detection |
| `FB_TimeProportional.st` | pump_speed as on-time per second, on a plain GPIO |
| `PLC_PRG.st` | The controller |

Not yet compiled in CODESYS: no Windows machine with the IDE was available while writing
it. Expect small fixes on first build. `tools/plc_conformance.py` checks the behaviour that
matters once it runs.

## Setup

1. **Pi:** flash Raspberry Pi OS Lite (check the package release notes for the supported
   release), enable SPI (`sudo raspi-config` → Interface Options → SPI), set a static address
   `192.168.50.10/24` on eth0, and change the default password.
2. **IDE:** on a Windows PC, install the CODESYS Development System V3.5 and, with the
   CODESYS Installer, the *CODESYS Control for Raspberry Pi* package.
3. **Runtime:** Tools → *Update Raspberry Pi*; give the Pi's address and install the
   runtime. Without a licence it stops after 2 hours; restart it to continue.
4. **Project:** new Standard project for *CODESYS Control for Raspberry Pi SL* (64-bit if
   offered), main task cyclic **10 ms**. Create GVL_Modbus, GVL_IO, GVL_Param (Global
   Variable Lists), FB_LevelScale and FB_TimeProportional (Function Blocks, ST) and
   PLC_PRG (Program, ST). Paste each file: declarations in the top pane, code in the
   bottom pane.
5. **I/O:** under the device tree's GPIO device, set GPIO 17 and 27 as outputs and 22 as
   input; map them to `GVL_IO.xPumpOut`, `GVL_IO.xValveOut`, `GVL_IO.xHighFloatOk`. Add an
   MCP3008 below the SPI master (`spidev0.0`) and map channel 0 to `GVL_IO.uiLevelRaw`.
6. **Modbus:** add Ethernet → *Modbus TCP Slave Device*. Port 502. Enable **holding
   registers writable** (so the program can also write them). Sizes: coils at least 11,
   holding registers at least 2, input registers at least 103, all starting at 0. Map:

   | Modbus | Variable |
   |---|---|
   | coil 0 / 1 / 10 | `GVL_Modbus.xPumpCmd` / `xValveCmd` / `xPlcRun` |
   | holding register 0 / 1 | `GVL_Modbus.uiPumpSpeed` / `uiLevelSetpoint` |
   | input register 0 | `GVL_Modbus.uiTankLevel` |
   | input registers 100–102 | `uiLoop_cmA`, `uiLevelRaw`, `uiStatus` (diagnostics) |

   Dialog names differ between CODESYS versions. If the device cannot give the program
   write access to coils and holding registers, use the ModbusFB library's server
   (`ModbusFB.ServerTCP`; examples on CODESYS Forge) with arrays the program owns.
7. **OPC UA** (optional): only for an OPC UA baseline *without* the Gate. Through the Gate
   box, port 4840 always reaches the Gate's OPC UA server, never this one.
8. **Download** (Online → Login), start, and create the boot application.
9. **Security:** enable CODESYS user management and set a password. The Gate box blocks the
   programming port from the AI side; keep the engineering PC on the PLC side.

## Acceptance

From the Gate box, with the upper tank between 20 % and 80 %:

```bash
.venv/bin/python -m tools.plc_conformance --config config/real.yaml
```

Every check must pass. The important one is *stop clears pump_cmd and valve_cmd*: if it
fails, step 6's write access is not working, and the Gate's model would mispredict a
restart.

## Differences from the simulator

| Situation | Simulator | Real PLC |
|---|---|---|
| Level sensor fault | cannot happen | pump off, valve closed, `tank_level` = 255 |
| pump_speed above 100 | fills faster | counts as 100 |
| High-level trip | software only | software copy plus the hardware float relay |
| Pump speed | continuous | time-proportioned over 1 s |
