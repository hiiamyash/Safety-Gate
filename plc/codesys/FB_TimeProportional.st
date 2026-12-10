(* Time-proportioning output: ON for uiDutyPct % of every tPeriod. Drives the pump through a
   MOSFET module, so pump_speed works with a plain GPIO and no PWM driver. *)
FUNCTION_BLOCK FB_TimeProportional
VAR_INPUT
    xEnable   : BOOL;
    uiDutyPct : UINT;          (* 0..100; higher values count as 100 *)
    tPeriod   : TIME := T#1S;
END_VAR
VAR_OUTPUT
    xOut : BOOL;
END_VAR
VAR
    tStart   : TIME;
    udElapsed: UDINT;
    udOn     : UDINT;
END_VAR

IF NOT xEnable OR uiDutyPct = 0 THEN
    xOut := FALSE;
    tStart := TIME();
    RETURN;
END_IF
udElapsed := TIME_TO_UDINT(TIME() - tStart);
IF udElapsed >= TIME_TO_UDINT(tPeriod) THEN
    tStart := TIME();
    udElapsed := 0;
END_IF
udOn := TIME_TO_UDINT(tPeriod) * UINT_TO_UDINT(MIN(uiDutyPct, 100)) / 100;
xOut := udElapsed < udOn;
