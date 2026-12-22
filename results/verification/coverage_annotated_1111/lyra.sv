//      // verilator_coverage annotation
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
        
            // contexts, memory, records and schedule ISA (from the architecture spec)
        
            // CONTEXTS
            parameter int N_SLOTS  = 2;                                    // context slots per PE: 1, 2 or 4 (spec: 4 if the area fits, otherwise 2)
            parameter int SLOT_W   = (N_SLOTS > 1) ? $clog2(N_SLOTS) : 1;  // width of a per-PE select register / slot number (ceil(log2 N), min 1)
            parameter int NUM_PES  = ROWS * COLS;                          // PEs per cluster
            parameter int PE_IDX_W = (NUM_PES > 1) ? $clog2(NUM_PES) : 1;  // width of a PE index
            parameter int SW_VEC_W = NUM_PES * SLOT_W;                     // switch vector: one slot number per PE (PE0 in the MSBs)
            parameter int SW_BYTES = (SW_VEC_W <= 4) ? 1 : 2;              // switch is 1 byte at N = 2 (vvvv in the opcode byte), 2 bytes at N = 4
        
            // MEMORY AND RECORDS
            parameter int MEM_AW    = 8;                                   // address width of the instruction and config memory
            parameter int MEM_DEPTH = 2 ** MEM_AW;                         // 256 bytes
            parameter int MEM_W     = 8;                                   // byte-wide memory
            parameter int REC_BYTES = 3;                                   // stored size of one PE config record
            parameter int REC_W     = MEM_W * REC_BYTES;                   // 24 bits, first byte is the MSB
            typedef logic [REC_W - 1 : 0] Record;                          // 17-bit ALU or 20-bit MAC config sits right-aligned, the upper bits are ignored
            // note: MAX_CFG_W must be <= REC_W (check this in the module that unpacks a record)
        
            // SCHEDULE ISA (3-bit opcode in bits [7:5] of the first byte)
            parameter int OPC_W      = 3;
            parameter int WAIT_W     = 13;                                 // wait count: 1 to WAIT_MAX idle cycles
            parameter int WAIT_MAX   = 2 ** WAIT_W - 1;                    // 8191
            parameter int LD_SLOT_W  = 2;                                  // ldctx slot field width (010 ss pp X)
            parameter int LD_PE_W    = 2;                                  // ldctx PE field width
        
            typedef enum logic [OPC_W - 1 : 0] {
                OPC_END    = 0,    // 000 00000                  stop fetching, raise done
                OPC_WAIT   = 1,    // 001 hhhhh, llllllll        idle for n cycles after the fetch
                OPC_LDCTX  = 2,    // 010 ss pp X, then 3 record bytes
                OPC_SWITCH = 3,    // 011 X vvvv (N = 2), or 011 X 0000 then s0 s1 s2 s3 (N = 4)
                OPC_OUT    = 4,    // 100 X pp 00
                OPC_LOOP   = 5,    // reserved (deferred)
                OPC_LD     = 6,    // reserved (scaled version)
                OPC_ST     = 7     // reserved (scaled version)
            } Opcode;              // a reserved opcode is treated as end plus an error flag (proposed)
        
            // ------------------------------------------------------------------
            // INSTRUCTION FIELD INDEXES
            // Bit positions inside ONE instruction byte, written [HI:LO] with bit 0 the LSB, so a field is inst_byte[X_HI : X_LO]
            // or inst_byte[X_LO +: width]. "_BYTE" is which byte of the instruction holds the field (0 = the opcode byte).
            // Everything is derived from MEM_W, OPC_W and the field widths above.
        
            // opcode: always in byte 0
            parameter int OPC_HI = MEM_W - 1;                          // 7
            parameter int OPC_LO = MEM_W - OPC_W;                      // 5
        
            // wait:   001 hhhhh | llllllll        count = {byte0[WAIT_H_HI:WAIT_H_LO], byte1[WAIT_L_HI:WAIT_L_LO]}
            parameter int WAIT_H_BYTE = 0;
            parameter int WAIT_H_W    = WAIT_W - MEM_W;                // 5 bits of the count in byte 0
            parameter int WAIT_H_HI   = OPC_LO - 1;                    // 4
            parameter int WAIT_H_LO   = WAIT_H_HI - WAIT_H_W + 1;      // 0
            parameter int WAIT_L_BYTE = 1;
            parameter int WAIT_L_HI   = MEM_W - 1;                     // 7 (the whole second byte)
            parameter int WAIT_L_LO   = 0;
        
            // ldctx:  010 ss pp X, then REC_BYTES record bytes (the first record byte is byte LDCTX_REC_BYTE)
            // the ss and pp fields are fixed at LD_SLOT_W and LD_PE_W bits, use the low SLOT_W / PE_IDX_W bits of each
            parameter int LDCTX_SLOT_HI  = OPC_LO - 1;                 // 4
            parameter int LDCTX_SLOT_LO  = LDCTX_SLOT_HI - LD_SLOT_W + 1;  // 3
            parameter int LDCTX_PE_HI    = LDCTX_SLOT_LO - 1;          // 2
            parameter int LDCTX_PE_LO    = LDCTX_PE_HI - LD_PE_W + 1;  // 1
            parameter int LDCTX_X        = LDCTX_PE_LO - 1;            // 0, extra cluster byte follows when 1 (0 on the tapeout)
            parameter int LDCTX_REC_BYTE = 1;
        
            // switch: 011 X vvvv (N = 2, one byte), or 011 X 0000 | s0 s1 s2 s3 (N = 4, two bytes)
            // the vector is right-aligned in the byte that holds it, PE0 in the MSBs, so it goes straight to sw_vec
            parameter int SW_X        = OPC_LO - 1;                    // 4
            parameter int SW_VEC_BYTE = SW_BYTES - 1;                  // 0 at N = 2, 1 at N = 4
            parameter int SW_VEC_HI   = SW_VEC_W - 1;                  // 3 at N = 2, 7 at N = 4
            parameter int SW_VEC_LO   = 0;
        
            // out:    100 X pp 00
            parameter int OUT_PE_W = 2;                                // fixed field width, use the low PE_IDX_W bits
            parameter int OUT_X    = OPC_LO - 1;                       // 4
            parameter int OUT_PE_HI = OUT_X - 1;                       // 3
            parameter int OUT_PE_LO = OUT_PE_HI - OUT_PE_W + 1;        // 2
        
            // ------------------------------------------------------------------
        
            // max function (why does verilog not have a built in one :(( )
%000000     function automatic int max5(input int vals[5]);
%000000         int m = vals[0];
%000000         foreach (vals[i]) begin
%000000             if (vals[i] > m) m = vals[i];
                end
%000000         return m;
            endfunction
        
            // the widest instruction is ldctx: the opcode byte plus the record bytes (was REC_W alone, which gave a 3-byte buffer for a 4-byte instruction)
            localparam int MAX_INST_W_UNALIGNED = max5('{OPC_W, WAIT_W, LD_SLOT_W, LD_PE_W, LDCTX_REC_BYTE * MEM_W + REC_W});
            localparam int MAX_INST_W  = ((MAX_INST_W_UNALIGNED + MEM_AW - 1) / MEM_AW) * MEM_AW;  // used by buffer (rounded up to 8 bits, max width)
            localparam int NUM_INST_BUF_ELEMS = MAX_INST_W / MEM_AW;    // number of elements in buffer
            localparam int INST_PTR_W  = (NUM_INST_BUF_ELEMS > 1) ? $clog2(NUM_INST_BUF_ELEMS) : 1; // pointer to buffer
        
        endpackage
