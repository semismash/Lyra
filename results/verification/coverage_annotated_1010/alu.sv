//      // verilator_coverage annotation
        // ALU PE
        module alu_pe import lyra::*; (
            // clk, reset, and enable
 859456     input  logic    clk,
 002166     input  logic    rst_n,
 002166     input  logic    run_en, // run enable for data register
            // config and data interconnects
 000577     input  ALUCfg   cfg,    // ALU config bus
 269870     input  InputBus sample_in, // input sample
~031468     input  DataBus  n_in, e_in, s_in, w_in,
 036646     output DataBus  out
        );
        
 052664     DataBus a, b;
 036978     DataBus acc, acc_next;
        
            // sign extended inputs
 269870     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 6007478     always_comb begin
 6007478         case (cfg.sel_a)
 4840124             SRC_ZERO: a = '0;
 060011             SRC_N: a = n_in;
 077022             SRC_E: a = e_in;
 051048             SRC_S: a = s_in;
 063994             SRC_W: a = w_in;
 787877             SRC_SAMPLE: a = sample_x;
 049626             SRC_CONST: a = const_x;
 077776             SRC_SELF: a = acc;
%000000             default: a = '0;
                endcase
 6007478         case (cfg.sel_b)
 4840631             SRC_ZERO: b = '0;
 041441             SRC_N: b = n_in;
 034928             SRC_E: b = e_in;
 052744             SRC_S: b = s_in;
 087106             SRC_W: b = w_in;
 094047             SRC_SAMPLE: b = sample_x;
 778963             SRC_CONST: b = const_x;
 077618             SRC_SELF: b = acc;
%000000             default: b = '0;
                endcase
            end
        
 000107     logic   sub;
 054988     SumBus  sum;
 054984     DataBus sum_sat;
        
            assign sub     = (cfg.op == OP_SUB);
            assign sum     = SumBus'(a) + (sub ? ~SumBus'(b) : SumBus'(b)) + SumBus'(sub);
 5995513     assign sum_sat = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
        
 6007478     always_comb begin
 6007478         case (cfg.op)
 5146416             OP_ADD, OP_SUB: acc_next = sum_sat;
 137576             OP_AND: acc_next = a & b;
 145092             OP_OR:  acc_next = a | b;
 140375             OP_XOR: acc_next = a ^ b;
 132479             OP_SRA: acc_next = a >>> b[SRA_W-1:0];
 5480650             OP_MIN: acc_next = (a < b) ? a : b;
 5550681             OP_MAX: acc_next = (a > b) ? a : b;
%000000             default: acc_next = '0;
                endcase
            end
        
            // accumulator updation
 861592     always_ff @(posedge clk or negedge rst_n) begin
 852946         if (!rst_n) acc <= '0;
 848614         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
