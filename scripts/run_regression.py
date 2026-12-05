#!/usr/bin/env python3
"""run_regression.py - build the firmware, boot it on the RTL core (xsim or
Verilator) and optionally on QEMU, compare UART transcripts, run mutants.

Every seed rebuilds the firmware with a different UART divisor and timer
period and powers the RAM up with a different garbage pattern, so the boot
code, the trap path and the UART driver see different timing each run.

Examples
  python scripts/run_regression.py --sim xsim --cc zig --seeds 8
  python scripts/run_regression.py --sim verilator --cc gcc --seeds 8 --qemu --gdb
Outputs: docs/test_results.md, docs/mutation_results.md,
         reports/regression.json, reports/junit.xml
"""
import argparse
import functools
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

print = functools.partial(print, flush=True)  # noqa: A001 - live logs

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
VIVADO_BIN = Path(os.environ.get("VIVADO_BIN", r"C:\AMDDesignTools\2026.1\Vivado\bin"))

RTL = ["rtl/core/riscv_pkg.sv", "rtl/core/alu.sv", "rtl/core/branch_unit.sv",
       "rtl/core/control_unit.sv", "rtl/core/forwarding_unit.sv",
       "rtl/core/hazard_unit.sv", "rtl/core/imm_gen.sv", "rtl/core/pipe_reg.sv",
       "rtl/core/regfile.sv", "rtl/core/csr_unit.sv", "rtl/core/riscv_core.sv",
       "rtl/soc/ram_dp.sv", "rtl/soc/uart16550_tx.sv", "rtl/soc/soc_top.sv",
       "tb/tb_soc.sv"]
FW_SRC = ["fw/src/start.S", "fw/src/trap_entry.S", "fw/src/stress.S",
          "fw/src/main.c", "fw/src/trap.c", "fw/src/uart.c", "fw/src/clint.c",
          "fw/src/kprintf.c", "fw/src/libgcc_rv32i.c"]

RTL_MUTANTS = {
    "BUG_MEPC_NEXT":     "exception saves mepc = PC+4 instead of the faulting PC",
    "BUG_MRET_NO_MIE":   "MRET does not restore mstatus.MIE from MPIE",
    "BUG_CSRRC_SET":     "CSRRC/CSRRCI set bits instead of clearing them",
    "BUG_IRQ_NO_SQUASH": "interrupted instruction still commits (runs twice after MRET)",
    "BUG_SB_LANE":       "SB always writes byte lane 0",
    "BUG_UART_THRE":     "UART LSR.THRE reads 1 while a byte is still shifting out",
}
FW_MUTANTS = {
    "BUG_FW_NO_BSS_CLEAR": "crt0 skips zeroing .bss",
    "BUG_FW_TRAP_FRAME":   "trap entry restores t1 from t0's stack slot",
}

DEFAULT_CFG = {"uart_div": 8, "tick": 400}   # the canonical image


def run(cmd, cwd=None, timeout=900, env=None):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       text=True, timeout=timeout, env=env)
    return p.returncode, p.stdout


# ----------------------------------------------------------------- firmware
def build_fw(cc, out_dir, uart_div, tick, defines=()):
    out_dir.mkdir(parents=True, exist_ok=True)
    elf = out_dir / "fw.elf"
    flags = ["-Os", "-ffreestanding", "-nostdlib", "-fno-pic", "-mcmodel=medany",
             "-Wall", "-Wextra", "-g", f"-I{ROOT / 'fw/include'}",
             "-T", str(ROOT / "fw/link.ld"), "-Wl,--gc-sections",
             f"-DUART_DIV={uart_div}", f"-DTICK={tick}"] + [f"-D{d}" for d in defines]
    if cc == "gcc":
        cmd = ["riscv64-unknown-elf-gcc", "-march=rv32i_zicsr", "-mabi=ilp32"]
    else:   # clang through `python -m ziglang cc` (pip install ziglang)
        cmd = [sys.executable, "-m", "ziglang", "cc", "-target", "riscv32-freestanding-none",
               "-mcpu=generic_rv32+zicsr"]
    rc, out = run(cmd + flags + ["-o", str(elf)] + [str(ROOT / s) for s in FW_SRC])
    if rc:
        sys.exit(f"firmware build failed:\n{out}")
    hexf = out_dir / "fw.hex"
    rc, out = run([sys.executable, str(ROOT / "scripts/elf2hex.py"), str(elf), str(hexf),
                   "--json", str(out_dir / "sizes.json")])
    if rc:
        sys.exit(f"elf2hex failed:\n{out}")
    return elf, hexf, json.load(open(out_dir / "sizes.json"))


