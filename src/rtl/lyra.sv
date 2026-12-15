// lyra.sv - shared parameters, types and config layouts for Lyra
package lyra;

    // WIDTHS
    parameter int IN_W     = 8;               // sample, const and multiplier operand width
    parameter int DATA_W   = 16;              // register / link / accumulator width (chip default); modules should take their own DATA_W parameter; defaulting to this, so the FPGA instance can use 32
    parameter int OUT_W    = IN_W;            // result bus width (saturating narrow at the array edge)
    parameter int SHIFT_W  = $clog2(IN_W);    // max shift is IN_W - 1
    parameter int CONST_W  = IN_W;
    parameter int SEL_W    = 3;               // 8 operand sources
    parameter int ALU_OP_W = 4;

    typedef logic signed [IN_W - 1 : 0]   InputBus;
    typedef logic signed [DATA_W - 1 : 0] DataBus;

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
    typedef enum logic [ALU_OP_W - 1 : 0] {
        OP_PASS = 0,
        OP_ADD  = 1,
        OP_SUB  = 2,
        OP_AND  = 3,
        OP_OR   = 4,
        OP_XOR  = 5,
        OP_SRA  = 6,
        OP_MIN  = 7,
        OP_MAX  = 8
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
        ALUOp       op;       // 4
        InputSel    sel_a;    // 3
        InputSel    sel_b;    // 3
        logic signed [CONST_W - 1 : 0] const_v; // 8
    } ALUCfg;   // 18 bits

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