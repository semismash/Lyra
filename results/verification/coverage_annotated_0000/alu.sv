//      // verilator_coverage annotation
        // ALU PE
        module alu_pe import lyra::*; (
            // clk, reset, and enable
 1615356     input  logic    clk,
 004076     input  logic    rst_n,
 004076     input  logic    run_en, // run enable for data register
            // config and data interconnects
 001144     input  ALUCfg   cfg,    // ALU config bus
 503904     input  InputBus sample_in, // input sample
 035960     input  DataBus  n_in, e_in, s_in, w_in,
 071304     output DataBus  out
        );
        
 104340     DataBus a, b;
 071696     DataBus acc, acc_next;
        
            // sign extended inputs
 503904     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 11291100     always_comb begin
 11291100         case (cfg.sel_a)
 8987828             SRC_ZERO: a = '0;
 129036             SRC_N: a = n_in;
 152073             SRC_E: a = e_in;
 105536             SRC_S: a = s_in;
 092853             SRC_W: a = w_in;
 1581090             SRC_SAMPLE: a = sample_x;
 114646             SRC_CONST: a = const_x;
 128038             SRC_SELF: a = acc;
%000000             default: a = '0;
                endcase
 11291100         case (cfg.sel_b)
 9000534             SRC_ZERO: b = '0;
 121513             SRC_N: b = n_in;
 105683             SRC_E: b = e_in;
 113639             SRC_S: b = s_in;
 112454             SRC_W: b = w_in;
 129561             SRC_SAMPLE: b = sample_x;
 1610689             SRC_CONST: b = const_x;
 097027             SRC_SELF: b = acc;
%000000             default: b = '0;
                endcase
            end
        
 000168     logic   sub;
 107397     SumBus  sum;
 107393     DataBus sum_sat;
        
            assign sub     = (cfg.op == OP_SUB);
            assign sum     = SumBus'(a) + (sub ? ~SumBus'(b) : SumBus'(b)) + SumBus'(sub);
 11279288     assign sum_sat = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
        
 11291100     always_comb begin
 11291100         case (cfg.op)
 9477606             OP_ADD, OP_SUB: acc_next = sum_sat;
 313672             OP_AND: acc_next = a & b;
 302596             OP_OR:  acc_next = a | b;
 291788             OP_XOR: acc_next = a ^ b;
 294946             OP_SRA: acc_next = a >>> b[SRA_W-1:0];
 10282584             OP_MIN: acc_next = (a < b) ? a : b;
 10414865             OP_MAX: acc_next = (a > b) ? a : b;
%000000             default: acc_next = '0;
                endcase
            end
        
            // accumulator updation
 1619376     always_ff @(posedge clk or negedge rst_n) begin
 1603104         if (!rst_n) acc <= '0;
 1594952         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
