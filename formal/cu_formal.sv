// Formal harness for the control unit (formal/cu.sby). It wraps src/rtl/core/cu.sv without changing it and states properties
// about the CU's pins only, so the RTL needs no assertions. The memory is a free input (any byte at any time), and the
// cluster's `active_slot_write` is free but only allowed together with `cfg_we` (that is how the cluster builds it).
//
// Run:  python src/tb/verify.py formal      (picks the solver, uses temporary folders), or by hand:
//       cd formal && sby -f cu.sby bmc      (tasks: bmc, bmc_noasw, cover, prove_noasw; needs yosys with the slang frontend,
//       because the plain yosys parser cannot read lyra.sv; the engine line uses the default solver, yices)
//
// What the tasks prove (bounded model checking up to the stated depth, not an unbounded proof, except prove_noasw if it closes):
//   bmc          done and flag stay up until the CU is reset; at most one strobe per clock and none after done; no fetch once done
//                is high or while run is low; the address moves by 0, +1 or -1 per clock
//   bmc_noasw    the same with active_slot_write forced low: then flag can only come from a reserved opcode or from the buffer
//                overflow guard, and a reserved opcode also raises done in the same clock, so `flag -> done` holds exactly when
//                the overflow guard (`ovf`) is unreachable. This is the one mutant the simulations could not kill.
//   cover        the properties are not vacuous: done, each strobe, and a flag-with-done are all reachable
module cu_formal import lyra::*; #(
    parameter bit NOASW = 1'b0
) (
    input  logic                clk,
    input  logic                run,
    input  logic                rst_free,       // extra reset pulses after the first clock (a load restarts the CU)
    input  logic                asw_free,       // wish of the cluster to report an active-slot write
    input  logic [MEM_W - 1:0]  inst_in
);

    // reset in the first clock, then free
    logic init = 1'b1;
    always_ff @(posedge clk) init <= 1'b0;
    logic rst_n;
    assign rst_n = !init && rst_free;

    logic                    done, flag, inst_re, cfg_we, sw_en, out_set;
    logic [MEM_AW - 1:0]     inst_addr;
    logic [PE_IDX_W - 1:0]   cfg_pe, out_pe;
    logic [SLOT_W - 1:0]     cfg_slot;
    Record                   cfg_rec;
    logic [SW_VEC_W - 1:0]   sw_vec;

    logic asw;
    assign asw = NOASW ? 1'b0 : (asw_free && cfg_we);     // only together with a record write

    cu #(.R(ROWS), .C(COLS)) dut (
        .clk(clk), .rst_n(rst_n), .run(run), .done(done), .active_slot_write(asw), .flag(flag),
        .inst_addr(inst_addr), .inst_re(inst_re), .inst_in(inst_in),
        .cfg_we(cfg_we), .cfg_pe(cfg_pe), .cfg_slot(cfg_slot), .cfg_rec(cfg_rec),
        .sw_en(sw_en), .sw_vec(sw_vec), .out_set(out_set), .out_pe(out_pe));

    // previous-clock copies
    logic past_valid = 1'b0, p_done = 1'b0, p_flag = 1'b0, p_rst_n = 1'b0, p_run = 1'b0;
    logic [MEM_AW - 1:0] p_addr = '0;
    always_ff @(posedge clk) begin
        past_valid <= 1'b1;
        p_done <= done; p_flag <= flag; p_rst_n <= rst_n; p_run <= run; p_addr <= inst_addr;
    end

    logic [MEM_AW - 1:0] step;
    assign step = inst_addr - p_addr;

    always_comb begin
        // strobes: one at a time, and never once done is high
        assert (!(cfg_we && sw_en) && !(cfg_we && out_set) && !(sw_en && out_set));
        assert (!(done && (cfg_we || sw_en || out_set)));
        // no fetch once done, nor while paused
        assert (!inst_re || (run && !done));
    end

    always_ff @(posedge clk) if (past_valid && rst_n && p_rst_n) begin
        assert (!p_done || done);                     // done stays up until the CU is reset
        assert (!p_flag || flag);                     // flag too
        assert (step == '0 || step == MEM_AW'(1) || step == '1);       // the address moves by 0, +1 or -1
        assert (!(step == MEM_AW'(1)) || p_run);      // and never forward in a clock after a clock with run low
    end

    // with active_slot_write forced low, flag implies done unless the buffer overflow guard fired
    always_comb if (NOASW && rst_n) assert (!flag || done);

    // the properties above are not vacuous
    always_comb if (rst_n) begin
        cover (done);
        cover (cfg_we);
        cover (sw_en);
        cover (out_set);
        cover (flag && done);
        cover (flag && !done);
    end

endmodule
