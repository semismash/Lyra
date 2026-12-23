//      // verilator_coverage annotation
        // MAC PE
        module mac_pe import lyra::*;(
            // clk, reset, and enable
 2909396     input  logic    clk,
 007768     input  logic    rst_n,
 007768     input  logic    run_en,
            // config and data interconnects
 001075     input  MACCfg   cfg,
 963492     input  InputBus sample_in,
 070555     input  DataBus  n_in, e_in, s_in, w_in,
 060138     output DataBus  out
        );
        
 117170     DataBus a, b, c;
 060247     DataBus acc, acc_next;
        
            // sign extended inputs
 963492     logic signed [DATA_W-1:0] sample_x, const_x;
            assign sample_x = DATA_W'(sample_in);
            assign const_x  = DATA_W'($signed(cfg.const_v));
        
            // input MUXing
 20334600     always_comb begin
 20334600         case (cfg.sel_a)
 18256316             SRC_ZERO:   a = '0;
 029991             SRC_N:      a = n_in;
 063765             SRC_E:      a = e_in;
 038318             SRC_S:      a = s_in;
 060754             SRC_W:      a = w_in;
 1783479             SRC_SAMPLE: a = sample_x;
 041806             SRC_CONST:  a = const_x;
 060171             SRC_SELF:   a = acc;
%000000             default:    a = '0;
                endcase
 20334600         case (cfg.sel_b)
 18250534             SRC_ZERO:   b = '0;
 040179             SRC_N:      b = n_in;
 067865             SRC_E:      b = e_in;
 056191             SRC_S:      b = s_in;
 034180             SRC_W:      b = w_in;
 030045             SRC_SAMPLE: b = sample_x;
 1799824             SRC_CONST:  b = const_x;
 055782             SRC_SELF:   b = acc;
%000000             default:    b = '0;
                endcase
 20334600         case (cfg.sel_c)
 19079136             SRC_ZERO:   c = '0;
 071161             SRC_N:      c = n_in;
 040400             SRC_E:      c = e_in;
 040994             SRC_S:      c = s_in;
 037650             SRC_W:      c = w_in;
 884263             SRC_SAMPLE: c = sample_x;
 080929             SRC_CONST:  c = const_x;
 100067             SRC_SELF:   c = acc;
%000000             default:    c = '0;
                endcase
            end
        
 116800     InputBus a_in, b_in;
 057816     ProdBus  prod, shifted_prod;
 060260     SumBus   sum;
        
            // MAC saturation + multiplication logic
 20334600     always_comb begin
 19441532         if (!a[DATA_W-1] && (|a[DATA_W-2 : IN_W-1]))
 005052             a_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
 20321175         else if (a[DATA_W-1] && !(&a[DATA_W-2 : IN_W-1]))
 008373             a_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 20321175             a_in = InputBus'(a[IN_W-1:0]);
        
~19562311         if (!b[DATA_W-1] && (|b[DATA_W-2 : IN_W-1]))
 000763             b_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
 20331607         else if (b[DATA_W-1] && !(&b[DATA_W-2 : IN_W-1]))
 002230             b_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
                else
 20331607             b_in = InputBus'(b[IN_W-1:0]);
        
 20334600         prod = a_in * b_in;
 20334600         shifted_prod = prod >>> cfg.shift_v;
 20334600         sum = SumBus'(c) + SumBus'(shifted_prod);
 20334600         acc_next = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
            end
        
            // accumulator updation
 2917104     always_ff @(posedge clk or negedge rst_n) begin
 2886068         if (!rst_n) acc <= '0;
 2870532         else if (run_en) acc <= acc_next;
            end
        
            assign out = acc;
        
        endmodule
        
