//      // verilator_coverage annotation
        // ALU PE
        module alu_pe import lyra::*; (
            // clk, reset, and enable
 142452     input  logic    clk,
 000180     input  logic    rst_n,
 000180     input  logic    run_en, // run enable for data register
            // config and data interconnects
~000018     input  ALUCfg   cfg,    // ALU config bus
 002160     input  InputBus sample_in, // input sample
 000780     input  DataBus  n_in, e_in, s_in, w_in,
 000803     output DataBus  out
        );
        
 000803     DataBus a, b;
 000817     DataBus acc, acc_next;
        
            // sign extended inputs
~002160     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 996344     always_comb begin
 996344         case (cfg.sel_a)
 969595             SRC_ZERO: a = '0;
%000000             SRC_N: a = n_in;
 000689             SRC_E: a = e_in;
%000000             SRC_S: a = s_in;
%000000             SRC_W: a = w_in;
 002228             SRC_SAMPLE: a = sample_x;
 001708             SRC_CONST: a = const_x;
 022124             SRC_SELF: a = acc;
%000000             default: a = '0;
                endcase
 996344         case (cfg.sel_b)
 973306             SRC_ZERO: b = '0;
%000000             SRC_N: b = n_in;
%000000             SRC_E: b = e_in;
 001708             SRC_S: b = s_in;
%000000             SRC_W: b = w_in;
 021330             SRC_SAMPLE: b = sample_x;
%000000             SRC_CONST: b = const_x;
%000000             SRC_SELF: b = acc;
%000000             default: b = '0;
                endcase
            end
        
%000000     logic   sub;
 000820     SumBus  sum;
 000817     DataBus sum_sat;
        
            assign sub     = (cfg.op == OP_SUB);
            assign sum     = SumBus'(a) + (sub ? ~SumBus'(b) : SumBus'(b)) + SumBus'(sub);
 987336     assign sum_sat = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
        
 996344     always_comb begin
 996344         case (cfg.op)
 993425             OP_ADD, OP_SUB: acc_next = sum_sat;
%000000             OP_AND: acc_next = a & b;
%000000             OP_OR:  acc_next = a | b;
 000689             OP_XOR: acc_next = a ^ b;
%000000             OP_SRA: acc_next = a >>> b[SRA_W-1:0];
~985807             OP_MIN: acc_next = (a < b) ? a : b;
~981155             OP_MAX: acc_next = (a > b) ? a : b;
%000000             default: acc_next = '0;
                endcase
            end
        
            // accumulator updation
 142572     always_ff @(posedge clk or negedge rst_n) begin
 141888         if (!rst_n) acc <= '0;
 141528         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
