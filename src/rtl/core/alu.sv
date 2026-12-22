// ALU PE
module alu_pe import lyra::*; (
    // clk, reset, and enable
    input  logic    clk,
    input  logic    rst_n,
    input  logic    run_en, // run enable for data register
    // config and data interconnects
    input  ALUCfg   cfg,    // ALU config bus
    input  InputBus sample_in, // input sample
    input  DataBus  n_in, e_in, s_in, w_in,
    output DataBus  out
);

    DataBus a, b;
    DataBus acc, acc_next;

    // sign extended inputs
    logic signed [DATA_W-1:0] sample_x, const_x;
    assign sample_x = DATA_W'(sample_in);
    assign const_x  = DATA_W'($signed(cfg.const_v));

    // input MUXing
    always_comb begin
        case (cfg.sel_a)
            SRC_ZERO: a = '0;
            SRC_N: a = n_in;
            SRC_E: a = e_in;
            SRC_S: a = s_in;
            SRC_W: a = w_in;
            SRC_SAMPLE: a = sample_x;
            SRC_CONST: a = const_x;
            SRC_SELF: a = acc;
            default: a = '0;
        endcase
        case (cfg.sel_b)
            SRC_ZERO: b = '0;
            SRC_N: b = n_in;
            SRC_E: b = e_in;
            SRC_S: b = s_in;
            SRC_W: b = w_in;
            SRC_SAMPLE: b = sample_x;
            SRC_CONST: b = const_x;
            SRC_SELF: b = acc;
            default: b = '0;
        endcase
    end

    logic   sub;
    SumBus  sum;
    DataBus sum_sat;

    assign sub     = (cfg.op == OP_SUB);
    assign sum     = SumBus'(a) + (sub ? ~SumBus'(b) : SumBus'(b)) + SumBus'(sub);
    assign sum_sat = (sum[DATA_W] == sum[DATA_W-1]) ? DataBus'(sum[DATA_W-1:0]) : sum[DATA_W] ? DATA_MIN : DATA_MAX;

    always_comb begin
        case (cfg.op)
            OP_ADD, OP_SUB: acc_next = sum_sat;
            OP_AND: acc_next = a & b;
            OP_OR:  acc_next = a | b;
            OP_XOR: acc_next = a ^ b;
            OP_SRA: acc_next = a >>> b[SRA_W-1:0];
            OP_MIN: acc_next = (a < b) ? a : b;
            OP_MAX: acc_next = (a > b) ? a : b;
            default: acc_next = '0;
        endcase
    end

    // accumulator updation
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) acc <= '0;
        else if (run_en) acc <= acc_next;
    end

    assign out = acc;

endmodule