# ----------------------------------------------------------------- simulators
def build_sim(sim, defines=()):
    tag = "_".join(defines) or "clean"
    wd = BUILD / f"{sim}_{tag}"
    if wd.exists():
        shutil.rmtree(wd)
    wd.mkdir(parents=True)
    srcs = [str(ROOT / f) for f in RTL]
    if sim == "xsim":
        dflags = sum((["-d", d] for d in defines), [])
        rc, out = run([str(VIVADO_BIN / "xvlog.bat"), "-sv"] + dflags + srcs, cwd=wd)
        if rc:
            sys.exit(f"xvlog failed:\n{out}")
        rc, out = run([str(VIVADO_BIN / "xelab.bat"), "tb_soc", "-s", "snap",
                       "-timescale", "1ns/1ps"], cwd=wd)
        if rc:
            sys.exit(f"xelab failed:\n{out}")
    else:
        dflags = [f"-D{d}" for d in defines]
        rc, out = run(["verilator", "--binary", "--timing", "-j", "0", "-O2",
                       "-Wno-fatal", "-Wno-lint", "-Wno-style", "--top-module", "tb_soc",
                       "-Mdir", str(wd / "obj_dir")] + dflags + srcs, cwd=wd, timeout=1800)
        if rc:
            sys.exit(f"verilator failed:\n{out}")
    return wd


def run_sim(sim, wd, hexf, uart_div, fill, run_dir, maxcyc):
    run_dir.mkdir(parents=True, exist_ok=True)
    log = run_dir / "uart_rtl.log"
    plus = {"HEX": hexf.as_posix(), "FILL": fill, "UART_DIV": uart_div,
            "MAXCYC": maxcyc, "UART_LOG": log.as_posix()}
    t0 = time.time()
    if sim == "xsim":
        # xsim.bat splits arguments on '=' and ',', so pass them in a file
        opts = run_dir / "opts.txt"
        opts.write_text("-R\n" + "".join(f"-testplusarg {k}={v}\n" for k, v in plus.items()))
        rc, out = run([str(VIVADO_BIN / "xsim.bat"), "snap", "-f", str(opts)], cwd=wd,
                      timeout=1800)
    else:
        rc, out = run([str(wd / "obj_dir" / "Vtb_soc")] + [f"+{k}={v}" for k, v in plus.items()],
                      cwd=run_dir, timeout=1800)
    wall = time.time() - t0
    (run_dir / "sim.log").write_text(out[-200_000:])
    m = re.search(r"TBSTAT (.*)", out)
    stat = {"status": "NO_TBSTAT"}
    if m:
        for kv in m.group(1).split():
            k, v = kv.split("=", 1)
            stat[k] = v if k in ("status", "code") else int(v)
    stat["wall_s"] = round(wall, 2)
    uart = log.read_text(errors="replace") if log.exists() else ""
    return stat, uart


