# Bare-Metal Boot Firmware for My RV32I Core

[![boot-regression](https://github.com/botirkhan/riscv-baremetal-boot/actions/workflows/ci.yml/badge.svg)](https://github.com/botirkhan/riscv-baremetal-boot/actions/workflows/ci.yml)
![C](https://img.shields.io/badge/firmware-C%20%2B%20RV32I%20assembly-blue)
![QEMU](https://img.shields.io/badge/QEMU-virt%20rv32-orange)
![FPGA](https://img.shields.io/badge/Artix--7-50%20MHz%20met-green)

Start-up code, a linker script, a machine-mode trap/interrupt handler and
UART + timer drivers for the
[5-stage pipelined RV32I core](https://github.com/botirkhan/riscv-pipelined-cpu)
I designed earlier. **One ELF boots both in QEMU's `virt` machine and on my
core**, and CI checks that the two UART transcripts match on every commit.

To make that possible I extended the core with **Zicsr and machine-mode
traps** (ECALL, EBREAK, illegal instruction, timer interrupt, MRET) and built
a small SoC whose memory map copies the parts of QEMU `virt` the firmware
uses.

## Results

All numbers come from `scripts/run_regression.py`
([Verilator + QEMU results from CI](docs/ci/test_results_verilator_qemu.md),
[local xsim results](docs/test_results.md)).

| What | Result |
|---|---|
| QEMU vs RTL core (CI, GCC image per seed) | **8/8 images boot with identical UART transcripts** (13 self-tests each, 104/104 pass) |
| RTL boot runs, CI (Verilator) | 8/8 pass: 1,131,028 cycles, 738,953 instructions, **213 traps (181 timer interrupts)**, 5,208 UART chars decoded from the tx pin, 0 framing errors |
| RTL boot runs, local (Vivado xsim, clang image) | 8/8 pass: 1,018,257 cycles, 716,812 instructions, 215 traps (183 interrupts), 0 framing errors |
| Image size (GCC 13 `-Os`, RV32I) | text 4,448 B + rodata 1,100 B + data 8 B = **5,556 B loaded**, bss 680 B, 1 KB stack, all in **8 KB RAM** |
| Mutation testing | **8/8 injected bugs caught** in CI and in xsim (6 RTL, 2 firmware) |
| GDB | CI attaches `gdb-multiarch` to QEMU's gdbstub, breaks at `main` and at the first trap (mcause 11, ECALL) |
| Artix-7 (Nexys A7-100T) build | **50 MHz met, WNS +5.477 ns** (~68.9 MHz possible); 4,263 LUTs (2,092 as distributed RAM), 1,059 FFs, 0 BRAM; bitstream builds. **Not yet run on the board.** |

Each seed rebuilds the firmware with a different UART divisor (4–12) and
timer period (300–900), and powers the RAM up full of a different garbage
pattern, so interrupts land at different points of the pipeline each run.

### Mutants

| Mutant | Where | Bug | Caught by |
|---|---|---|---|
| `BUG_MEPC_NEXT` | core | exception saves PC+4 in mepc | test 05 `ecall_trap` |
| `BUG_MRET_NO_MIE` | core | MRET does not restore MIE | test 08, then timer hang |
| `BUG_CSRRC_SET` | core | CSRRC sets instead of clears | test 03 `csr_rw_rs_rc_imm` |
| `BUG_IRQ_NO_SQUASH` | core | interrupted instruction still commits, runs twice | test 10 `irq_during_reg_stress` |
| `BUG_SB_LANE` | core | SB always writes lane 0 | UART register writes go wrong: garbled transcript |
| `BUG_UART_THRE` | SoC | LSR.THRE reads 1 while busy | dropped characters in the decoded transcript |
| `BUG_FW_NO_BSS_CLEAR` | crt0 | `.bss` not zeroed | test 01 on the RTL core. **QEMU misses it**: QEMU RAM starts zeroed, which is why the RTL bench fills RAM with garbage first |
| `BUG_FW_TRAP_FRAME` | trap entry | t1 restored from t0's slot | test 10 (on RTL and on QEMU) |

## How it boots

```
reset / QEMU -kernel  ->  0x8000_0000 _start (fw/src/start.S)
  la gp (norelax), la sp = __stack_top, mtvec = trap_entry, mie = 0, MIE = 0
  zero .bss  ->  call main  ->  platform_exit(failures) -> test finisher
trap_entry (fw/src/trap_entry.S)
  save ra, t0-t6, a0-a7 (80-byte frame) -> trap_handler(mcause, mepc, frame)
  -> csrw mepc, <return pc> -> restore -> mret
```

| Address | Device | On QEMU `virt` | On my SoC |
|---|---|---|---|
| `0x0010_0000` | test finisher (0x5555 pass) | sifive_test | `soc_top.sv` |
| `0x0200_4000` / `0x0200_BFF8` | mtimecmp / mtime | CLINT | `soc_top.sv` (mtime = 10 MHz on the FPGA, like QEMU) |
| `0x1000_0000` | 16550 UART | ns16550a | `uart16550_tx.sv` (TX subset, divisor latch, LSR) |
| `0x8000_0000` | RAM, reset PC | 128 MB | 8 KB `ram_dp.sv` (fetch + load/store ports) |

### Self-tests (`fw/src/main.c`)

01 `.bss` zero / `.data` init, 02 stack alignment + recursion, 03 CSRRW/RS/RC
and immediate forms, 04 mcycle/minstret/mtime advance, 05 ECALL, 06 EBREAK,
07 illegal instruction + unknown CSR (mcause and exact mepc), 08 MRET restores
MIE, 09 five timer interrupts, 10 register-stress loop (all 15 caller-saved
registers live) with timer interrupts firing must give the same hash as with
interrupts off, 11 byte/half loads and stores, 12 RAM march, 13 RV32I software
multiply/divide (`fw/src/libgcc_rv32i.c`, RISC-V divide-by-zero semantics) so
the image links with `-nostdlib` and no libgcc.

## Core changes (`rtl/core/csr_unit.sv`)

All CSR access and trap decisions happen in EX. When an instruction is in EX
every older instruction is already in MEM/WB and none of them can fault, so a
trap taken in EX is precise: the EX instruction is squashed, IF/ID and ID/EX
are flushed through the same path as a taken branch, and the PC goes to
`mtvec`. CSR reads return through the normal EX result, so forwarding needs no
change. Implemented: mstatus, misa, mie, mip, mtvec, mscratch, mepc, mcause,
mtval, mcycle(h), minstret(h), cycle/instret shadows, hart IDs. M-extension
encodings now trap instead of running as ADD.

## Run it

```powershell
# Windows: Vivado xsim + clang via zig (pip install ziglang)
.\run_sim.bat --seeds 8 --mutant-seeds 2
.\build_fpga.bat          # Nexys A7-100T bitstream in build\fpga_out
```

```bash
# Linux: what CI runs
sudo apt-get install gcc-riscv64-unknown-elf qemu-system-misc gdb-multiarch verilator
python3 scripts/run_regression.py --sim verilator --cc gcc --seeds 8 --mutant-seeds 2 --qemu --gdb
qemu-system-riscv32 -M virt -bios none -nographic -kernel build/runs/seed0/fw.elf
```

## Layout

```
fw/            start.S (crt0), trap_entry.S, stress.S, link.ld, C drivers + self-tests
rtl/core/      5-stage RV32I core + csr_unit.sv (Zicsr, M-mode traps)
rtl/soc/       soc_top.sv, ram_dp.sv, uart16550_tx.sv
tb/tb_soc.sv   boots an image, decodes the UART pin, cycle/char watchdogs
fpga/          Nexys A7 top (MMCM 50 MHz), XDC, build.tcl
scripts/       run_regression.py, elf2hex.py
docs/ reports/ generated results, Vivado reports
```

## Not done yet

- Running the bitstream on a physical Nexys A7 and capturing the UART output.
- RX side of the UART, vectored `mtvec`, external interrupts.

MIT licensed.
