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
        
            // ---------------- [scaled] ----------------
            // ARRAY
            // the array size can be overridden at build time (-DLYRA_ROWS=2 -DLYRA_COLS=4 ...), the defaults are the tapeout values.
            // A cluster is a block of 4 PEs (2x2) used only as a config address: the PEs of the whole array are connected as one
            // flat mesh. With more than 4 PEs ROWS and COLS must both be even; up to 4 PEs the array is a single cluster of any shape.
            `ifdef LYRA_ROWS
            parameter int ROWS = `LYRA_ROWS;
            `else
            parameter int ROWS = 2;
            `endif
            `ifdef LYRA_COLS
            parameter int COLS = `LYRA_COLS;
            `else
            parameter int COLS = 4;
            `endif
            // ------------------------------------------
        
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
            // ---------------- [scaled] ----------------
            `ifdef LYRA_NSLOTS
            parameter int N_SLOTS  = `LYRA_NSLOTS;                         // context slots per PE: 1, 2 or 4 (build override)
            `else
            parameter int N_SLOTS  = 2;                                    // context slots per PE: 1, 2 or 4 (spec: 4 if the area fits, otherwise 2)
            `endif
            // ------------------------------------------
            parameter int SLOT_W   = (N_SLOTS > 1) ? $clog2(N_SLOTS) : 1;  // width of a per-PE select register / slot number (ceil(log2 N), min 1)
            parameter int NUM_PES  = ROWS * COLS;                          // PEs in the array
            parameter int PE_IDX_W = (NUM_PES > 1) ? $clog2(NUM_PES) : 1;  // width of a PE index
            parameter int SW_VEC_W = NUM_PES * SLOT_W;                     // switch vector: one slot number per PE (PE0 in the MSBs)
            // ---------------- [scaled] ----------------
            // switch: 1 byte when the vector fits in the opcode byte's low 4 bits (vvvv), otherwise the opcode byte plus ceil(SW_VEC_W / 8)
            // vector bytes, streamed in PE order. Same as before up to 8 bits (N = 2 with 4 PEs: 1 byte, N = 4 with 4 PEs: 2 bytes)
            parameter int SW_BYTES = (SW_VEC_W <= 4) ? 1 : 1 + (SW_VEC_W + 7) / 8;
        
            // CLUSTERS: a cluster is 2x2 PEs, addressed by the CLUSTER register of the CU (ldctx and out use it, switch does not)
            parameter int CL_ROWS      = 2;                                // PEs per cluster, vertically
            parameter int CL_COLS      = 2;                                // PEs per cluster, horizontally
            parameter int PES_PER_CL   = CL_ROWS * CL_COLS;                // 4, the pp field of ldctx and out is 2 bits
            parameter bit MULTI_CL     = (NUM_PES > PES_PER_CL);           // more than one cluster: the CLUSTER opcode exists
            parameter int NUM_CL       = MULTI_CL ? NUM_PES / PES_PER_CL : 1;
            parameter int CL_W         = (NUM_CL > 1) ? $clog2(NUM_CL) : 1;
        
            // PE address as the CU sends it to the cluster: {cluster, pe in cluster}. With a single cluster it is just the PE index
            // (row-major, r * COLS + c). Clusters are numbered row-major over the array of clusters, the PEs of a cluster row-major in it.
 86630031     function automatic int pe_addr(input int r, input int c);
~86630031         if (!MULTI_CL) return r * COLS + c;
 86630031         return (((r / CL_ROWS) * (COLS / CL_COLS) + (c / CL_COLS)) * PES_PER_CL) + (r % CL_ROWS) * CL_COLS + (c % CL_COLS);
            endfunction
            // ------------------------------------------
        
            // MEMORY AND RECORDS
            // ---------------- [scaled] ----------------
            `ifdef LYRA_MEM_AW
            parameter int MEM_AW    = `LYRA_MEM_AW;                        // address width of the instruction and config memory (build override)
            `else
            parameter int MEM_AW    = 8;                                   // address width of the instruction and config memory
            `endif
            // ------------------------------------------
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
            // ---------------- [scaled] ----------------
                OPC_CLUSTER = 5,   // 101 nnnnn                  set the CLUSTER register (arrays with more than one cluster; a reserved opcode otherwise)
            // ------------------------------------------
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
            parameter int LDCTX_X        = LDCTX_PE_LO - 1;            // 0, unused (the cluster comes from the CLUSTER register)
            parameter int LDCTX_REC_BYTE = 1;
        
            // switch: 011 X vvvv (vector of up to 4 bits, one byte), or 011 X 0000 | v0 v1 ... (SW_BYTES - 1 vector bytes)
            // the vector bytes are concatenated (first byte in the MSBs), the vector is right-aligned in that, PE0 in the MSBs of the vector
            // (flat PE order). The switch executes on the clock after its last byte arrived, all select registers load on one edge.
            parameter int SW_X        = OPC_LO - 1;                    // 4
            // ---------------- [scaled] ----------------
            // CLUSTER: 101 nnnnn, n in the low 5 bits (up to 32 clusters)
            parameter int CL_N_W      = MEM_W - OPC_W;                 // 5
            parameter int CL_N_HI     = CL_N_W - 1;                    // 4
            parameter int CL_N_LO     = 0;
            // ------------------------------------------
        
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
            // ---------------- [scaled] ----------------
            // the buffer must also hold the longest switch (5 bytes at 4x4 with N = 4). It counts bytes, so it rounds up to MEM_W
            // (it used MEM_AW, which is the same number at 8 but wrong for a larger address)
            localparam int MAX_INST_W_UNALIGNED = max5('{OPC_W, WAIT_W, LD_SLOT_W, SW_BYTES * MEM_W, LDCTX_REC_BYTE * MEM_W + REC_W});
            localparam int MAX_INST_W  = ((MAX_INST_W_UNALIGNED + MEM_W - 1) / MEM_W) * MEM_W;  // used by buffer (rounded up to 8 bits, max width)
            localparam int NUM_INST_BUF_ELEMS = MAX_INST_W / MEM_W;     // number of elements in buffer
            // ------------------------------------------
            localparam int INST_PTR_W  = (NUM_INST_BUF_ELEMS > 1) ? $clog2(NUM_INST_BUF_ELEMS) : 1; // pointer to buffer
        
        endpackage
