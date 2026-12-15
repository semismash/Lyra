// cfg_shift - serial config register. One of these sits next to each PE (and one holds out_sel).
// While cfg_en is high the register shifts one bit per clock, MSB-first: the first bit shifted in
// ends up at the MSB (matches the packed config structs). While cfg_en is low it holds, which is
// what "locks in" the config for a run. Resets to 0, so an unconfigured PE outputs 0.
module cfg_shift #(
    parameter int W = 8
)(
    input  logic         clk,
    input  logic         rst_n,
    input  logic         cfg_en,    // shift enable
    input  logic         cfg_in,    // serial in
    output logic         cfg_out,   // serial out, goes to the next register in the chain
    output logic [W-1:0] cfg        // parallel config for the PE
);

    logic [W-1:0] sr;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n)      sr <= '0;
        else if (cfg_en) sr <= W'({sr, cfg_in});   // shift left, new bit enters at the LSB
    end

    assign cfg     = sr;
    assign cfg_out = sr[W-1];

endmodule
