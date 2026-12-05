`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// nexys_a7_top.sv - the boot SoC on a Digilent Nexys A7-100T (Artix-7)
//
// 100 MHz board clock -> MMCM -> 50 MHz core clock.
// UART: PRESCALE 54 x divisor 8 (the firmware's UART_DIV) = 432 clocks/bit
//       = 115,741 baud at 50 MHz (+0.47 % vs 115,200), out on the USB-UART.
// CLINT: mtime ticks every 5 clocks = 10 MHz, the same timebase as QEMU virt.
// LED0 = test finisher wrote PASS, LED1 = FAIL, LED2 = UART busy, LED3 = alive
// -----------------------------------------------------------------------------
module nexys_a7_top #(
  parameter string RAM_INIT = "fw.hex"
) (
  input  logic       CLK100MHZ,
  input  logic       CPU_RESETN,
  output logic       UART_RXD_OUT,
  output logic [3:0] LED
);

  logic clk_fb, clk50_unbuf, clk50, locked;

  MMCME2_BASE #(
    .CLKIN1_PERIOD   (10.0),
    .CLKFBOUT_MULT_F (10.0),     // VCO 1000 MHz
    .CLKOUT0_DIVIDE_F(20.0),     // 50 MHz
    .DIVCLK_DIVIDE   (1)
  ) u_mmcm (
    .CLKIN1   (CLK100MHZ),
    .CLKFBIN  (clk_fb),
    .CLKFBOUT (clk_fb),
    .CLKOUT0  (clk50_unbuf),
    .LOCKED   (locked),
    .PWRDWN   (1'b0),
    .RST      (1'b0),
    .CLKOUT0B (), .CLKOUT1 (), .CLKOUT1B (), .CLKOUT2 (), .CLKOUT2B (),
    .CLKOUT3  (), .CLKOUT3B (), .CLKOUT4 (), .CLKOUT5 (), .CLKOUT6 (),
    .CLKFBOUTB()
  );
  BUFG u_bufg (.I(clk50_unbuf), .O(clk50));

  // reset: async assert, sync release
  logic [3:0] rst_sync;
  always_ff @(posedge clk50 or negedge locked) begin
    if (!locked) rst_sync <= '1;
    else         rst_sync <= {rst_sync[2:0], ~CPU_RESETN};
  end
  logic rst;
  assign rst = rst_sync[3];

  logic        finish_valid, uart_tx_start;
  logic [31:0] finish_code, dbg_pc;
  logic [31:0] cnt_cycles, cnt_instret, cnt_stalls, cnt_flushes, cnt_traps, cnt_irqs;

  soc_top #(
    .RAM_WORDS     (2048),
    .RAM_INIT      (RAM_INIT),
    .UART_PRESCALE (54),
    .PRESCALE_T    (5)
  ) u_soc (
    .clk (clk50), .rst, .uart_tx (UART_RXD_OUT),
    .finish_valid, .finish_code, .uart_tx_start, .dbg_pc,
    .cnt_cycles, .cnt_instret, .cnt_stalls, .cnt_flushes, .cnt_traps, .cnt_irqs
  );

  logic [24:0] hb;
  always_ff @(posedge clk50) hb <= hb + 25'd1;

  assign LED[0] = finish_valid && finish_code == 32'h5555;
  assign LED[1] = finish_valid && finish_code != 32'h5555;
  assign LED[2] = !UART_RXD_OUT;
  assign LED[3] = hb[24];

endmodule
