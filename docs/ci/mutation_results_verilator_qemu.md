# Mutation results (verilator)

**8/8 injected bugs caught.** A mutant is caught when the run does not reach the pass code or the UART transcript differs from `tests/expected_uart.txt`.

| Mutant | Where | Injected bug | Caught | First failure | QEMU |
|---|---|---|---|---|---|
| `BUG_MEPC_NEXT` | RTL | exception saves mepc = PC+4 instead of the faulting PC | yes | FAIL: [FAIL] 05 ecall_trap: mcause/mepc wrong (got 0x0000000b) | n/a (RTL) |
| `BUG_MRET_NO_MIE` | RTL | MRET does not restore mstatus.MIE from MPIE | yes | TIMEOUT: [FAIL] 08 mret_restores_mie: mstatus after mret (got 0x00001880) | n/a (RTL) |
| `BUG_CSRRC_SET` | RTL | CSRRC/CSRRCI set bits instead of clearing them | yes | TIMEOUT: [FAIL] 03 csr_rw_rs_rc_imm: CSR op mismatch, bitmask (got 0x0000002c) | n/a (RTL) |
| `BUG_IRQ_NO_SQUASH` | RTL | interrupted instruction still commits (runs twice after MRET) | yes | FAIL: [FAIL] 10 irq_during_reg_stress: hash differs from no-irq run (got 0xa1537bd7) | n/a (RTL) |
| `BUG_SB_LANE` | RTL | SB always writes byte lane 0 | yes | FAIL: line 1: expected 'boot: rv32i bare-metal firmware' got '??????????????????????????????????????????????w???????w?w?????w???ww???ww???????????????w?www????? | n/a (RTL) |
| `BUG_UART_THRE` | RTL | UART LSR.THRE reads 1 while a byte is still shifting out | yes | PASS: line 1: expected 'boot: rv32i bare-metal firmware' got 'o:via-t ra' | n/a (RTL) |
| `BUG_FW_NO_BSS_CLEAR` | firmware | crt0 skips zeroing .bss | yes | FAIL: [FAIL] 2778098491 bss_zero_data_init: bss not zero or data not initialised (got 0xffffffff) | not caught |
| `BUG_FW_TRAP_FRAME` | firmware | trap entry restores t1 from t0's stack slot | yes | FAIL: [FAIL] 10 irq_during_reg_stress: hash differs from no-irq run (got 0xe221fb1d) | caught |
