package lyra;

    parameter int ROWS = 2;
    parameter int COLS = 2;
    parameter int IN_W = 8;
    parameter int DATA_W = 16;
    parameter int SHIFT_W = $clog2(IN_W);

    typedef logic [IN_W - 1 : 0] InputBus;
    typedef logic [DATA_W - 1 : 0] DataBus;

    parameter int ALU_SEL_W = 4;
    typedef enum logic [ALU_SEL_W - 1 : 0] {
        ADD, SUB, 
    } ALUSel;

endpackage