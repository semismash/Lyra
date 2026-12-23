//      // verilator_coverage annotation
        // PE cluster: the PE grid with a context memory and a select register per PE, the config write
        // decode, the switch decode and the output select. Derived from array.sv (module pe_array).
        // The cluster has no control logic of its own: the CU decides when to write, switch and select.
        
        module cluster import lyra::*; #(
            parameter int R = ROWS,
            parameter int C = COLS,
            parameter int OUT_SEL_W = (R * C > 1) ? $clog2(R * C) : 1,   // also the width of a PE index
            parameter logic [R*C-1:0] GRID_MAC = '1
        )(
            // clk, reset, and enable
 035613     input  logic                    clk,
 000045     input  logic                    rst_n,
 000045     input  logic                    run_en,
            // record write: one record into one (PE, slot) on a single edge
 000052     input  logic                    cfg_we,
 000036     input  logic [OUT_SEL_W-1:0]    cfg_pe,
 000022     input  logic [SLOT_W-1:0]       cfg_slot,
 000025     input  Record                   cfg_rec,        // config right-aligned, upper bits ignored
            // switch: load every PE's select register on one edge, PE0 in the MSBs
 000008     input  logic                    sw_en,
 000025     input  logic [R*C*SLOT_W-1:0]   sw_vec,
            // output select
 000046     input  logic                    out_set,
 000035     input  logic [OUT_SEL_W-1:0]    out_pe,
            // high in the cycle a record is written into the slot that is currently selected in its PE
 000046     output logic                    active_slot_write,
            // data
 000540     input  InputBus                 sample_in,      // samples to PEs
 000406     output OutputBus                result_out,     // output PE, saturated to OUTPUT WIDTH
 001219     output DataBus                  result_full     // full output (saturated to DATA WIDTH)
        );
        
            // ---------------- [scaled] ----------------
            // with more than one cluster the array has to tile into 2x2 clusters
            if (MULTI_CL && ((R % CL_ROWS) != 0 || (C % CL_COLS) != 0)) begin : g_cluster_tiling
                $error("cluster: with more than %0d PEs ROWS and COLS must both be even (R = %0d, C = %0d)", PES_PER_CL, R, C);
            end
            // ------------------------------------------
        
            localparam OutputBus OUT_MAX = OutputBus'({1'b0, {(OUT_W - 1){1'b1}}});
            localparam OutputBus OUT_MIN = OutputBus'({1'b1, {(OUT_W - 1){1'b0}}});
        
~000780     DataBus pe_out  [R][C];
~000780     DataBus pe_flat [R*C];   // row-major flat copy of pe_out (idx = r * C + c) for the output mux
        
            // select registers: one per PE, reset to slot 0 (the default config)
~000003     logic [SLOT_W-1:0]    sel [R*C];
 000021     logic [OUT_SEL_W-1:0] out_sel;         // which PE drives result_out / result_full
        
 035643     always_ff @(posedge clk or negedge rst_n) begin
 035472         if (!rst_n) begin
 001368             for (int i = 0; i < R * C; i++) sel[i] <= '0;
 035466         end else if (sw_en) begin
                    // PE i takes field i of the vector, PE0 in the MSBs (a single slot has nothing to switch to)
~000048             for (int i = 0; i < R * C; i++) sel[i] <= (N_SLOTS > 1) ? sw_vec[(R*C-1-i)*SLOT_W +: SLOT_W] : '0;
                end
            end
        
 035643     always_ff @(posedge clk or negedge rst_n) begin
 035472         if (!rst_n)       out_sel <= '0;
 035419         else if (out_set) out_sel <= out_pe;
            end
        
            // ---------------- [scaled] ----------------
            // PE addresses are {cluster, pe in cluster} (pe_addr() in the package, the plain PE index with a single cluster). Every PE
            // compares the incoming address with its own constant, so an address that does not exist matches nothing and is ignored.
            // Index and output select are decoded with the same constants. The switch vector and the sel registers stay in flat order.
 249178     always_comb begin
 249178         active_slot_write = 1'b0;
 1993424         for (int i = 0; i < R * C; i++) begin
~1993060             if (cfg_we && int'(cfg_pe) == pe_addr(i / C, i % C)) active_slot_write = (cfg_slot == sel[i]);
                end
            end
            // ------------------------------------------
        
            genvar r, c;
            generate
                for (r = 0 ; r < R ; r = r + 1) begin : gen_row
                    for (c = 0 ; c < C ; c = c + 1) begin : gen_col
                        localparam int IDX = r * C + c;
        
                        // local neighbors (wires)
~000780                 DataBus n_wire, e_wire, s_wire, w_wire;
 000540                 InputBus samp_wire;
        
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
        
~000022                 logic pe_we;
                        // ---------------- [scaled] ----------------
                        assign pe_we = cfg_we & (int'(cfg_pe) == pe_addr(r, c));
                        // ------------------------------------------
        
                        // generate PEs
                        if (PEType'(GRID_MAC[IDX]) == PE_ALU) begin : gen_alu
~000017                     logic [ALU_CFG_W-1:0] cfg_bits;
                            ctx_mem #(.CFG_W(ALU_CFG_W)) u_ctx (
                                .clk         (clk),
                                .rst_n       (rst_n),
                                .slot_sel_re (sel[IDX]),
                                .slot_sel_wr (cfg_slot),
                                .slot_we     (pe_we),
                                .cfg_wr      (cfg_rec[ALU_CFG_W-1:0]),
                                .cfg_sel     (cfg_bits)
                            );
                            alu_pe u_pe (
                                .clk       (clk),
                                .rst_n     (rst_n),
                                .run_en    (run_en),
                                .cfg       (ALUCfg'(cfg_bits)),
                                .sample_in (samp_wire),
                                .n_in      (n_wire),
                                .e_in      (e_wire),
                                .s_in      (s_wire),
                                .w_in      (w_wire),
                                .out       (pe_out[r][c])
                            );
                        end else begin : gen_mac
~000015                     logic [MAC_CFG_W-1:0] cfg_bits;
                            ctx_mem #(.CFG_W(MAC_CFG_W)) u_ctx (
                                .clk         (clk),
                                .rst_n       (rst_n),
                                .slot_sel_re (sel[IDX]),
                                .slot_sel_wr (cfg_slot),
                                .slot_we     (pe_we),
                                .cfg_wr      (cfg_rec[MAC_CFG_W-1:0]),
                                .cfg_sel     (cfg_bits)
                            );
                            mac_pe u_pe (
                                .clk       (clk),
                                .rst_n     (rst_n),
                                .run_en    (run_en),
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
        
            // - the mux selects from the flat PE array with the out_sel register (out of range gives 0)
 000014     logic fits;
        
 249086     always_comb begin
 249086         result_full = '0;
                // ---------------- [scaled] ----------------
 1992688         for (int i = 0; i < R * C; i++) begin
 1743602             if (int'(out_sel) == pe_addr(i / C, i % C)) result_full = pe_flat[i];
                end
                // ------------------------------------------
        
                // Saturate DataBus (16/32-bit) down to OutputBus (8-bit)
 249086         fits = (&result_full[DATA_W-1 : OUT_W-1]) | ~(|result_full[DATA_W-1 : OUT_W-1]);
 229373         if (fits) result_out = OutputBus'(result_full[OUT_W-1:0]);
 010682         else if (result_full[DATA_W-1]) result_out = OUT_MIN;
 010682         else result_out = OUT_MAX;
            end
        
        endmodule
        
