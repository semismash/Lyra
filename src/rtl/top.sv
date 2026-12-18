// lyra_top - Tiny Tapeout style top level for Lyra: pin adapter + run controller.
//
// Pins:
//   ui_in[7:0]   sample bus
//   uo_out[7:0]  result bus (output PE, saturated to 8 bits)
//   uio[0] in    cfg_en       shift the config chain (keep run low)
//   uio[1] in    cfg_in       serial config in
//   uio[2] in    run          start / keep running (hold high until done)
//   uio[3] in    rd_en        after done: shift the cycle counter out
//   uio[4] out   cfg_out      end of the config chain
//   uio[5] out   done         run finished (run_len cycles have elapsed)
//   uio[6] out   valid        high while the array is running
//   uio[7] out   counter_out  cycle counter, MSB first, valid while rd_en shifts it
//
// Sequence: reset -> shift config (cfg_en high) -> run high with samples streamed in lockstep
//           -> done -> raise rd_en and read counter_out RUN_W times -> reset for the next run.
// Config stream order (first bit in goes furthest): last PE config first, ..., PE 0 config,
// out_sel, run_len last. Every field is sent MSB-first.
// run_len = 0 means 2**RUN_W cycles.
module lyra_top import lyra::*; #(
    parameter int RUN_W = 8
)(
    input  logic       clk,
    input  logic       rst_n,
    input  logic       ena,
    input  logic [7:0] ui_in,
    output logic [7:0] uo_out,
    input  logic [7:0] uio_in,
    output logic [7:0] uio_out,
    output logic [7:0] uio_oe
);

    // pin decode
    logic cfg_en, cfg_in, run, rd_en;
    assign cfg_en = uio_in[0];
    assign cfg_in = uio_in[1];
    assign run    = uio_in[2];
    assign rd_en  = uio_in[3];

    // config chain: cfg_in -> run_len register -> array chain -> cfg_out
    logic [RUN_W-1:0] run_len;
    logic             run_len_out;
    logic             cfg_out;

    cfg_shift #(.W(RUN_W)) u_run_len (
        .clk     (clk),
        .rst_n   (rst_n),
        .cfg_en  (cfg_en),
        .cfg_in  (cfg_in),
        .cfg_out (run_len_out),
        .cfg     (run_len)
    );

    // run controller
    logic [RUN_W-1:0] cnt;
    logic             done, running;

    assign running = run & ~done & ~cfg_en;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            cnt  <= '0;
            done <= 1'b0;
        end else if (running) begin
            cnt <= cnt + 1'b1;
            if (cnt + 1'b1 == run_len) done <= 1'b1;
        end else if (done && rd_en) begin
            cnt <= RUN_W'({cnt, 1'b0});   // shift out MSB first
        end
    end

    // array
    OutputBus result_out;
    DataBus   result_full;

    pe_array u_array (
        .clk         (clk),
        .rst_n       (rst_n),
        .run_en      (running),
        .cfg_en      (cfg_en),
        .cfg_in      (run_len_out),
        .cfg_out     (cfg_out),
        .sample_in   (InputBus'(ui_in)),
        .result_out  (result_out),
        .result_full (result_full)
    );

    // outputs
    assign uo_out  = $unsigned(result_out);
    assign uio_out = {cnt[RUN_W-1], running, done, cfg_out, 4'b0000};
    assign uio_oe  = 8'b1111_0000;

    // unused inputs
    logic unused;
    assign unused = &{ena, uio_in[7:4], result_full, 1'b0};

endmodule
