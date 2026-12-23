//      // verilator_coverage annotation
        // module for loading serial config bits into memory form input pin when cfg_en = 1
        
        module fill import lyra::*; (
 035613     input  logic clk,
 000045     input  logic rst_n,
            // pins
 000049     input  logic cfg_en,      // shift cfg_in in while high
 000398     input  logic cfg_in,      // serial data, MSB first
            // to mem.sv (core muxes addr between this and the CU)
 000350     output logic                  fill_we,     // one-cycle write strobe, every 8th bit
~000165     output logic [MEM_AW - 1 : 0] fill_addr,   // byte address, counts up from 0
 000398     output logic [MEM_W - 1 : 0]  fill_din,    // the assembled byte
            // to core
 000049     output logic fill_busy    // high while cfg_en is high or a write is still pending
        );
        
            // How it works: bits shift into cfg_buf while cfg_en is high. The cycle after the 8th bit (pend) the full byte is
            // in cfg_buf and is written to mem at mem_ptr, so the write can land after cfg_en has already dropped, which is
            // why fill_busy also covers pend. The write uses cfg_buf and mem_ptr as they are during that cycle, so the next
            // byte can keep shifting in at the same time with no gap.
            // While cfg_en is low the counters are cleared, so every load starts at address 0 and a partial byte is dropped.
        
            localparam int BIT_W = (MEM_W > 1) ? $clog2(MEM_W) : 1;   // counts 0 to MEM_W - 1 (was $clog2 - 1, one bit short)
        
 000398     logic [MEM_W - 1 : 0]  cfg_buf;   // byte being assembled (was buf, which is a reserved word in SystemVerilog)
 001412     logic [BIT_W - 1 : 0]  bit_ctr;   // bits shifted in so far
~000165     logic [MEM_AW - 1 : 0] mem_ptr;   // address of the next byte (was MEM_DEPTH bits wide, it is an address)
 000350     logic pend;      // a full byte is in cfg_buf and is written this cycle
 000351     logic last_bit;  // the bit being shifted in now is the last of the byte
        
            assign last_bit = (bit_ctr == BIT_W'(MEM_W - 1));
        
 035643     always_ff @(posedge clk or negedge rst_n) begin
 035472         if (!rst_n) begin
 000171             bit_ctr <= '0;
 000171             mem_ptr <= '0;
 000171             pend    <= 1'b0;
 035472         end else begin
 035472             pend <= cfg_en && last_bit;
 032653             if (cfg_en) begin
 002819                 bit_ctr <= last_bit ? '0 : bit_ctr + 1'b1;
 002513                 if (pend) mem_ptr <= mem_ptr + 1'b1;   // next byte goes one address up (wraps after 256)
 032653             end else begin
 032653                 bit_ctr <= '0;
 032653                 mem_ptr <= '0;
                    end
                end
            end
        
            // no reset on the shift register, bit_ctr decides when it holds a full byte
 035613     always_ff @(posedge clk) begin
 032794         if (cfg_en) cfg_buf <= {cfg_buf[MEM_W - 2 : 0], cfg_in};
            end
        
            assign fill_we   = pend;
            assign fill_addr = mem_ptr;
            assign fill_din  = cfg_buf;
            assign fill_busy = cfg_en || pend;
        
        endmodule
