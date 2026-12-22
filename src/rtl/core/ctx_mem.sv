// flip-flop based context memory per PE, interacts with cluster logic too

module ctx_mem import lyra::*; #(
    parameter int CFG_W = MAX_CFG_W
)(
    // clock & reset
    input  logic                  clk,
    input  logic                  rst_n,
    // ports
    input  logic [SLOT_W - 1 : 0] slot_sel_re,  // read slot select (to PE)
    input  logic [SLOT_W - 1 : 0] slot_sel_wr,  // write slot select (from CU)
    input  logic                  slot_we,      // write enable for overwriting slot
    input  logic [CFG_W - 1 : 0]  cfg_wr,       // config to be written into memory
    output logic [CFG_W - 1 : 0]  cfg_sel       // selected config
);

    logic [CFG_W - 1 : 0] slots [N_SLOTS - 1 : 0];

    assign cfg_sel = slots[slot_sel_re];

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            slots <= '{default: '0}; // to be changed to default config later on
        end else begin
            if (slot_we) slots[slot_sel_wr] <= cfg_wr;
        end
    end

endmodule
