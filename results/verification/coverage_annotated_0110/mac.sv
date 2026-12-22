//      // verilator_coverage annotation
        // MAC PE
        module mac_pe import lyra::*;(
            // clk, reset, and enable
 841988     input  logic    clk,
 002166     input  logic    rst_n,
 002166     input  logic    run_en,
            // config and data interconnects
 000613     input  MACCfg   cfg,
 265866     input  InputBus sample_in,
 018200     input  DataBus  n_in, e_in, s_in, w_in,
 032444     output DataBus  out
        );
        
 060644     DataBus a, b, c;
 032750     DataBus acc, acc_next;
        
            // sign extended inputs
 265866     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 5885202     always_comb begin
 5885202         case (cfg.sel_a)
 4672249             SRC_ZERO:   a = '0;
 061370             SRC_N:      a = n_in;
 066743             SRC_E:      a = e_in;
 037569             SRC_S:      a = s_in;
 024699             SRC_W:      a = w_in;
 941702             SRC_SAMPLE: a = sample_x;
 049326             SRC_CONST:  a = const_x;
 031544             SRC_SELF:   a = acc;
%000000             default:    a = '0;
                endcase
 5885202         case (cfg.sel_b)
 4662021             SRC_ZERO:   b = '0;
 058683             SRC_N:      b = n_in;
 022646             SRC_E:      b = e_in;
 042862             SRC_S:      b = s_in;
 044163             SRC_W:      b = w_in;
 053611             SRC_SAMPLE: b = sample_x;
 953275             SRC_CONST:  b = const_x;
 047941             SRC_SELF:   b = acc;
%000000             default:    b = '0;
                endcase
 5885202         case (cfg.sel_c)
 5104355             SRC_ZERO:   c = '0;
 045419             SRC_N:      c = n_in;
 060361             SRC_E:      c = e_in;
 042824             SRC_S:      c = s_in;
 032797             SRC_W:      c = w_in;
 474783             SRC_SAMPLE: c = sample_x;
 049816             SRC_CONST:  c = const_x;
 074847             SRC_SELF:   c = acc;
%000000             default:    c = '0;
                endcase
            end
        
 060327     InputBus a_in, b_in;
 029739     ProdBus  prod, shifted_prod;
 032784     SumBus   sum;
        
            // MAC saturation + multiplication logic
 5885202     always_comb begin
 5394034         if (!a[DATA_W-1] && (|a[DATA_W-2 : IN_W-1]))
 008164             a_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
 5871490         else if (a[DATA_W-1] && !(&a[DATA_W-2 : IN_W-1]))
 005548             a_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 5871490             a_in = InputBus'(a[IN_W-1:0]);
        
~5425988         if (!b[DATA_W-1] && (|b[DATA_W-2 : IN_W-1]))
 004458             b_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
 5876484         else if (b[DATA_W-1] && !(&b[DATA_W-2 : IN_W-1]))
 004260             b_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 5876484             b_in = InputBus'(b[IN_W-1:0]);
        
 5885202         prod = a_in * b_in;
 5885202         shifted_prod = prod >>> cfg.shift_v;
 5885202         sum = SumBus'(c) + SumBus'(shifted_prod);
 5885202         acc_next = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
            end
        
            // accumulator updation
 844124     always_ff @(posedge clk or negedge rst_n) begin
 835478         if (!rst_n) acc <= '0;
 831146         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
