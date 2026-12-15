// MAC PE
module mac_pe import lyra::*;(
    // clk, reset, and enable
    input  logic    clk,
    input  logic    rst_n,
    input  logic    run_en,
    // config and data interconnects
    input  MACCfg   cfg,
    input  InputBus sample_in,
    input  DataBus  n_in, e_in, s_in, w_in,
    output DataBus  out
);

endmodule
