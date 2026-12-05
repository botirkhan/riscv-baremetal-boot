# fpga/build.tcl - synth + place + route + bitstream for the Nexys A7-100T
#   vivado -mode batch -source fpga/build.tcl -tclargs <fw.hex> <out_dir>
set hex  [file normalize [lindex $argv 0]]
set out  [file normalize [lindex $argv 1]]
set root [file normalize [file dirname [info script]]/..]
file mkdir $out
foreach f {rtl/core/riscv_pkg.sv rtl/core/alu.sv rtl/core/branch_unit.sv
           rtl/core/control_unit.sv rtl/core/forwarding_unit.sv rtl/core/hazard_unit.sv
           rtl/core/imm_gen.sv rtl/core/pipe_reg.sv rtl/core/regfile.sv
           rtl/core/csr_unit.sv rtl/core/riscv_core.sv rtl/soc/ram_dp.sv
           rtl/soc/uart16550_tx.sv rtl/soc/soc_top.sv fpga/nexys_a7_top.sv} {
  read_verilog -sv $root/$f
}
read_xdc $root/fpga/nexys_a7.xdc
synth_design -top nexys_a7_top -part xc7a100tcsg324-1 -generic RAM_INIT=$hex
opt_design
place_design
phys_opt_design
route_design
report_utilization    -file $out/utilization.rpt
report_timing_summary -file $out/timing_summary.rpt -max_paths 5
report_timing -max_paths 1 -file $out/critical_path.rpt
write_bitstream -force $out/riscv_boot_nexys_a7.bit
