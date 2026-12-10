(* GVL_IO: physical inputs and outputs. Map in the I/O Mapping tabs of the GPIO and
   MCP3008 devices (README.md, step 4). Outputs drive active-high MOSFET modules: a Pi GPIO
   that is low, floating or reset leaves the pump and valve off. *)
{attribute 'qualified_only'}
VAR_GLOBAL
    xPumpOut    : BOOL;   (* GPIO17 -> MOSFET module channel 1 -> 12 V pump (through the SIS relay) *)
    xValveOut   : BOOL;   (* GPIO27 -> MOSFET module channel 2 -> 12 V normally closed drain valve *)
    xHighFloatOk: BOOL;   (* GPIO22 <- SIS relay contact 2: TRUE = level below the high float switch *)
    uiLevelRaw  : UINT;   (* MCP3008 channel 0: 4-20 mA loop across the shunt, 10-bit counts *)
END_VAR