def run_qemu(elf, run_dir):
    run_dir.mkdir(parents=True, exist_ok=True)
    try:
        p = subprocess.run(["qemu-system-riscv32", "-machine", "virt", "-bios", "none",
                            "-kernel", str(elf), "-nographic", "-no-reboot"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=60)
        out, rc = p.stdout.decode(errors="replace"), p.returncode
    except subprocess.TimeoutExpired as e:
        out, rc = (e.stdout or b"").decode(errors="replace"), "TIMEOUT"
    (run_dir / "uart_qemu.log").write_text(out)
    return rc, out


def run_gdb(elf, run_dir):
    """Boot under QEMU's gdbstub, stop at main and at the first trap."""
    run_dir.mkdir(parents=True, exist_ok=True)
    q = subprocess.Popen(["qemu-system-riscv32", "-machine", "virt", "-bios", "none",
                          "-kernel", str(elf), "-nographic", "-no-reboot", "-S",
                          "-gdb", "tcp::1234"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    script = run_dir / "smoke.gdb"
    script.write_text("\n".join([
        "set pagination off", "set confirm off",
        "target remote :1234",
        "printf \"RESET_PC=0x%08x\\n\", $pc",
        "break main", "continue",
        "printf \"AT_MAIN pc=0x%08x sp=0x%08x\\n\", $pc, $sp",
        "stepi 4",
        "break trap_handler", "continue",
        "printf \"AT_TRAP mcause=0x%x mepc=0x%08x\\n\", $a0, $a1",
        "bt 2",
        "kill", "quit"]) + "\n")
    rc, out = run(["gdb-multiarch", "-batch", "-x", str(script), str(elf)], timeout=120)
    q.kill()
    (run_dir / "gdb.log").write_text(out)
    m_reset = re.search(r"RESET_PC=0x([0-9a-f]+)", out)
    m_main = re.search(r"AT_MAIN pc=0x([0-9a-f]+) sp=0x([0-9a-f]+)", out)
    m_trap = re.search(r"AT_TRAP mcause=0x([0-9a-f]+) mepc=0x([0-9a-f]+)", out)
    ok = bool(m_main and m_trap and int(m_trap.group(1), 16) == 11)
    return {"ok": ok, "reset_pc": m_reset and "0x" + m_reset.group(1),
            "main_pc": m_main and "0x" + m_main.group(1),
            "first_trap_mcause": m_trap and int(m_trap.group(1), 16),
            "first_trap_mepc": m_trap and "0x" + m_trap.group(2)}


# ----------------------------------------------------------------- checking
def normalize(text):
    lines = []
    for ln in text.replace("\r", "").split("\n"):
        ln = ln.rstrip()
        if not ln or ln.startswith("info:"):
            continue
        lines.append(ln)
    return lines


def compare(lines, expected):
    """Return (#expected lines matched, first mismatch or None)."""
    good = 0
    for i, exp in enumerate(expected):
        got = lines[i] if i < len(lines) else "<missing>"
        if got != exp:
            return good, f"line {i + 1}: expected '{exp}' got '{got}'"
        good += 1
    if len(lines) > len(expected):
        return good, f"extra line: '{lines[len(expected)]}'"
    return good, None


def info_lines(text):
    return [ln.strip() for ln in text.replace("\r", "").split("\n") if ln.startswith("info:")]


def seed_cfg(seed):
    if seed == 0:
        return dict(DEFAULT_CFG)
    r = random.Random(seed * 7919)
    return {"uart_div": r.randint(4, 12), "tick": r.randrange(300, 901, 20)}


# ----------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", choices=["xsim", "verilator"], default="xsim")
    ap.add_argument("--cc", choices=["zig", "gcc"], default="zig")
    ap.add_argument("--seeds", type=int, default=8, help="seed 0 = canonical image")
    ap.add_argument("--mutant-seeds", type=int, default=2)
    ap.add_argument("--maxcyc", type=int, default=3_000_000)
    ap.add_argument("--qemu", action="store_true", help="also boot every image in QEMU")
    ap.add_argument("--gdb", action="store_true", help="GDB smoke test via QEMU gdbstub")
    ap.add_argument("--no-mutants", action="store_true")
    a = ap.parse_args()

    expected = normalize((ROOT / "tests/expected_uart.txt").read_text())
    BUILD.mkdir(exist_ok=True)
    (ROOT / "docs").mkdir(exist_ok=True)
    (ROOT / "reports").mkdir(exist_ok=True)
    t_start = time.time()

    print(f"== build clean RTL ({a.sim})")
    wd_clean = build_sim(a.sim)

    runs = []
    for seed in range(a.seeds):
        cfg = seed_cfg(seed)
        rd = BUILD / "runs" / f"seed{seed}"
        elf, hexf, sizes = build_fw(a.cc, rd, cfg["uart_div"], cfg["tick"])
        fill = seed + 1
        stat, uart = run_sim(a.sim, wd_clean, hexf, cfg["uart_div"], fill, rd, a.maxcyc)
        lines = normalize(uart)
        good, err = compare(lines, expected)
        tests_passed = sum(1 for ln in lines if ln.startswith("[PASS]"))
        ok = stat.get("status") == "PASS" and err is None and stat.get("frame_err", 1) == 0
        r = {"seed": seed, **cfg, "fill": fill, "sizes": sizes, "rtl": stat,
             "rtl_lines_ok": good, "rtl_err": err, "fw_tests_passed": tests_passed,
             "rtl_info": info_lines(uart), "ok": ok}
        if a.qemu:
            qrc, qout = run_qemu(elf, rd)
            qgood, qerr = compare(normalize(qout), expected)
            r.update({"qemu_rc": qrc, "qemu_lines_ok": qgood, "qemu_err": qerr,
                      "qemu_info": info_lines(qout),
                      "transcripts_identical": normalize(qout) == lines})
            r["ok"] = r["ok"] and qrc == 0 and qerr is None and r["transcripts_identical"]
        runs.append(r)
        print(f"seed {seed}: div={cfg['uart_div']:2d} tick={cfg['tick']} "
              f"rtl={stat.get('status')} cycles={stat.get('cycles')} "
              f"instret={stat.get('instret')} irqs={stat.get('irqs')} "
              f"lines={good}/{len(expected)}"
              + (f" qemu_rc={r['qemu_rc']} same={r['transcripts_identical']}" if a.qemu else "")
              + ("" if r["ok"] else f"  FAIL {err or r.get('qemu_err')}"))

    gdb = run_gdb(BUILD / "runs/seed0/fw.elf", BUILD / "gdb") if a.gdb else None
    if gdb:
        print(f"gdb smoke: {gdb}")

    mutants = []
    if not a.no_mutants:
        for name, desc in list(RTL_MUTANTS.items()) + list(FW_MUTANTS.items()):
            is_rtl = name in RTL_MUTANTS
            wd = build_sim(a.sim, [name]) if is_rtl else wd_clean
            caught_by, detail = None, ""
            qemu_caught = None
            for seed in range(a.mutant_seeds):
                cfg = seed_cfg(seed)
                rd = BUILD / "mutants" / name / f"seed{seed}"
                elf, hexf, _ = build_fw(a.cc, rd, cfg["uart_div"], cfg["tick"],
                                        () if is_rtl else (name,))
                stat, uart = run_sim(a.sim, wd, hexf, cfg["uart_div"], seed + 1, rd,
                                     a.maxcyc)
                good, err = compare(normalize(uart), expected)
                failed = stat.get("status") != "PASS" or err is not None
                if a.qemu and not is_rtl and qemu_caught is None:
                    qrc, qout = run_qemu(elf, rd)
                    qemu_caught = qrc != 0 or compare(normalize(qout), expected)[1] is not None
                if failed:
                    fails = [ln for ln in normalize(uart) if ln.startswith(("[FAIL]", "FATAL"))]
                    caught_by = seed
                    detail = f"{stat.get('status')}: " + (fails[0] if fails else (err or ""))
                    break
            mutants.append({"name": name, "kind": "RTL" if is_rtl else "firmware",
                            "desc": desc, "caught": caught_by is not None,
                            "seed": caught_by,
                            "detail": "".join(c if 32 <= ord(c) < 127 else "?" for c in detail[:160]),
                            "qemu_caught": qemu_caught})
            print(f"mutant {name}: {'CAUGHT' if caught_by is not None else 'MISSED'} {detail[:120]}"
                  + (f" | qemu caught={qemu_caught}" if qemu_caught is not None else ""))

    elapsed = round(time.time() - t_start, 1)
    summary = write_reports(a, runs, mutants, gdb, expected, elapsed)
    ok = (all(r["ok"] for r in runs) and all(m["caught"] for m in mutants)
          and (gdb is None or gdb["ok"]))
    print(f"== {'PASS' if ok else 'FAIL'}  runs {summary['runs_passed']}/{len(runs)}  "
          f"mutants {summary['mutants_caught']}/{len(mutants)}  ({elapsed} s)")
    sys.exit(0 if ok else 1)


def write_reports(a, runs, mutants, gdb, expected, elapsed):
    cyc = [r["rtl"].get("cycles", 0) for r in runs]
    ins = [r["rtl"].get("instret", 0) for r in runs]
    summary = {
        "sim": a.sim, "cc": a.cc, "seeds": len(runs),
        "runs_passed": sum(r["ok"] for r in runs),
        "fw_tests_total": sum(r["fw_tests_passed"] for r in runs),
        "fw_tests_per_run": len([e for e in expected if e.startswith("[PASS]")]),
        "uart_lines_checked": sum(r["rtl_lines_ok"] + r.get("qemu_lines_ok", 0) for r in runs),
        "total_cycles": sum(cyc), "total_instret": sum(ins),
        "total_traps": sum(r["rtl"].get("traps", 0) for r in runs),
        "total_irqs": sum(r["rtl"].get("irqs", 0) for r in runs),
        "total_chars": sum(r["rtl"].get("chars", 0) for r in runs),
        "frame_errors": sum(r["rtl"].get("frame_err", 0) for r in runs),
        "qemu": a.qemu,
        "qemu_identical": sum(bool(r.get("transcripts_identical")) for r in runs) if a.qemu else None,
        "mutants_caught": sum(m["caught"] for m in mutants), "mutants_total": len(mutants),
        "gdb": gdb, "image_sizes": runs[0]["sizes"], "elapsed_s": elapsed,
    }
    json.dump({"summary": summary, "runs": runs, "mutants": mutants},
              open(ROOT / "reports/regression.json", "w"), indent=2)

    sz = runs[0]["sizes"]
    L = [f"# Test results ({a.sim}, firmware built with {'GCC' if a.cc == 'gcc' else 'clang (zig cc)'})",
         "", f"Generated by `scripts/run_regression.py` in {elapsed} s.", "",
         f"- Runs passed: **{summary['runs_passed']}/{len(runs)}**"
         f" ({summary['fw_tests_per_run']} firmware self-tests each, "
         f"{summary['fw_tests_total']} passed in total)",
         f"- RTL: {summary['total_cycles']:,} cycles, {summary['total_instret']:,} instructions retired, "
         f"{summary['total_traps']:,} traps ({summary['total_irqs']:,} timer interrupts), "
         f"{summary['total_chars']:,} UART characters decoded from the tx pin, "
         f"{summary['frame_errors']} framing errors",
         f"- Image (seed 0): text {sz['text']} B, rodata {sz['rodata']} B, data {sz['data']} B, "
         f"bss {sz['bss']} B; loaded image {sz['image_bytes']} B of {sz['ram_bytes']} B RAM"]
    if a.qemu:
        L.append(f"- QEMU `virt`: identical UART transcript (info lines excluded) on "
                 f"**{summary['qemu_identical']}/{len(runs)}** images")
    if gdb:
        L.append(f"- GDB smoke test via QEMU gdbstub: {'PASS' if gdb['ok'] else 'FAIL'} "
                 f"(reset PC {gdb['reset_pc']}, break at main {gdb['main_pc']}, first trap "
                 f"mcause {gdb['first_trap_mcause']} at mepc {gdb['first_trap_mepc']})")
    L += ["", "| Seed | UART div | Tick | RAM fill | Status | Cycles | Instret | CPI | Traps | IRQs | UART chars |"
          + (" QEMU |" if a.qemu else ""),
          "|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|" + ("---|" if a.qemu else "")]
    for r in runs:
        s = r["rtl"]
        cpi = s.get("cycles", 0) / max(1, s.get("instret", 1))
        L.append(f"| {r['seed']} | {r['uart_div']} | {r['tick']} | {r['fill']} | "
                 f"{'PASS' if r['ok'] else 'FAIL'} | {s.get('cycles', 0):,} | {s.get('instret', 0):,} | "
                 f"{cpi:.2f} | {s.get('traps', 0)} | {s.get('irqs', 0)} | {s.get('chars', 0)} |"
                 + ((" same |" if r.get("transcripts_identical") else " DIFF |") if a.qemu else ""))
    L += ["", "Seed 0 info lines (RTL):", ""] + [f"    {x}" for x in runs[0]["rtl_info"]]
    if a.qemu:
        L += ["", "Seed 0 info lines (QEMU):", ""] + [f"    {x}" for x in runs[0].get("qemu_info", [])]
    (ROOT / "docs/test_results.md").write_text("\n".join(L) + "\n")

    M = [f"# Mutation results ({a.sim})", "",
         f"**{summary['mutants_caught']}/{len(mutants)} injected bugs caught.** "
         "A mutant is caught when the run does not reach the pass code or the UART "
         "transcript differs from `tests/expected_uart.txt`.", "",
         "| Mutant | Where | Injected bug | Caught | First failure |"
         + (" QEMU |" if a.qemu else ""),
         "|---|---|---|---|---|" + ("---|" if a.qemu else "")]
    for m in mutants:
        q = ""
        if a.qemu:
            q = " n/a (RTL) |" if m["qemu_caught"] is None else (" caught |" if m["qemu_caught"] else " not caught |")
        M.append(f"| `{m['name']}` | {m['kind']} | {m['desc']} | "
                 f"{'yes' if m['caught'] else '**NO**'} | {m['detail'].replace('|', '/')} |" + q)
    (ROOT / "docs/mutation_results.md").write_text("\n".join(M) + "\n")

    cases = []
    for r in runs:
        msg = "" if r["ok"] else f'<failure message="{(r["rtl_err"] or r.get("qemu_err") or r["rtl"].get("status"))}"/>'
        cases.append(f'  <testcase classname="boot" name="seed{r["seed"]}">{msg}</testcase>')
    for m in mutants:
        msg = "" if m["caught"] else '<failure message="mutant not detected"/>'
        cases.append(f'  <testcase classname="mutation" name="{m["name"]}">{msg}</testcase>')
    if gdb:
        cases.append('  <testcase classname="gdb" name="smoke">'
                     + ("" if gdb["ok"] else '<failure message="gdb smoke failed"/>') + "</testcase>")
    nfail = sum("<failure" in c for c in cases)
    (ROOT / "reports/junit.xml").write_text(
        f'<?xml version="1.0"?>\n<testsuite name="riscv-baremetal-boot" tests="{len(cases)}" '
        f'failures="{nfail}">\n' + "\n".join(cases) + "\n</testsuite>\n")
    return summary


if __name__ == "__main__":
    main()
