//      // verilator_coverage annotation
        // MAC PE
        module mac_pe import lyra::*;(
            // clk, reset, and enable
 2852400     input  logic    clk,
 007736     input  logic    rst_n,
 007736     input  logic    run_en,
            // config and data interconnects
 000971     input  MACCfg   cfg,
 964368     input  InputBus sample_in,
 058897     input  DataBus  n_in, e_in, s_in, w_in,
 059144     output DataBus  out
        );
        
 115770     DataBus a, b, c;
 059218     DataBus acc, acc_next;
        
            // sign extended inputs
 964368     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 19935656     always_comb begin
 19935656         case (cfg.sel_a)
 18145841             SRC_ZERO:   a = '0;
 005901             SRC_N:      a = n_in;
 010659             SRC_E:      a = e_in;
 001435             SRC_S:      a = s_in;
 022358             SRC_W:      a = w_in;
 1727412             SRC_SAMPLE: a = sample_x;
 010782             SRC_CONST:  a = const_x;
 011268             SRC_SELF:   a = acc;
%000000             default:    a = '0;
                endcase
 19935656         case (cfg.sel_b)
 18087403             SRC_ZERO:   b = '0;
 016879             SRC_N:      b = n_in;
 012974             SRC_E:      b = e_in;
 030815             SRC_S:      b = s_in;
 026940             SRC_W:      b = w_in;
 015278             SRC_SAMPLE: b = sample_x;
 1734306             SRC_CONST:  b = const_x;
 011061             SRC_SELF:   b = acc;
%000000             default:    b = '0;
                endcase
 19935656         case (cfg.sel_c)
 18916073             SRC_ZERO:   c = '0;
 028462             SRC_N:      c = n_in;
 012126             SRC_E:      c = e_in;
 018716             SRC_S:      c = s_in;
 017431             SRC_W:      c = w_in;
 890009             SRC_SAMPLE: c = sample_x;
 027156             SRC_CONST:  c = const_x;
 025683             SRC_SELF:   c = acc;
%000000             default:    c = '0;
                endcase
            end
        
 115770     InputBus a_in, b_in;
 057988     ProdBus  prod, shifted_prod;
 059268     SumBus   sum;
        
            // MAC saturation + multiplication logic
 19935656     always_comb begin
~19106506         if (!a[DATA_W-1] && (|a[DATA_W-2 : IN_W-1]))
%000000             a_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
~19935656         else if (a[DATA_W-1] && !(&a[DATA_W-2 : IN_W-1]))
%000000             a_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 19935656             a_in = InputBus'(a[IN_W-1:0]);
        
~19181218         if (!b[DATA_W-1] && (|b[DATA_W-2 : IN_W-1]))
 000007             b_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
~19935649         else if (b[DATA_W-1] && !(&b[DATA_W-2 : IN_W-1]))
%000000             b_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 19935649             b_in = InputBus'(b[IN_W-1:0]);
        
 19935656         prod = a_in * b_in;
 19935656         shifted_prod = prod >>> cfg.shift_v;
 19935656         sum = SumBus'(c) + SumBus'(shifted_prod);
~19935656         acc_next = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
            end
        
            // accumulator updation
 2860016     always_ff @(posedge clk or negedge rst_n) begin
 2829144         if (!rst_n) acc <= '0;
 2813672         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
