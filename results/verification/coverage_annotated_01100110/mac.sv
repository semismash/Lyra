//      // verilator_coverage annotation
        // MAC PE
        module mac_pe import lyra::*;(
            // clk, reset, and enable
 142452     input  logic    clk,
 000180     input  logic    rst_n,
 000180     input  logic    run_en,
            // config and data interconnects
~000017     input  MACCfg   cfg,
 002160     input  InputBus sample_in,
 001357     input  DataBus  n_in, e_in, s_in, w_in,
 000774     output DataBus  out
        );
        
 000710     DataBus a, b, c;
 000776     DataBus acc, acc_next;
        
            // sign extended inputs
~002160     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 996344     always_comb begin
 996344         case (cfg.sel_a)
 972869             SRC_ZERO:   a = '0;
 000633             SRC_N:      a = n_in;
 000703             SRC_E:      a = e_in;
%000000             SRC_S:      a = s_in;
 009613             SRC_W:      a = w_in;
 012386             SRC_SAMPLE: a = sample_x;
%000000             SRC_CONST:  a = const_x;
 000140             SRC_SELF:   a = acc;
%000000             default:    a = '0;
                endcase
 996344         case (cfg.sel_b)
 968435             SRC_ZERO:   b = '0;
 000140             SRC_N:      b = n_in;
 000633             SRC_E:      b = e_in;
 000703             SRC_S:      b = s_in;
%000000             SRC_W:      b = w_in;
%000000             SRC_SAMPLE: b = sample_x;
 021999             SRC_CONST:  b = const_x;
 004434             SRC_SELF:   b = acc;
%000000             default:    b = '0;
                endcase
 996344         case (cfg.sel_c)
 968882             SRC_ZERO:   c = '0;
%000000             SRC_N:      c = n_in;
 000633             SRC_E:      c = e_in;
 000703             SRC_S:      c = s_in;
 000140             SRC_W:      c = w_in;
 006662             SRC_SAMPLE: c = sample_x;
%000000             SRC_CONST:  c = const_x;
 019324             SRC_SELF:   c = acc;
%000000             default:    c = '0;
                endcase
            end
        
 000217     InputBus a_in, b_in;
 000111     ProdBus  prod, shifted_prod;
 000777     SumBus   sum;
        
            // MAC saturation + multiplication logic
 996344     always_comb begin
 982868         if (!a[DATA_W-1] && (|a[DATA_W-2 : IN_W-1]))
 004961             a_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
 986385         else if (a[DATA_W-1] && !(&a[DATA_W-2 : IN_W-1]))
 004998             a_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 986385             a_in = InputBus'(a[IN_W-1:0]);
        
~993395         if (!b[DATA_W-1] && (|b[DATA_W-2 : IN_W-1]))
 000157             b_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
~995991         else if (b[DATA_W-1] && !(&b[DATA_W-2 : IN_W-1]))
 000196             b_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 995991             b_in = InputBus'(b[IN_W-1:0]);
        
 996344         prod = a_in * b_in;
 996344         shifted_prod = prod >>> cfg.shift_v;
 996344         sum = SumBus'(c) + SumBus'(shifted_prod);
 996344         acc_next = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
            end
        
            // accumulator updation
 142572     always_ff @(posedge clk or negedge rst_n) begin
 141888         if (!rst_n) acc <= '0;
 141528         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
