`timescale 1ns / 1ps
// -----------------------------------------------------------------------------
// pipe_reg.sv
// Generic synchronous pipeline barrier used between every pair of stages.
//   rst   : synchronous reset to all-zeros (an all-zero payload is a bubble)
//   ce    : global clock enable (single-step / slow-run on the FPGA)
//   flush : load a bubble (takes priority over stall)
//   stall : hold the current contents
// -----------------------------------------------------------------------------
module pipe_reg #(
  parameter int W = 32
) (
  input  logic         clk,
  input  logic         rst,
  input  logic         ce,
  input  logic         stall,
  input  logic         flush,
  input  logic [W-1:0] d,
  output logic [W-1:0] q
);

  always_ff @(posedge clk) begin
    if (rst)
      q <= '0;
    else if (ce) begin
      if (flush)
        q <= '0;
      else if (!stall)
        q <= d;
    end
  end

endmodule
