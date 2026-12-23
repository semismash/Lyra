//      // verilator_coverage annotation
        // ALU PE
        module alu_pe import lyra::*; (
            // clk, reset, and enable
 2909396     input  logic    clk,
 007768     input  logic    rst_n,
 007768     input  logic    run_en, // run enable for data register
            // config and data interconnects
 001049     input  ALUCfg   cfg,    // ALU config bus
 963492     input  InputBus sample_in, // input sample
 060138     input  DataBus  n_in, e_in, s_in, w_in,
 070555     output DataBus  out
        );
        
 102624     DataBus a, b;
 070965     DataBus acc, acc_next;
        
            // sign extended inputs
 963492     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 20334600     always_comb begin
 20334600         case (cfg.sel_a)
 18434499             SRC_ZERO: a = '0;
 050679             SRC_N: a = n_in;
 054924             SRC_E: a = e_in;
 018781             SRC_S: a = s_in;
 051194             SRC_W: a = w_in;
 1526247             SRC_SAMPLE: a = sample_x;
 086836             SRC_CONST: a = const_x;
 111440             SRC_SELF: a = acc;
%000000             default: a = '0;
                endcase
 20334600         case (cfg.sel_b)
 18455449             SRC_ZERO: b = '0;
 032994             SRC_N: b = n_in;
 062250             SRC_E: b = e_in;
 049905             SRC_S: b = s_in;
 037594             SRC_W: b = w_in;
 131858             SRC_SAMPLE: b = sample_x;
 1516075             SRC_CONST: b = const_x;
 048475             SRC_SELF: b = acc;
%000000             default: b = '0;
                endcase
            end
        
 000137     logic   sub;
 105751     SumBus  sum;
 105744     DataBus sum_sat;
        
            assign sub     = (cfg.op == OP_SUB);
            assign sum     = SumBus'(a) + (sub ? ~SumBus'(b) : SumBus'(b)) + SumBus'(sub);
 20315857     assign sum_sat = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
        
 20334600     always_comb begin
 20334600         case (cfg.op)
 18930591             OP_ADD, OP_SUB: acc_next = sum_sat;
 248906             OP_AND: acc_next = a & b;
 228689             OP_OR:  acc_next = a | b;
 231812             OP_XOR: acc_next = a ^ b;
 232749             OP_SRA: acc_next = a >>> b[SRA_W-1:0];
 19382304             OP_MIN: acc_next = (a < b) ? a : b;
 19550844             OP_MAX: acc_next = (a > b) ? a : b;
%000000             default: acc_next = '0;
                endcase
            end
        
            // accumulator updation
 2917104     always_ff @(posedge clk or negedge rst_n) begin
 2886068         if (!rst_n) acc <= '0;
 2870532         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
