// control unit

module cu import lyra::*; #(
    // parameters
    parameter int R = ROWS,
    parameter int C = COLS,
    parameter int OUT_SEL_W = (R * C > 1) ? $clog2(R * C) : 1   // also the width of a PE index
) (
    // clock, reset, and other enable ports & outputs
    input  logic clk,   // clock
    input  logic rst_n, // reset
    input  logic run,                // level from the pin: PC starts at 0 when it rises, low freezes the CU
    output logic done,               // raised by end (or a reserved opcode), the array keeps running its last config
    input  logic active_slot_write,  // from the cluster: a record was written into a currently selected slot
    output logic flag,               // sticky: active_slot_write or a reserved opcode
    // ports from/to memory
    output  logic [MEM_AW - 1 : 0]      inst_addr, // instruction address from PC, goes to addr in mem.sv
    output  logic                       inst_re,   // read enable
    input   logic [MEM_W - 1 : 0]       inst_in,   // instruction from mem.sv dout, goes to buffer
    // ports to cluster(s)
    // config write
    output logic                    cfg_we,     // config write enable
    output logic [OUT_SEL_W-1:0]    cfg_pe,     // select which PE to write to
    output logic [SLOT_W-1:0]       cfg_slot,   // select which slot in which PE to write to
    output Record                   cfg_rec,    // config to be written into memory
    // config switch
    output logic                    sw_en,      // switch enable
    output logic [R*C*SLOT_W-1:0]   sw_vec,     // switch vector (for single cluster design, it only refers to the PE & its slot)
    // output sel
    output logic                    out_set,    // if output is to be set
    output logic [OUT_SEL_W-1:0]    out_pe      // PE to MUX the output from
);

    /*
        CU will contain this:
        1. PC with incrementor: For addressing the instruction memorwy
        2. Loader buffer: For loading 8-bit words into buffer per cycle. Uses feedback from FSM to clear/overwrite the buffer when inst/config detected
        3. FSM for matching: Constantly checks the buffer every cycle to see if it matches anything, and gives feedback to loader accordingly
        4. Ports: For input and output, input is with the inst memory (checks the instructions), output is to the PE clusters
    */

    logic [MEM_AW - 1 : 0] pc, pc_next; // program counter

    logic [MEM_AW - 1 : 0] load_buf [NUM_INST_BUF_ELEMS]; // loader buffer
    logic [INST_PTR_W - 1 : 0] buf_ptr; // pointer to loader buffer
    logic [MEM_AW - 1 : 0] cur_buf_sel; // currently selected buf element
    assign cur_buf_sel = load_buf[buf_ptr];

    logic [WAIT_W - 1 : 0] wait_buf; // WAIT instruction counter

    // PC incrementation & wait logic
    /* C: 
        Define a signal like pc_en which is always on except during run is low, or wait is enabled.4
        wait_buf is defined. as long as wait_buf is not full zero (~&wait_buf), pc is paused. a wait will set the wait_buf to wait value
        once wait_value is set, the CU first CHECKS if its zero in the cycle, and if not, it decrements it. it saturates down to zero. check happens every cycle
        (^^^ a wait of 0 would mean it would mean that its treated as a nop, and would be skipped with zero additional delay)
        waits will make inst_re low. make inst_addr always tied to PC regardless of other values (kind of like the direct index shit i did)
    */

    // Buffer Logic
    /* C:
        load_buf is the instruction buffer. rename it to inst_buf. rename buf_ptr to inst_buf_ptr.
        use a new signal called buf_ovr (buffer override). if its high, inst_buf_ptr is set to 0 and overwrites the first byte (clering the reast of the buffer is not required).
        if buf_ovr is low, inst_buf_ptr increments every cycle until it reaches the top of the buffer. if no ovr is set after that, then it saturates and flag is set.
        always write the new word to the slot in inst_buf selected by inst_buf_ptr
    */

    // FSM
    Opcode opcode;
    always_comb begin
        opcode = cur_buf_sel[OPC_HI : OPC_LO];
        
        // default output ports
        done = 1'b0;
        flag = 1'b0;
        inst_re = 1'b0;
        cfg_we = 1'b0;
        sw_en = 1'b0;
        out_set = 1'b0;

        // direct index from instructions
        cfg_pe = load_buf[LDCTX_PE_LO : LDCTX_PE_LO];
        cfg_slot = load_buf[LDCTX_SLOT_HI : LDCTX_PE_LO];
        sw_vec = load_buf[SW_VEC_HI : SW_VEC_LO];
        out_pe = load_buf[OUT_PE_HI : OUT_PE_LO];
        
        case (opcode)
            OPC_END: begin
                done = 1'b1;
            end
            OPC_WAIT: begin
            end
            OPC_LDCTX: begin
                cfg_we = 1'b1;
            end
            OPC_SWITCH: begin
                sw_en = 1'b1;
            end
            OPC_OUT: begin
                out_set = 1'b1;
            end
            default: begin
                flag = 1'b1;
            end
        endcase
    end


    always_ff @(posedge clk or negedge rst_n) begin
        // program counter logic
        if (!rst_n) begin
            pc <= 0;
        end else begin
            if (run) pc <= pc_next;
        end
    end

endmodule