//      // verilator_coverage annotation
        // LYRA main core with all modules integrated, sepearate from top level module which will be configured to use tinytapeout config.
        //
        // All inputs here are expected to be synchronous to clk already (the pin synchronisers live in the top level).
        //
        // Flow: cfg_en high shifts a program (schedule and config records) serially into mem through fill, the CU is held in reset
        // meanwhile. When the load is over (last byte written) the CU is released, reads from address 0 and runs the schedule.
        // Toggling cfg_en again loads a new program and restarts the CU (this is also how done is cleared).
        // run low pauses the whole chip: the CU freezes and the PEs hold their accumulators (nothing is cleared).
        
        module core import lyra::*; #(
            parameter int R = ROWS,
            parameter int C = COLS,
            parameter logic [R*C-1:0] GRID_MAC = '1      // bit r*C+c: 1 = MAC PE, 0 = ALU PE (all MAC by default)
        ) (
 429728     input  logic     clk,
 001083     input  logic     rst_n,
            // control (synchronous)
 001083     input  logic     run,           // level, low pauses the whole chip
 001351     input  logic     cfg_en,        // shift cfg_in into the program memory while high
 018147     input  logic     cfg_in,        // serial program data, MSB first
            // data
 134935     input  InputBus  sample_in,
 046551     output OutputBus result_out,    // output PE, saturated to the output width
 063466     output DataBus   result_full,   // output PE, full width (not on the tapeout pins)
            // status
 001237     output logic     done,
 001176     output logic     flag
        );
        
            localparam int PE_SEL_W = (R * C > 1) ? $clog2(R * C) : 1;
        
            // fill <-> mem
 012873     logic                  fill_we, fill_busy;
~006345     logic [MEM_AW - 1 : 0] fill_addr;
 018140     logic [MEM_W - 1 : 0]  fill_din;
        
            // cu <-> mem
~009225     logic [MEM_AW - 1 : 0] inst_addr;
 001773     logic                  inst_re;
 004301     logic [MEM_W - 1 : 0]  inst_in;
        
            // cu <-> cluster
 001863     logic                         cfg_we, sw_en, out_set, active_slot_write;
 001450     logic [PE_SEL_W - 1 : 0]      cfg_pe, out_pe;
 001219     logic [SLOT_W - 1 : 0]        cfg_slot;
 000460     Record                        cfg_rec;
 001450     logic [R * C * SLOT_W - 1 : 0] sw_vec;
        
            // CU reset: low while a load is going on and for one cycle after the last write, so the CU only starts reading
            // after the last byte is in. It is a flop output (glitch free), and it also resets to low with rst_n.
 002418     logic cu_rst_n;
 430796     always_ff @(posedge clk or negedge rst_n) begin
 426473         if (!rst_n) cu_rst_n <= 1'b0;
 426473         else        cu_rst_n <= ~fill_busy;
            end
        
            fill u_fill (
                .clk       (clk),
                .rst_n     (rst_n),
                .cfg_en    (cfg_en),
                .cfg_in    (cfg_in),
                .fill_we   (fill_we),
                .fill_addr (fill_addr),
                .fill_din  (fill_din),
                .fill_busy (fill_busy)
            );
        
            // while the CU is in reset the memory belongs to fill. inst_re is gated too, since the CU's read enable is
            // combinational and can be high in reset, and mem must never see we and re together
            mem u_mem (
                .clk  (clk),
                .we   (fill_we),
                .re   (inst_re & cu_rst_n),
                .addr (cu_rst_n ? inst_addr : fill_addr),
                .din  (fill_din),
                .dout (inst_in)
            );
        
            cu #(.R(R), .C(C)) u_cu (
                .clk               (clk),
                .rst_n             (cu_rst_n),
                .run               (run),
                .done              (done),
                .active_slot_write (active_slot_write),
                .flag              (flag),
                .inst_addr         (inst_addr),
                .inst_re           (inst_re),
                .inst_in           (inst_in),
                .cfg_we            (cfg_we),
                .cfg_pe            (cfg_pe),
                .cfg_slot          (cfg_slot),
                .cfg_rec           (cfg_rec),
                .sw_en             (sw_en),
                .sw_vec            (sw_vec),
                .out_set           (out_set),
                .out_pe            (out_pe)
            );
        
            // ---------------- [changed] ----------------
            cluster #(.R(R), .C(C), .GRID_MAC(GRID_MAC)) u_cluster (
            // -------------------------------------------
                .clk               (clk),
                .rst_n             (rst_n),
                .run_en            (run),
                .cfg_we            (cfg_we),
                .cfg_pe            (cfg_pe),
                .cfg_slot          (cfg_slot),
                .cfg_rec           (cfg_rec),
                .sw_en             (sw_en),
                .sw_vec            (sw_vec),
                .out_set           (out_set),
                .out_pe            (out_pe),
                .active_slot_write (active_slot_write),
                .sample_in         (sample_in),
                .result_out        (result_out),
                .result_full       (result_full)
            );
        
        endmodule
