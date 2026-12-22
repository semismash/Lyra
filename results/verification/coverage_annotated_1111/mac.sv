//      // verilator_coverage annotation
        // MAC PE
        module mac_pe import lyra::*;(
            // clk, reset, and enable
 1755536     input  logic    clk,
 004636     input  logic    rst_n,
 004636     input  logic    run_en,
            // config and data interconnects
 001216     input  MACCfg   cfg,
 559964     input  InputBus sample_in,
 032962     input  DataBus  n_in, e_in, s_in, w_in,
 064612     output DataBus  out
        );
        
 119294     DataBus a, b, c;
 065357     DataBus acc, acc_next;
        
            // sign extended inputs
 559964     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 12270112     always_comb begin
 12270112         case (cfg.sel_a)
 9906168             SRC_ZERO:   a = '0;
 084369             SRC_N:      a = n_in;
 103714             SRC_E:      a = e_in;
 102420             SRC_S:      a = s_in;
 095530             SRC_W:      a = w_in;
 1840231             SRC_SAMPLE: a = sample_x;
 073586             SRC_CONST:  a = const_x;
 064094             SRC_SELF:   a = acc;
%000000             default:    a = '0;
                endcase
 12270112         case (cfg.sel_b)
 9899130             SRC_ZERO:   b = '0;
 131729             SRC_N:      b = n_in;
 044815             SRC_E:      b = e_in;
 079030             SRC_S:      b = s_in;
 053523             SRC_W:      b = w_in;
 098586             SRC_SAMPLE: b = sample_x;
 1866686             SRC_CONST:  b = const_x;
 096613             SRC_SELF:   b = acc;
%000000             default:    b = '0;
                endcase
 12270112         case (cfg.sel_c)
 10783411             SRC_ZERO:   c = '0;
 070183             SRC_N:      c = n_in;
 087093             SRC_E:      c = e_in;
 063828             SRC_S:      c = s_in;
 091595             SRC_W:      c = w_in;
 956221             SRC_SAMPLE: c = sample_x;
 098341             SRC_CONST:  c = const_x;
 119440             SRC_SELF:   c = acc;
%000000             default:    c = '0;
                endcase
            end
        
 118940     InputBus a_in, b_in;
 059457     ProdBus  prod, shifted_prod;
 065362     SumBus   sum;
        
            // MAC saturation + multiplication logic
 12270112     always_comb begin
 11320351         if (!a[DATA_W-1] && (|a[DATA_W-2 : IN_W-1]))
 013576             a_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
 12239377         else if (a[DATA_W-1] && !(&a[DATA_W-2 : IN_W-1]))
 017159             a_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 12239377             a_in = InputBus'(a[IN_W-1:0]);
        
~11414049         if (!b[DATA_W-1] && (|b[DATA_W-2 : IN_W-1]))
 007236             b_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
~12252805         else if (b[DATA_W-1] && !(&b[DATA_W-2 : IN_W-1]))
 010071             b_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 12252805             b_in = InputBus'(b[IN_W-1:0]);
        
 12270112         prod = a_in * b_in;
 12270112         shifted_prod = prod >>> cfg.shift_v;
 12270112         sum = SumBus'(c) + SumBus'(shifted_prod);
 12270112         acc_next = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
            end
        
            // accumulator updation
 1760112     always_ff @(posedge clk or negedge rst_n) begin
 1741604         if (!rst_n) acc <= '0;
 1732332         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
