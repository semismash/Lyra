module pe_array import lyra::*; #(
    parameter int R = ROWS,
    parameter int C = COLS,
    parameter int OUT_SEL_W = (R * C > 1) ? $clog2(R * C) : 1,
    parameter logic [R*C-1:0] GRID_MAC = '1
)(
    // clk, reset, and enable
    input  logic                    clk,
    input  logic                    rst_n,
    input  logic                    run_en,
    // config
    input  logic                    cfg_en,
    input  logic                    cfg_in,
    output logic                    cfg_out,
    // data
    input  InputBus                 sample_in,      // samples to PEs
    output OutputBus                result_out,     // output PE, saturated to OUTPUT WIDTH
    output DataBus                  result_full     // full output (saturated to DATA WIDTH)
);

    localparam OutputBus OUT_MAX = OutputBus'({1'b0, {(OUT_W - 1){1'b1}}});
    localparam OutputBus OUT_MIN = OutputBus'({1'b1, {(OUT_W - 1){1'b0}}});

    DataBus pe_out  [R][C];
    DataBus pe_flat [R*C];   // row-major flat copy of pe_out (idx = r * C + c) for the output mux

    // Serial path: cfg_in -> out_sel register -> PE 0 -> PE 1 -> ... -> PE R*C-1 -> cfg_out (PEs in row-major order).
    // Bits are shifted MSB-first, so the first bits sent end up in the LAST PE. Stream order: last PE config first, PE 0 config next to last, out_sel last.
    // Chain length = OUT_SEL_W + sum of the PE config widths (17 per ALU, 20 per MAC).
    logic                 chain [R*C+1];   // chain[i] feeds PE i; chain[R*C] is cfg_out
    logic [OUT_SEL_W-1:0] out_sel;         // which PE drives result_out / result_full
    logic                 pe_run_en;

    assign pe_run_en = run_en & ~cfg_en;   // never let PE registers update while the config is shifting

    cfg_shift #(.W(OUT_SEL_W)) u_out_sel (
        .clk     (clk),
        .rst_n   (rst_n),
        .cfg_en  (cfg_en),
        .cfg_in  (cfg_in),
        .cfg_out (chain[0]),
        .cfg     (out_sel)
    );

    assign cfg_out = chain[R*C];

    genvar r, c;
    generate
        for (r = 0 ; r < R ; r = r + 1) begin : gen_row
            for (c = 0 ; c < C ; c = c + 1) begin : gen_col
                localparam int IDX = r * C + c;

                // local neighbors (wires)
                DataBus n_wire, e_wire, s_wire, w_wire;
                InputBus samp_wire;

                if (r == 0)     begin : gen_n_edge assign n_wire = '0; end else begin : gen_n_pe assign n_wire = pe_out[r-1][c]; end // NORTH
                if (r == R - 1) begin : gen_s_edge assign s_wire = '0; end else begin : gen_s_pe assign s_wire = pe_out[r+1][c]; end // SOUTH
                if (c == 0)     begin : gen_w_edge assign w_wire = '0; end else begin : gen_w_pe assign w_wire = pe_out[r][c-1]; end // WEST
                if (c == C - 1) begin : gen_e_edge assign e_wire = '0; end else begin : gen_e_pe assign e_wire = pe_out[r][c+1]; end // EAST

                if (SAMPLE_PES == SAMPLE_ALL || r == 0 || r == R-1 || c == 0 || c == C-1) begin : gen_samp_on
                    assign samp_wire = sample_in;
                end else begin : gen_samp_off
                    assign samp_wire = '0;
                end

                assign pe_flat[IDX] = pe_out[r][c];

                // generate PEs
                if (PEType'(GRID_MAC[IDX]) == PE_ALU) begin : gen_alu
                    logic [ALU_CFG_W-1:0] cfg_bits;
                    cfg_shift #(.W(ALU_CFG_W)) u_cfg (
                        .clk     (clk),
                        .rst_n   (rst_n),
                        .cfg_en  (cfg_en),
                        .cfg_in  (chain[IDX]),
                        .cfg_out (chain[IDX+1]),
                        .cfg     (cfg_bits)
                    );
                    alu_pe u_pe (
                        .clk       (clk),
                        .rst_n     (rst_n),
                        .run_en    (pe_run_en),
                        .cfg       (ALUCfg'(cfg_bits)), 
                        .sample_in (samp_wire),
                        .n_in      (n_wire),
                        .e_in      (e_wire),
                        .s_in      (s_wire),
                        .w_in      (w_wire),
                        .out       (pe_out[r][c])
                    );
                end else begin : gen_mac
                    logic [MAC_CFG_W-1:0] cfg_bits;
                    cfg_shift #(.W(MAC_CFG_W)) u_cfg (
                        .clk     (clk),
                        .rst_n   (rst_n),
                        .cfg_en  (cfg_en),
                        .cfg_in  (chain[IDX]),
                        .cfg_out (chain[IDX+1]),
                        .cfg     (cfg_bits)
                    );
                    mac_pe u_pe (
                        .clk       (clk),
                        .rst_n     (rst_n),
                        .run_en    (pe_run_en),
                        .cfg       (MACCfg'(cfg_bits)),
                        .sample_in (samp_wire),
                        .n_in      (n_wire),
                        .e_in      (e_wire),
                        .s_in      (s_wire),
                        .w_in      (w_wire),
                        .out       (pe_out[r][c])
                    );
                end
            end
        end
    endgenerate

    // - the mux selects from the flat PE array with the config-loaded out_sel (out of range gives 0)
    logic fits;

    always_comb begin
        result_full = '0;
        if (int'(out_sel) < R * C) result_full = pe_flat[out_sel];

        // Saturate DataBus (16/32-bit) down to OutputBus (8-bit)
        fits = (&result_full[DATA_W-1 : OUT_W-1]) | ~(|result_full[DATA_W-1 : OUT_W-1]);
        if (fits)                    result_out = OutputBus'(result_full[OUT_W-1:0]);
        else if (result_full[DATA_W-1]) result_out = OUT_MIN;
        else                         result_out = OUT_MAX;
    end

endmodule