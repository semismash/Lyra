//      // verilator_coverage annotation
        // ALU PE
        module alu_pe import lyra::*; (
            // clk, reset, and enable
 265432     input  logic    clk,
 000280     input  logic    rst_n,
 000280     input  logic    run_en, // run enable for data register
            // config and data interconnects
~000029     input  ALUCfg   cfg,    // ALU config bus
 005008     input  InputBus sample_in, // input sample
~000775     input  DataBus  n_in, e_in, s_in, w_in,
 000775     output DataBus  out
        );
        
 000775     DataBus a, b;
 000789     DataBus acc, acc_next;
        
            // sign extended inputs
~005008     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 1856704     always_comb begin
 1856704         case (cfg.sel_a)
 1812250             SRC_ZERO: a = '0;
 000959             SRC_N: a = n_in;
 003385             SRC_E: a = e_in;
%000000             SRC_S: a = s_in;
 000910             SRC_W: a = w_in;
 005444             SRC_SAMPLE: a = sample_x;
 003174             SRC_CONST: a = const_x;
 030582             SRC_SELF: a = acc;
%000000             default: a = '0;
                endcase
 1856704         case (cfg.sel_b)
 1825432             SRC_ZERO: b = '0;
 005057             SRC_N: b = n_in;
%000000             SRC_E: b = e_in;
%000000             SRC_S: b = s_in;
%000000             SRC_W: b = w_in;
 016496             SRC_SAMPLE: b = sample_x;
 006334             SRC_CONST: b = const_x;
 003385             SRC_SELF: b = acc;
%000000             default: b = '0;
                endcase
            end
        
 000002     logic   sub;
 000792     SumBus  sum;
 000790     DataBus sum_sat;
        
            assign sub     = (cfg.op == OP_SUB);
            assign sum     = SumBus'(a) + (sub ? ~SumBus'(b) : SumBus'(b)) + SumBus'(sub);
 1850723     assign sum_sat = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
        
 1856704     always_comb begin
 1856704         case (cfg.op)
 1831304             OP_ADD, OP_SUB: acc_next = sum_sat;
 003132             OP_AND: acc_next = a & b;
 000910             OP_OR:  acc_next = a | b;
%000000             OP_XOR: acc_next = a ^ b;
 004161             OP_SRA: acc_next = a >>> b[SRA_W-1:0];
~1841627             OP_MIN: acc_next = (a < b) ? a : b;
~1843708             OP_MAX: acc_next = (a > b) ? a : b;
%000000             default: acc_next = '0;
                endcase
            end
        
            // accumulator updation
 265592     always_ff @(posedge clk or negedge rst_n) begin
 264544         if (!rst_n) acc <= '0;
 263984         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
