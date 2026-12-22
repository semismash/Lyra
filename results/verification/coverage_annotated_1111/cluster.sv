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
 438884     input  logic                    clk,
 001159     input  logic                    rst_n,
 001159     input  logic                    run_en,
            // record write: one record into one (PE, slot) on a single edge
 001787     input  logic                    cfg_we,
 001367     input  logic [OUT_SEL_W-1:0]    cfg_pe,
 001105     input  logic [SLOT_W-1:0]       cfg_slot,
 000516     input  Record                   cfg_rec,        // config right-aligned, upper bits ignored
            // switch: load every PE's select register on one edge, PE0 in the MSBs
 000350     input  logic                    sw_en,
 001367     input  logic [R*C*SLOT_W-1:0]   sw_vec,
            // output select
 001270     input  logic                    out_set,
 001367     input  logic [OUT_SEL_W-1:0]    out_pe,
            // high in the cycle a record is written into the slot that is currently selected in its PE
 001381     output logic                    active_slot_write,
            // data
 139991     input  InputBus                 sample_in,      // samples to PEs
 030803     output OutputBus                result_out,     // output PE, saturated to OUTPUT WIDTH
 059503     output DataBus                  result_full     // full output (saturated to DATA WIDTH)
        );
        
            localparam OutputBus OUT_MAX = OutputBus'({1'b0, {(OUT_W - 1){1'b1}}});
            localparam OutputBus OUT_MIN = OutputBus'({1'b1, {(OUT_W - 1){1'b0}}});
        
 016893     DataBus pe_out  [R][C];
 016893     DataBus pe_flat [R*C];   // row-major flat copy of pe_out (idx = r * C + c) for the output mux
        
            // select registers: one per PE, reset to slot 0 (the default config)
 000144     logic [SLOT_W-1:0]    sel [R*C];
 000590     logic [OUT_SEL_W-1:0] out_sel;         // which PE drives result_out / result_full
        
 440028     always_ff @(posedge clk or negedge rst_n) begin
 435401         if (!rst_n) begin
 018508             for (int i = 0; i < R * C; i++) sel[i] <= '0;
 435005         end else if (sw_en) begin
                    // PE i takes field i of the vector, PE0 in the MSBs (a single slot has nothing to switch to)
~001584             for (int i = 0; i < R * C; i++) sel[i] <= (N_SLOTS > 1) ? sw_vec[(R*C-1-i)*SLOT_W +: SLOT_W] : '0;
                end
            end
        
 440028     always_ff @(posedge clk or negedge rst_n) begin
 435401         if (!rst_n)       out_sel <= '0;
 434093         else if (out_set) out_sel <= out_pe;
            end
        
            // a write to a PE index that does not exist is ignored
 3070070     always_comb begin
 3070070         active_slot_write = 1'b0;
~3057621         if (cfg_we && int'(cfg_pe) < R * C) active_slot_write = (cfg_slot == sel[cfg_pe]);
            end
        
            genvar r, c;
            generate
                for (r = 0 ; r < R ; r = r + 1) begin : gen_row
                    for (c = 0 ; c < C ; c = c + 1) begin : gen_col
                        localparam int IDX = r * C + c;
        
                        // local neighbors (wires)
~016893                 DataBus n_wire, e_wire, s_wire, w_wire;
 139991                 InputBus samp_wire;
        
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
        
 000471                 logic pe_we;
                        assign pe_we = cfg_we & (int'(cfg_pe) == IDX);
        
                        // generate PEs
                        if (PEType'(GRID_MAC[IDX]) == PE_ALU) begin : gen_alu
                            logic [ALU_CFG_W-1:0] cfg_bits;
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
 000331                     logic [MAC_CFG_W-1:0] cfg_bits;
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
 001582     logic fits;
        
 3067528     always_comb begin
 3067528         result_full = '0;
~3067528         if (int'(out_sel) < R * C) result_full = pe_flat[out_sel];
        
                // Saturate DataBus (16/32-bit) down to OutputBus (8-bit)
 3067528         fits = (&result_full[DATA_W-1 : OUT_W-1]) | ~(|result_full[DATA_W-1 : OUT_W-1]);
 2194559         if (fits) result_out = OutputBus'(result_full[OUT_W-1:0]);
 437700         else if (result_full[DATA_W-1]) result_out = OUT_MIN;
 437700         else result_out = OUT_MAX;
            end
        
        endmodule
        
