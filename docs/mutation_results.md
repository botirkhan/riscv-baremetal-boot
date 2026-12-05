# Mutation results (xsim)

**8/8 injected bugs caught.** A mutant is caught when the run does not reach the pass code or the UART transcript differs from `tests/expected_uart.txt`.

| Mutant | Where | Injected bug | Caught | First failure |
|---|---|---|---|---|
| `BUG_MEPC_NEXT` | RTL | exception saves mepc = PC+4 instead of the faulting PC | yes | FAIL: [FAIL] 05 ecall_trap: mcause/mepc wrong (got 0x0000000b) |
| `BUG_MRET_NO_MIE` | RTL | MRET does not restore mstatus.MIE from MPIE | yes | TIMEOUT: [FAIL] 08 mret_restores_mie: mstatus after mret (got 0x00001880) |
| `BUG_CSRRC_SET` | RTL | CSRRC/CSRRCI set bits instead of clearing them | yes | TIMEOUT: [FAIL] 03 csr_rw_rs_rc_imm: CSR op mismatch, bitmask (got 0x0000002c) |
| `BUG_IRQ_NO_SQUASH` | RTL | interrupted instruction still commits (runs twice after MRET) | yes | FAIL: [FAIL] 10 irq_during_reg_stress: hash differs from no-irq run (got 0x00112983) |
| `BUG_SB_LANE` | RTL | SB always writes byte lane 0 | yes | FAIL: line 1: expected 'boot: rv32i bare-metal firmware' got 'ÿ·ÿ¿ÿ·¿¿ÿ¿ÿ¿¿ÿÛ¿ÿ·¿¿¿¿·ÿ÷û¿ÿ¿ÿÿ·ûûÿ¿{?5?ÿ¿{?=??ÿ¿{?ï?ÿ¿{??ýýÿ··ÿ¿ÿ·û¿¿·ûÿÿÿÿÿ¿{=ÿýÿ¿{=ÿýÿ¿{=5ÿ¿{ |
| `BUG_UART_THRE` | RTL | UART LSR.THRE reads 1 while a byte is still shifting out | yes | PASS: line 1: expected 'boot: rv32i bare-metal firmware' got 'o 3 rmafmrioig6 t e+daa)b 5 t,tko082' |
| `BUG_FW_NO_BSS_CLEAR` | firmware | crt0 skips zeroing .bss | yes | FAIL: line 2: expected '[PASS] 01 bss_zero_data_init' got '[PASS] 1000125341 bss_zero_data_init' |
| `BUG_FW_TRAP_FRAME` | firmware | trap entry restores t1 from t0's stack slot | yes | FAIL: [FAIL] 10 irq_during_reg_stress: hash differs from no-irq run (got 0x346e6d1f) |
