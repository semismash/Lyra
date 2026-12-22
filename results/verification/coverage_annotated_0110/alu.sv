//      // verilator_coverage annotation
        // ALU PE
        module alu_pe import lyra::*; (
            // clk, reset, and enable
 841988     input  logic    clk,
 002166     input  logic    rst_n,
 002166     input  logic    run_en, // run enable for data register
            // config and data interconnects
 000582     input  ALUCfg   cfg,    // ALU config bus
 265866     input  InputBus sample_in, // input sample
 016968     input  DataBus  n_in, e_in, s_in, w_in,
 036349     output DataBus  out
        );
        
 052628     DataBus a, b;
 036741     DataBus acc, acc_next;
        
            // sign extended inputs
 265866     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 5885202     always_comb begin
 5885202         case (cfg.sel_a)
 4777247             SRC_ZERO: a = '0;
 045772             SRC_N: a = n_in;
 040756             SRC_E: a = e_in;
 029108             SRC_S: a = s_in;
 043935             SRC_W: a = w_in;
 789264             SRC_SAMPLE: a = sample_x;
 072842             SRC_CONST: a = const_x;
 086278             SRC_SELF: a = acc;
%000000             default: a = '0;
                endcase
 5885202         case (cfg.sel_b)
 4779251             SRC_ZERO: b = '0;
 047160             SRC_N: b = n_in;
 052048             SRC_E: b = e_in;
 046915             SRC_S: b = s_in;
 031899             SRC_W: b = w_in;
 093918             SRC_SAMPLE: b = sample_x;
 758813             SRC_CONST: b = const_x;
 075198             SRC_SELF: b = acc;
%000000             default: b = '0;
                endcase
            end
        
 000092     logic   sub;
 054710     SumBus  sum;
 054706     DataBus sum_sat;
        
            assign sub     = (cfg.op == OP_SUB);
            assign sum     = SumBus'(a) + (sub ? ~SumBus'(b) : SumBus'(b)) + SumBus'(sub);
 5873241     assign sum_sat = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
        
 5885202     always_comb begin
 5885202         case (cfg.op)
 5058225             OP_ADD, OP_SUB: acc_next = sum_sat;
 136567             OP_AND: acc_next = a & b;
 140243             OP_OR:  acc_next = a | b;
 155783             OP_XOR: acc_next = a ^ b;
 142109             OP_SRA: acc_next = a >>> b[SRA_W-1:0];
 5366844             OP_MIN: acc_next = (a < b) ? a : b;
 5449441             OP_MAX: acc_next = (a > b) ? a : b;
%000000             default: acc_next = '0;
                endcase
            end
        
            // accumulator updation
 844124     always_ff @(posedge clk or negedge rst_n) begin
 835478         if (!rst_n) acc <= '0;
 831146         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
