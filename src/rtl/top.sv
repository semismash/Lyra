// lyra_top - Tiny Tapeout style top level for Lyra: pin adapter around core.
//
// Pins:
//   ui_in[7:0]   sample bus
//   uo_out[7:0]  result bus (output PE, saturated to 8 bits)
//   uio[0] in    cfg_en   shift cfg_in into the program memory (the CU restarts when it falls)
//   uio[1] in    cfg_in   serial program data, MSB first
//   uio[2] in    run      keep high, low pauses the whole chip
//   uio[3] out   done     the schedule has ended, stays high until the next load or reset
//   uio[4] out   flag     sticky: write into an active slot, or a reserved opcode
//   uio[7:5]     unused
//
// The three control pins are asynchronous to clk, so each goes through a two-flop synchroniser. They all have the
// same delay (2 cycles), so cfg_en and cfg_in stay lined up. The sample bus is not registered here.
module lyra_top import lyra::*; #(
    parameter logic [ROWS*COLS-1:0] GRID_MAC = '1      // bit r*C+c: 1 = MAC PE, 0 = ALU PE (all MAC by default)
) (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       ena,
    input  logic [7:0] ui_in,
    output logic [7:0] uo_out,
    input  logic [7:0] uio_in,
    output logic [7:0] uio_out,
    output logic [7:0] uio_oe
);

    // rewritten for the new architecture (core, program memory, run pin), the old run-length counter and
    // config chain are gone

    // pin synchronisers, reset to 0 so the chip is paused and not loading until the host says otherwise
    logic [1:0] run_s, cfg_en_s, cfg_in_s;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            run_s    <= '0;
            cfg_en_s <= '0;
            cfg_in_s <= '0;
        end else begin
            run_s    <= {run_s[0],    uio_in[2]};
            cfg_en_s <= {cfg_en_s[0], uio_in[0]};
            cfg_in_s <= {cfg_in_s[0], uio_in[1]};
        end
    end

    OutputBus result_out;
    DataBus   result_full;
    logic     done, flag;

    core #(.GRID_MAC(GRID_MAC)) u_core (
        .clk         (clk),
        .rst_n       (rst_n),
        .run         (run_s[1]),
        .cfg_en      (cfg_en_s[1]),
        .cfg_in      (cfg_in_s[1]),
        .sample_in   (InputBus'(ui_in)),
        .result_out  (result_out),
        .result_full (result_full),
        .done        (done),
        .flag        (flag)
    );

    // outputs
    assign uo_out  = $unsigned(result_out);
    assign uio_out = {3'b000, flag, done, 3'b000};
    assign uio_oe  = 8'b0001_1000;

    // unused inputs
    logic unused;
    assign unused = &{ena, uio_in[7:3], result_full, 1'b0};

endmodule