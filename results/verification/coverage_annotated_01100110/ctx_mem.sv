//      // verilator_coverage annotation
        // flip-flop based context memory per PE, interacts with cluster logic too
        
        module ctx_mem import lyra::*; #(
            parameter int CFG_W = MAX_CFG_W
        )(
            // clock & reset
 142452     input  logic                  clk,
 000180     input  logic                  rst_n,
            // ports
 000009     input  logic [SLOT_W - 1 : 0] slot_sel_re,  // read slot select (to PE)
 000088     input  logic [SLOT_W - 1 : 0] slot_sel_wr,  // write slot select (from CU)
 000028     input  logic                  slot_we,      // write enable for overwriting slot
 000100     input  logic [CFG_W - 1 : 0]  cfg_wr,       // config to be written into memory
~000018     output logic [CFG_W - 1 : 0]  cfg_sel       // selected config
        );
        
~000017     logic [CFG_W - 1 : 0] slots [N_SLOTS - 1 : 0];
        
            assign cfg_sel = slots[slot_sel_re];
        
 142572     always_ff @(posedge clk or negedge rst_n) begin
 141888         if (!rst_n) begin
 000684             slots <= '{default: '0}; // to be changed to default config later on
 141888         end else begin
 141864             if (slot_we) slots[slot_sel_wr] <= cfg_wr;
                end
            end
        
        endmodule
        
