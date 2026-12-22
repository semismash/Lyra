//      // verilator_coverage annotation
        // MAC PE
        module mac_pe import lyra::*;(
            // clk, reset, and enable
 859456     input  logic    clk,
 002166     input  logic    rst_n,
 002166     input  logic    run_en,
            // config and data interconnects
 000621     input  MACCfg   cfg,
 269870     input  InputBus sample_in,
~036646     input  DataBus  n_in, e_in, s_in, w_in,
 031468     output DataBus  out
        );
        
 060476     DataBus a, b, c;
 031728     DataBus acc, acc_next;
        
            // sign extended inputs
 269870     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 6007478     always_comb begin
 6007478         case (cfg.sel_a)
 4738302             SRC_ZERO:   a = '0;
 061797             SRC_N:      a = n_in;
 058253             SRC_E:      a = e_in;
 045114             SRC_S:      a = s_in;
 085917             SRC_W:      a = w_in;
 921272             SRC_SAMPLE: a = sample_x;
 043292             SRC_CONST:  a = const_x;
 053531             SRC_SELF:   a = acc;
%000000             default:    a = '0;
                endcase
 6007478         case (cfg.sel_b)
 4731604             SRC_ZERO:   b = '0;
 041455             SRC_N:      b = n_in;
 072139             SRC_E:      b = e_in;
 059715             SRC_S:      b = s_in;
 058473             SRC_W:      b = w_in;
 044996             SRC_SAMPLE: b = sample_x;
 932576             SRC_CONST:  b = const_x;
 066520             SRC_SELF:   b = acc;
%000000             default:    b = '0;
                endcase
 6007478         case (cfg.sel_c)
 5170816             SRC_ZERO:   c = '0;
 061056             SRC_N:      c = n_in;
 034677             SRC_E:      c = e_in;
 050681             SRC_S:      c = s_in;
 057087             SRC_W:      c = w_in;
 475742             SRC_SAMPLE: c = sample_x;
 067469             SRC_CONST:  c = const_x;
 089950             SRC_SELF:   c = acc;
%000000             default:    c = '0;
                endcase
            end
        
 060133     InputBus a_in, b_in;
 029465     ProdBus  prod, shifted_prod;
 031730     SumBus   sum;
        
            // MAC saturation + multiplication logic
 6007478     always_comb begin
 5501665         if (!a[DATA_W-1] && (|a[DATA_W-2 : IN_W-1]))
 013969             a_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
 5981090         else if (a[DATA_W-1] && !(&a[DATA_W-2 : IN_W-1]))
 012419             a_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 5981090             a_in = InputBus'(a[IN_W-1:0]);
        
 5569748         if (!b[DATA_W-1] && (|b[DATA_W-2 : IN_W-1]))
 005466             b_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
~5998921         else if (b[DATA_W-1] && !(&b[DATA_W-2 : IN_W-1]))
 003091             b_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 5998921             b_in = InputBus'(b[IN_W-1:0]);
        
 6007478         prod = a_in * b_in;
 6007478         shifted_prod = prod >>> cfg.shift_v;
 6007478         sum = SumBus'(c) + SumBus'(shifted_prod);
 6007478         acc_next = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
            end
        
            // accumulator updation
 861592     always_ff @(posedge clk or negedge rst_n) begin
 852946         if (!rst_n) acc <= '0;
 848614         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
