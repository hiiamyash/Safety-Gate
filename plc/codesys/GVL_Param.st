(* GVL_Param: rig constants. Fill the calibration values from tools/calibrate.py (T5.3). *)
{attribute 'qualified_only'}
VAR_GLOBAL CONSTANT
    rVref         : REAL := 3.3;     (* MCP3008 reference voltage, V *)
    rShuntOhm     : REAL := 150.0;   (* 4-20 mA shunt: 20 mA -> 3.0 V *)
    rEmpty_mA     : REAL := 4.0;     (* loop current at the 0 % mark   (calibrate) *)
    rFull_mA      : REAL := 8.0;     (* loop current at the 100 % mark: 0.25 m of a 0-1 m transmitter (calibrate) *)
    rFilterAlpha  : REAL := 0.1;     (* low-pass per cycle against ripple and sloshing *)
    rSisTripLevel : REAL := 98.0;    (* = physics.sis_trip_level in config/real.yaml *)
    rSisRelease   : REAL := 5.0;     (* trip releases this far below the trip level, as in the simulator *)
    tPwmPeriod    : TIME := T#1S;    (* time-proportioning period for pump_speed *)
END_VAR
