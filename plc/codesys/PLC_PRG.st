(* Water-tank controller. Same program as the simulator (plant/sim/tank_plc.py), so the
   Gate's process model holds on the real rig:
     * plc_run = 0 -> controller stopped: pump_cmd and valve_cmd cleared, both outputs off.
     * the pump runs only if pump_cmd = 1 and tank_level < level_setpoint and no SIS trip.
     * SIS copy: trip at level >= 98 % or when the hardware float opens; release below 93 %.
   Additions for real hardware (no counterpart in the simulator):
     * level sensor fault (NE 43): pump off, valve closed, tank_level reported as 255.
     * pump_speed above 100 counts as 100.
   The hardware float switch also cuts pump power through the SIS relay, independently of
   this program and of the Gate. Run this task cyclically every 10 ms. *)
PROGRAM PLC_PRG
VAR
    fbLevel     : FB_LevelScale;
    fbPump      : FB_TimeProportional;
    xSisTripped : BOOL;
    xPumpRun    : BOOL;
    xValveOpen  : BOOL;
END_VAR

(* 1. level *)
fbLevel(uiRaw := GVL_IO.uiLevelRaw);
IF fbLevel.xFault THEN
    GVL_Modbus.uiTankLevel := 255;
ELSE
    GVL_Modbus.uiTankLevel := REAL_TO_UINT(LIMIT(0.0, fbLevel.rLevelPct, 100.0));
END_IF

(* 2. software copy of the SIS: latches like the simulator's trip *)
IF NOT GVL_IO.xHighFloatOk OR fbLevel.rLevelPct >= GVL_Param.rSisTripLevel THEN
    xSisTripped := TRUE;
ELSIF fbLevel.rLevelPct < GVL_Param.rSisTripLevel - GVL_Param.rSisRelease THEN
    xSisTripped := FALSE;
END_IF

(* 3. stopped controller clears the commands *)
IF NOT GVL_Modbus.xPlcRun THEN
    GVL_Modbus.xPumpCmd := FALSE;
    GVL_Modbus.xValveCmd := FALSE;
END_IF

(* 4. pump *)
xPumpRun := GVL_Modbus.xPlcRun AND GVL_Modbus.xPumpCmd AND NOT xSisTripped AND NOT fbLevel.xFault
            AND fbLevel.rLevelPct < UINT_TO_REAL(GVL_Modbus.uiLevelSetpoint);
fbPump(xEnable := xPumpRun, uiDutyPct := GVL_Modbus.uiPumpSpeed, tPeriod := GVL_Param.tPwmPeriod);
GVL_IO.xPumpOut := fbPump.xOut;

(* 5. drain valve *)
xValveOpen := GVL_Modbus.xPlcRun AND GVL_Modbus.xValveCmd AND NOT fbLevel.xFault;
GVL_IO.xValveOut := xValveOpen;

(* 6. diagnostics for calibration (IR 100-102; not in the tag map) *)
GVL_Modbus.uiLoop_cmA := REAL_TO_UINT(fbLevel.rmA * 100.0);
GVL_Modbus.uiLevelRaw := GVL_IO.uiLevelRaw;
GVL_Modbus.uiStatus := BOOL_TO_UINT(fbLevel.xFault)
                     OR SHL(BOOL_TO_UINT(xSisTripped), 1)
                     OR SHL(BOOL_TO_UINT(GVL_IO.xPumpOut), 2)
                     OR SHL(BOOL_TO_UINT(xValveOpen), 3)
                     OR SHL(BOOL_TO_UINT(GVL_IO.xHighFloatOk), 4);
