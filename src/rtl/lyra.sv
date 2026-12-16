// lyra.sv - shared parameters, types and config layouts for Lyra
package lyra;

    // WIDTHS
    parameter int IN_W     = 8;               // sample, const and multiplier operand width

    `ifdef LYRA_FPGA
    parameter int DATA_W   = 32;              // register / link / accumulator width (FPGA build)
    `else
    parameter int DATA_W   = 16;              // register / link / accumulator width (chip build)
    `endif

    parameter int OUT_W    = IN_W;            // result bus width (saturating narrow at the array edge)
    parameter int SHIFT_W  = $clog2(IN_W);    // max shift is IN_W - 1
    parameter int CONST_W  = IN_W;
    parameter int SEL_W    = 3;               // 8 operand sources
    parameter int ALU_OP_W = 3;
    parameter int SRA_W    = $clog2(DATA_W);  // width of the SRA shift amount (low bits of B), 4 at 16-bit and 5 at 32-bit

    typedef logic signed [IN_W - 1 : 0]   InputBus;
    typedef logic signed [DATA_W - 1 : 0] DataBus;
    typedef logic signed [OUT_W - 1 : 0]  OutputBus;   // result bus type (saturating narrow of DataBus at the array edge)

    // ------------------------------------------------------------------
    typedef logic signed [DATA_W : 0]     SumBus;    // one extra bit so an add/sub overflow is visible before saturating
    typedef logic signed [2*IN_W - 1 : 0] ProdBus;   // exact IN_W x IN_W signed product (for the MAC)
    parameter DataBus DATA_MAX = DataBus'({1'b0, {(DATA_W - 1){1'b1}}});   // largest DataBus value
    parameter DataBus DATA_MIN = DataBus'({1'b1, {(DATA_W - 1){1'b0}}});   // smallest DataBus value
    // ------------------------------------------------------------------

    // ARRAY
    parameter int ROWS = 2;
    parameter int COLS = 2;

    parameter int SAMPLE_ALL  = 0;            // every PE can select SAMPLE
    parameter int SAMPLE_EDGE = 1;            // only edge PEs can select SAMPLE
    parameter int SAMPLE_PES  = SAMPLE_ALL;

    // PE Type (used for generation)
    typedef enum logic {
        PE_ALU = 0,
        PE_MAC = 1
    } PEType;

    // Encodings
    // an all-zero (reset) config is op 0 (OP_MAX) with SRC_ZERO on both operands, which outputs 0 for every op, so an unconfigured PE outputs 0
    typedef enum logic [ALU_OP_W - 1 : 0] {
        OP_ADD  = 0,
        OP_SUB  = 1,
        OP_AND  = 2,
        OP_OR   = 3,
        OP_XOR  = 4,
        OP_SRA  = 5,
        OP_MIN  = 6,
        OP_MAX  = 7
    } ALUOp;

    typedef enum logic [SEL_W - 1 : 0] {
        SRC_ZERO   = 0,
        SRC_N      = 1,
        SRC_E      = 2,
        SRC_S      = 3,
        SRC_W      = 4,
        SRC_SAMPLE = 5,
        SRC_CONST  = 6,
        SRC_SELF   = 7
    } InputSel;

    // Config layouts (first field is the MSB)
    typedef struct packed {
        ALUOp       op;       // 3 bits
        InputSel    sel_a;    // 3
        InputSel    sel_b;    // 3
        logic signed [CONST_W - 1 : 0] const_v; // 8
    } ALUCfg;   // 17 bits

    typedef struct packed {
        InputSel    sel_a;    // 3
        InputSel    sel_b;    // 3
        InputSel    sel_c;    // 3
        logic signed [CONST_W - 1 : 0] const_v; // 8
        logic [SHIFT_W - 1 : 0] shift_v;    // 3
    } MACCfg;    // 20 bits

    parameter int ALU_CFG_W = $bits(ALUCfg);
    parameter int MAC_CFG_W = $bits(MACCfg);
    parameter int MAX_CFG_W = (ALU_CFG_W > MAC_CFG_W) ? ALU_CFG_W : MAC_CFG_W;

endpackage