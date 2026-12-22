//      // verilator_coverage annotation
        // module for loading serial config bits into memory form input pin when cfg_en = 1
        
        module fill import lyra::*; (
 438884     input  logic clk,
 001159     input  logic rst_n,
            // pins
 001403     input  logic cfg_en,      // shift cfg_in in while high
 018144     input  logic cfg_in,      // serial data, MSB first
            // to mem.sv (core muxes addr between this and the CU)
 012473     output logic                  fill_we,     // one-cycle write strobe, every 8th bit
~006151     output logic [MEM_AW - 1 : 0] fill_addr,   // byte address, counts up from 0
 018137     output logic [MEM_W - 1 : 0]  fill_din,    // the assembled byte
            // to core
 001386     output logic fill_busy    // high while cfg_en is high or a write is still pending
        );
        
            // How it works: bits shift into cfg_buf while cfg_en is high. The cycle after the 8th bit (pend) the full byte is
            // in cfg_buf and is written to mem at mem_ptr, so the write can land after cfg_en has already dropped, which is
            // why fill_busy also covers pend. The write uses cfg_buf and mem_ptr as they are during that cycle, so the next
            // byte can keep shifting in at the same time with no gap.
            // While cfg_en is low the counters are cleared, so every load starts at address 0 and a partial byte is dropped.
        
            localparam int BIT_W = (MEM_W > 1) ? $clog2(MEM_W) : 1;   // counts 0 to MEM_W - 1 (was $clog2 - 1, one bit short)
        
 018137     logic [MEM_W - 1 : 0]  cfg_buf;   // byte being assembled (was buf, which is a reserved word in SystemVerilog)
 050066     logic [BIT_W - 1 : 0]  bit_ctr;   // bits shifted in so far
~006151     logic [MEM_AW - 1 : 0] mem_ptr;   // address of the next byte (was MEM_DEPTH bits wide, it is an address)
 012473     logic pend;      // a full byte is in cfg_buf and is written this cycle
 012491     logic last_bit;  // the bit being shifted in now is the last of the byte
        
            assign last_bit = (bit_ctr == BIT_W'(MEM_W - 1));
        
 440028     always_ff @(posedge clk or negedge rst_n) begin
 435401         if (!rst_n) begin
 004627             bit_ctr <= '0;
 004627             mem_ptr <= '0;
 004627             pend    <= 1'b0;
 435401         end else begin
 435401             pend <= cfg_en && last_bit;
 335317             if (cfg_en) begin
 100084                 bit_ctr <= last_bit ? '0 : bit_ctr + 1'b1;
 088945                 if (pend) mem_ptr <= mem_ptr + 1'b1;   // next byte goes one address up (wraps after 256)
 335317             end else begin
 335317                 bit_ctr <= '0;
 335317                 mem_ptr <= '0;
                    end
                end
            end
        
            // no reset on the shift register, bit_ctr decides when it holds a full byte
 438884     always_ff @(posedge clk) begin
 338800         if (cfg_en) cfg_buf <= {cfg_buf[MEM_W - 2 : 0], cfg_in};
            end
        
            assign fill_we   = pend;
            assign fill_addr = mem_ptr;
            assign fill_din  = cfg_buf;
            assign fill_busy = cfg_en || pend;
        
        endmodule
