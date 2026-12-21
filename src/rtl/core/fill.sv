// module for loading serial config bits into memory form input pin when cfg_en = 1

module fill import lyra::*; (
    input  logic clk,
    input  logic rst_n,
    // pins
    input  logic cfg_en,      // shift cfg_in in while high
    input  logic cfg_in,      // serial data, MSB first
    // to mem.sv (core muxes addr between this and the CU)
    output logic                  fill_we,     // one-cycle write strobe, every 8th bit
    output logic [MEM_AW - 1 : 0] fill_addr,   // byte address, counts up from 0
    output logic [MEM_W - 1 : 0]  fill_din,    // the assembled byte
    // to core
    output logic fill_busy    // high while cfg_en is high or a write is still pending
);

    logic [MEM_W - 1 : 0] buf, buf_next;
    localparam BUF_CTR_W = (MEM_W > 1) ? $clog2(MEM_W) - 1 : 1;
    logic [BUF_CTR_W - 1 : 0] buf_ctr, buf_ctr_next;
    localparam MEM_PTR_W = (MEM_DEPTH > 1) ? $clog2(MEM_DEPTH) - 1 : 1;
    logic [MEM_DEPTH - 1 : 0] mem_ptr, mem_ptr_next;

    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            buf <= '0;
            buf_ctr <= '0;
            mem_ptr <= '0;
        end else begin
            fill_busy <= 1'b0;
            if (cfg_en) begin
                fill_busy <= 1'b1;
                buf <= buf_next;
                buf_ctr <= buf_ctr_next;
                mem_ptr <= mem_ptr_next;
            end
        end
    end

    always_comb begin
        fill_we = 1'b0;
        buf_ctr_next = (buf_ctr == MEM_W - 1) ? '0 : buf_ctr + 1'b1;
        mem_ptr_next = (mem_ptr == MEM_DEPTH - 1) ? '0 : mem_ptr + 1'b1;
        if (buf_ctr_next == MEM_W - 1) begin
            fill_we = 1'b1;
            buf_next = 1'b0;
        end else begin
            buf_next = {buf[MEM_W - 2 : 0], cfg_in};
        end
    end

    assign fill_addr = mem_ptr;
    assign fill_din = buf;

endmodule
