// MAC PE
module mac_pe import lyra::*;(
    // clk, reset, and enable
    input  logic    clk,
    input  logic    rst_n,
    input  logic    run_en,
    // config and data interconnects
    input  MACCfg   cfg,
    input  InputBus sample_in,
    input  DataBus  n_in, e_in, s_in, w_in,
    output DataBus  out
);

    DataBus a, b, c;
    DataBus acc, acc_next;

    // sign extended inputs
    logic signed [DATA_W-1:0] sample_x, const_x;
    assign sample_x = DATA_W'(sample_in);
    assign const_x  = DATA_W'($signed(cfg.const_v));

    // input MUXing
    always_comb begin
        case (cfg.sel_a)
            SRC_ZERO:   a = '0;
            SRC_N:      a = n_in;
            SRC_E:      a = e_in;
            SRC_S:      a = s_in;
            SRC_W:      a = w_in;
            SRC_SAMPLE: a = sample_x;
            SRC_CONST:  a = const_x;
            SRC_SELF:   a = acc;
            default:    a = '0;
        endcase
        case (cfg.sel_b)
            SRC_ZERO:   b = '0;
            SRC_N:      b = n_in;
            SRC_E:      b = e_in;
            SRC_S:      b = s_in;
            SRC_W:      b = w_in;
            SRC_SAMPLE: b = sample_x;
            SRC_CONST:  b = const_x;
            SRC_SELF:   b = acc;
            default:    b = '0;
        endcase
        case (cfg.sel_c)
            SRC_ZERO:   c = '0;
            SRC_N:      c = n_in;
            SRC_E:      c = e_in;
            SRC_S:      c = s_in;
            SRC_W:      c = w_in;
            SRC_SAMPLE: c = sample_x;
            SRC_CONST:  c = const_x;
            SRC_SELF:   c = acc;
            default:    c = '0;
        endcase
    end

    InputBus a_in, b_in;
    ProdBus  prod, shifted_prod;
    SumBus   sum;

    // MAC saturation + multiplication logic
    always_comb begin
        if (!a[DATA_W-1] && (|a[DATA_W-2 : IN_W-1]))
            a_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
        else if (a[DATA_W-1] && !(&a[DATA_W-2 : IN_W-1]))
            a_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
        else
            a_in = InputBus'(a[IN_W-1:0]);

        if (!b[DATA_W-1] && (|b[DATA_W-2 : IN_W-1]))
            b_in = InputBus'({1'b0, {(IN_W-1){1'b1}}});
        else if (b[DATA_W-1] && !(&b[DATA_W-2 : IN_W-1]))
            b_in = InputBus'({1'b1, {(IN_W-1){1'b0}}});
        else
            b_in = InputBus'(b[IN_W-1:0]);

        prod = a_in * b_in;
        shifted_prod = prod >>> cfg.shift_v;
        sum = SumBus'(c) + SumBus'(shifted_prod);
        acc_next = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;
    end

    // accumulator updation
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) acc <= '0;
        else if (run_en) acc <= acc_next;
    end

    assign out = acc;

endmodule
