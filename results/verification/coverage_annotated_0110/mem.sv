//      // verilator_coverage annotation
        // memory module, instantiating macro for tapeout and regular FF memory for FPGA synthesis (BRAM by vivado i think)
        //
        // One byte-wide, single-port memory that holds the schedule and the config records.
        //   write: we = 1 stores din at addr on the clock edge
        //   read:  re = 1 loads the byte at addr into dout on the clock edge, so dout is valid in the NEXT cycle
        //   never assert we and re together (write-through, not used by Lyra)
        // dout is only meaningful in the cycle after a read. The macro datasheet does not promise that it
        // holds between reads, so the user of dout (the CU) must capture it in that cycle.
        // Contents are not reset. The host fills every byte the schedule will touch before run.
        //
        // Build selection:
        //   default            SRAM macro RM_IHPSG13_1P_256x8_c3_bm_bist (tapeout)
        //                      simulate with -DFUNCTIONAL and the two files in src/rtl/macro/
        //   -DLYRA_FPGA        flop/BRAM array, same interface and same one-cycle read latency
        //   -DLYRA_MEM_FLOPS   same flop array without the FPGA define, for simulating without the macro files
        
        `ifdef LYRA_FPGA
            `define LYRA_MEM_FLOPS
        `endif
        
        module mem import lyra::*; (
 420994     input  logic                  clk,
 012248     input  logic                  we,
 002700     input  logic                  re,
~013985     input  logic [MEM_AW - 1 : 0] addr,
 017083     input  logic [MEM_W - 1 : 0]  din,
 004207     output logic [MEM_W - 1 : 0]  dout
        );
        
        `ifdef LYRA_MEM_FLOPS
        
            // registered read, no reset, no read-modify-write: infers block RAM on the FPGA
            logic [MEM_W - 1 : 0] array [MEM_DEPTH];
        
 420994     always_ff @(posedge clk) begin
 408746         if (we) array[addr] <= din;
~404390         if (re) dout <= we ? din : array[addr];   // write-through if both, like the macro
            end
        
        `else
        
            // the macro is fixed at 256 x 8
            if (MEM_AW != 8 || MEM_W != 8) begin : g_macro_size
                $error("mem: the SRAM macro is 256x8, but MEM_AW = %0d and MEM_W = %0d", MEM_AW, MEM_W);
            end
        
            RM_IHPSG13_1P_256x8_c3_bm_bist u_macro (
                .A_CLK       (clk),
                .A_MEN       (1'b1),         // tied on, with REN and WEN both low the macro does nothing
                .A_WEN       (we),
                .A_REN       (re),
                .A_ADDR      (addr),
                .A_DIN       (din),
                .A_DOUT      (dout),
                .A_BM        (8'hFF),        // per-bit write mask, write the whole byte
                .A_DLY       (1'b1),         // must always be tied high
                // BIST port unused: tie everything low so the normal port is always selected
                .A_BIST_CLK  (1'b0),
                .A_BIST_EN   (1'b0),
                .A_BIST_MEN  (1'b0),
                .A_BIST_WEN  (1'b0),
                .A_BIST_REN  (1'b0),
                .A_BIST_ADDR (8'h00),
                .A_BIST_DIN  (8'h00),
                .A_BIST_BM   (8'h00)
            );
        
        `endif
        
        endmodule
