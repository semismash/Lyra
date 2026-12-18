// flip-flop based context memory per PE, interacts with cluster logic too

module ctx_mem import lyra::*; #(
    parameter CFG_W = MAX_CFG_W
)(
    input  logic [SLOT_W - 1 : 0] slot_sel_re,  // read slot select (to PE)
    input  logic [SLOT_W - 1 : 0] slot_sel_wr,  // write slot select (from CU)
    input  logic [CFG_W - 1 : 0]  cfg_wr,       // config to be written into memory
    output logic [CFG_W - 1 : 0]  cfg_sel       // selected config
);


endmodule
