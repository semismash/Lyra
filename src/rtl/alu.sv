import lyra::*;

module alu_pe #(
    parameter int IN_W = 8,
    parameter int DATA_W = 16,
    parameter int CONST = 0,
) (
    // input and clock
    input  logic    clk,
    input  logic    rst_n,
    // data interconnects
    input  DataBus  n_in,
    input  DataBus  e_in,
    input  DataBus  s_in,
    input  DataBus  w_in,
    output DataBus  n_out,
    output DataBus  e_out,
    output DataBus  s_out,
    output DataBus  w_out,
    // 
);

endmodule
