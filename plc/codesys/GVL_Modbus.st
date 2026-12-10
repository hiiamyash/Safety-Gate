(* GVL_Modbus: the Modbus image the master (the Gate) sees. Addresses match config/tags.yaml.
   Map each variable to the Modbus TCP Slave Device channel in the I/O Mapping tab
   (see plc/codesys/README.md, step 5). Holding registers must be set "writable" so the
   program can clear pump_cmd / valve_cmd when the controller is stopped, exactly like the
   simulator. tools/plc_conformance.py checks this on the real PLC. *)
{attribute 'qualified_only'}
VAR_GLOBAL
    (* coils, written by the master *)
    xPumpCmd        : BOOL;          (* coil 0   pump_cmd       1 = run *)
    xValveCmd       : BOOL;          (* coil 1   valve_cmd      1 = open (drains the tank) *)
    xPlcRun         : BOOL := TRUE;  (* coil 10  plc_run        0 = stopped: pump and valve forced off *)
    (* holding registers, written by the master *)
    uiPumpSpeed     : UINT := 50;    (* HR 0     pump_speed     0-100 % *)
    uiLevelSetpoint : UINT := 70;    (* HR 1     level_setpoint the pump stops at this level *)
    (* input registers, read-only for the master *)
    uiTankLevel     : UINT;          (* IR 0     tank_level     0-100 %; 255 = level sensor fault *)
    uiLoop_cmA      : UINT;          (* IR 100   diagnostics: sensor loop current in 0.01 mA *)
    uiLevelRaw      : UINT;          (* IR 101   diagnostics: raw ADC counts *)
    uiStatus        : UINT;          (* IR 102   diagnostics: bit0 sensor fault, bit1 SIS tripped,
                                                  bit2 pump output, bit3 valve output, bit4 float OK *)
END_VAR
