(* 4-20 mA level transmitter -> percent of tank, with NAMUR NE 43 fault detection. *)
FUNCTION_BLOCK FB_LevelScale
VAR_INPUT
    uiRaw     : UINT;     (* MCP3008 counts, 0..1023 *)
END_VAR
VAR_OUTPUT
    rmA       : REAL;     (* filtered loop current, mA *)
    rLevelPct : REAL;     (* 0 % at the empty mark, 100 % at the full mark (not clamped) *)
    xFault    : BOOL;     (* loop current < 3.6 mA (open wire, dead sensor) or > 21 mA (short) *)
END_VAR
VAR
    rNow  : REAL;
    xInit : BOOL;
END_VAR

rNow := UINT_TO_REAL(uiRaw) * GVL_Param.rVref / 1023.0 / GVL_Param.rShuntOhm * 1000.0;
IF NOT xInit THEN
    rmA := rNow;
    xInit := TRUE;
END_IF
rmA := rmA + (rNow - rmA) * GVL_Param.rFilterAlpha;
(* fault on the unfiltered value, so an open wire is seen in the same cycle *)
xFault := rNow < 3.6 OR rNow > 21.0;
rLevelPct := (rmA - GVL_Param.rEmpty_mA) / (GVL_Param.rFull_mA - GVL_Param.rEmpty_mA) * 100.0;
