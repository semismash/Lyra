//      // verilator_coverage annotation
        // control unit
        
        module cu import lyra::*; #(
            // parameters
            parameter int R = ROWS,
            parameter int C = COLS,
            parameter int OUT_SEL_W = (R * C > 1) ? $clog2(R * C) : 1   // also the width of a PE index
        ) (
            // clock, reset, and other enable ports & outputs
 035613     input  logic clk,   // clock
 000094     input  logic rst_n, // reset
 000045     input  logic run,                // level from the pin: low freezes the CU (state held, a byte in flight is fetched again), tied high in the full design
 000053     output logic done,               // raised by end (or a reserved opcode), stays high until reset, the array keeps running its last config
 000046     input  logic active_slot_write,  // from the cluster: a record was written into a currently selected slot
 000039     output logic flag,               // sticky: active_slot_write or a reserved opcode
            // ports from/to memory
~000333     output  logic [MEM_AW - 1 : 0]      inst_addr, // instruction address from PC, goes to addr in mem.sv
 000065     output  logic                       inst_re,   // read enable
 000118     input   logic [MEM_W - 1 : 0]       inst_in,   // instruction from mem.sv dout, goes to buffer
            // ports to cluster(s)
            // config write
 000052     output logic                    cfg_we,     // config write enable
 000036     output logic [OUT_SEL_W-1:0]    cfg_pe,     // select which PE to write to
 000022     output logic [SLOT_W-1:0]       cfg_slot,   // select which slot in which PE to write to
 000025     output Record                   cfg_rec,    // config to be written into memory
            // config switch
 000008     output logic                    sw_en,      // switch enable
 000025     output logic [R*C*SLOT_W-1:0]   sw_vec,     // switch vector (for single cluster design, it only refers to the PE & its slot)
            // output sel
 000046     output logic                    out_set,    // if output is to be set
 000035     output logic [OUT_SEL_W-1:0]    out_pe      // PE to MUX the output from
        );
        
            /*
                CU will contain this:
                1. PC with incrementor: For addressing the instruction memorwy
                2. Loader buffer: For loading 8-bit words into buffer per cycle. Uses feedback from FSM to clear/overwrite the buffer when inst/config detected
                3. FSM for matching: Constantly checks the buffer every cycle to see if it matches anything, and gives feedback to loader accordingly
                4. Ports: For input and output, input is with the inst memory (checks the instructions), output is to the PE clusters
            */
        
            // -----------------------------------------------------------------------------------------
            // How it runs (free-running fetch, one byte per cycle, the memory has a one-cycle read latency):
            //   cycle t    inst_re = 1, inst_addr = pc
            //   cycle t+1  the byte is on inst_in (byte_vld = 1), it is written into inst_buf at the end of this cycle
            //   cycle t+2  once all the bytes of the instruction are in inst_buf it EXECUTES in that cycle (the outputs come
            //              straight from inst_buf), and buf_ovr is high: the byte arriving in the same cycle, which is the first
            //              byte of the next instruction, is written into slot 0 and the pointer restarts from there
            // So every instruction costs its own length in cycles, and a wait adds n on top of its 2 bytes:
            //   end 1, out 1, cluster 1, switch SW_BYTES (1 at N = 2 with 4 PEs), ldctx 4, wait 2 + n
            // A wait with n != 0 stops the fetch in the cycle it executes (the byte in flight at that moment is the next
            // instruction's first byte and is kept in slot 0), holds it for n cycles and restarts the read one cycle before
            // the count reaches 0, so the next instruction is not delayed by the read latency.
            // -----------------------------------------------------------------------------------------
        
            localparam int CNT_W     = $clog2(NUM_INST_BUF_ELEMS + 1);   // inst_buf_ptr counts the bytes held: 0 to NUM_INST_BUF_ELEMS
            localparam int WAIT_LEN  = WAIT_L_BYTE + 1;                  // bytes in a wait
            localparam int LDCTX_LEN = LDCTX_REC_BYTE + REC_BYTES;       // bytes in an ldctx
        
~000333     logic [MEM_AW - 1 : 0] pc, pc_next; // program counter
 000065     logic pc_en;                        // the PC moves on and a read is issued
 000102     logic byte_vld;                     // inst_in holds the byte that was read in the previous cycle
        
 000069     logic [MEM_W - 1 : 0] inst_buf [NUM_INST_BUF_ELEMS]; // instruction buffer
 000217     logic [CNT_W - 1 : 0] inst_buf_ptr;                  // bytes held in inst_buf = the slot the next byte goes to
 000114     logic buf_ovr;                                       // buffer override: the instruction in the buffer executes now, the next byte goes to slot 0
 000102     logic take;                                          // a byte is taken from inst_in this cycle
%000000     logic ovf;                                           // a byte arrived with the buffer full (cannot happen with correct decode, kept as a guard)
        
 012450     logic [WAIT_W - 1 : 0] wait_buf; // WAIT instruction counter
 000036     logic [WAIT_W - 1 : 0] wait_val; // count in the wait instruction held in the buffer
 000012     logic wait_go;                   // a wait with a non-zero count executes now
        
 000069     Opcode opcode;
 000070     logic [CNT_W - 1 : 0] inst_len;  // length of the instruction in the buffer, from its opcode
 000107     logic complete;                  // all bytes of the instruction in the buffer are in
 000114     logic exec;                      // the instruction in the buffer executes this cycle
 000004     logic exec_rsvd;                 // a reserved opcode executes (acts as end plus the flag)
 000053     logic done_q, flag_q;
        
            // PC incrementation & wait logic
            // wait_buf != 0 stops the fetch. The read restarts when wait_buf reaches 1 (so the byte is back when it hits 0)
            assign wait_val = {inst_buf[WAIT_H_BYTE][WAIT_H_HI : WAIT_H_LO], inst_buf[WAIT_L_BYTE][WAIT_L_HI : WAIT_L_LO]};
            assign wait_go  = exec && (opcode == OPC_WAIT) && (wait_val != '0);   // a wait of 0 is a nop, it costs only its own fetch
        
            assign pc_en     = run && !done_q && !wait_go && (wait_buf <= WAIT_W'(1));
            assign inst_re   = pc_en;
            assign inst_addr = pc;   // always the PC, whatever else is going on
        
 249178     always_comb begin
 249178         pc_next = pc;
 024257         if (pc_en) pc_next = pc + 1'b1;
~224921         else if (byte_vld && !run) pc_next = pc - 1'b1;   // frozen with a byte in flight: it cannot be kept, so read it again later
            end
        
 035705     always_ff @(posedge clk or negedge rst_n) begin
 032577         if (!rst_n) begin
 003128             pc       <= '0;
 003128             byte_vld <= 1'b0;
 032577         end else begin
 032577             pc       <= pc_next;
 032577             byte_vld <= inst_re;
                end
            end
        
            // wait counter: if it is not zero count it down by one (saturates at zero), a wait loads it. Holds while run is low
 035705     always_ff @(posedge clk or negedge rst_n) begin
 032577         if (!rst_n) begin
 003128             wait_buf <= '0;
 032532         end else if (run) begin
 000009             if (wait_go)              wait_buf <= wait_val;
 024892             else if (wait_buf != '0)  wait_buf <= wait_buf - 1'b1;
                end
            end
        
            // Buffer Logic
            assign take    = byte_vld && run && !done_q;
            assign buf_ovr = exec;
            assign ovf     = take && !buf_ovr && (inst_buf_ptr == CNT_W'(NUM_INST_BUF_ELEMS));
        
            // pointer: restarts after an execute (at 1 if the next byte is arriving in the same cycle), otherwise counts the bytes taken
 035705     always_ff @(posedge clk or negedge rst_n) begin
 032577         if (!rst_n)               inst_buf_ptr <= '0;
~000206         else if (buf_ovr)         inst_buf_ptr <= take ? CNT_W'(1) : '0;
~032073         else if (take && !ovf)    inst_buf_ptr <= inst_buf_ptr + 1'b1;
            end
        
            // the new byte always goes to the slot the pointer selects (slot 0 on an override). No reset, the pointer decides what is valid
 035613     always_ff @(posedge clk) begin
 035109         if (take) begin
 000206             if (buf_ovr)   inst_buf[0] <= inst_in;
~000298             else if (!ovf) inst_buf[inst_buf_ptr[INST_PTR_W - 1 : 0]] <= inst_in;
                end
            end
        
            // FSM
            assign opcode = Opcode'(inst_buf[0][OPC_HI : OPC_LO]);   // the opcode is always in byte 0
        
 249056     always_comb begin
 249056         case (opcode)
 020296             OPC_WAIT:   inst_len = CNT_W'(WAIT_LEN);
 013432             OPC_LDCTX:  inst_len = CNT_W'(LDCTX_LEN);
 002978             OPC_SWITCH: inst_len = CNT_W'(SW_BYTES);
 212350             default:    inst_len = CNT_W'(1);                // end, out and the reserved opcodes
                endcase
            end
        
            assign complete  = (inst_buf_ptr != '0) && (inst_buf_ptr >= inst_len);
            assign exec      = run && !done_q && complete && (wait_buf == '0);
            // ---------------- [scaled] ----------------
            // the CLUSTER opcode is only valid when there is more than one cluster, otherwise it is reserved like before
            assign exec_rsvd = exec && ((opcode inside {OPC_LD, OPC_ST}) || (!MULTI_CL && opcode == OPC_CLUSTER));
        
            // CLUSTER register: which cluster ldctx and out address (switch is not affected, it sets every PE). Reset to 0, so every
            // load starts at cluster 0. A cluster number that does not exist raises flag and turns ldctx and out into no-ops until the
            // next valid CLUSTER (cl_bad), the same way a PE index that does not exist is ignored.
 000027     logic [CL_W - 1 : 0]   cl_reg;
%000000     logic                  cl_bad;
 000036     logic [CL_N_W - 1 : 0] cl_n;
 000030     logic                  cl_set;      // a CLUSTER instruction executes now
%000000     logic                  cl_err;      // ... with a cluster number that does not exist
            assign cl_n = inst_buf[0][CL_N_HI : CL_N_LO];
        
            if (MULTI_CL) begin : gen_cluster_reg
                assign cl_set = exec && (opcode == OPC_CLUSTER);
                assign cl_err = cl_set && (int'(cl_n) >= NUM_CL);
 035705         always_ff @(posedge clk or negedge rst_n) begin
 032577             if (!rst_n) begin
 003128                 cl_reg <= '0;
 003128                 cl_bad <= 1'b0;
 032547             end else if (cl_set) begin
 000030                 cl_reg <= cl_n[CL_W - 1 : 0];
 000030                 cl_bad <= (int'(cl_n) >= NUM_CL);
                    end
                end
                // PE address sent to the cluster module: {cluster, pe in cluster}
                assign cfg_pe = {cl_reg, inst_buf[0][LDCTX_PE_LO +: LD_PE_W]};
                assign out_pe = {cl_reg, inst_buf[0][OUT_PE_LO +: OUT_PE_W]};
            end else begin : gen_no_cluster_reg
                assign cl_set = 1'b0;
                assign cl_err = 1'b0;
                assign cl_reg = '0;
                assign cl_bad = 1'b0;
                assign cfg_pe = inst_buf[0][LDCTX_PE_LO +: OUT_SEL_W];
                assign out_pe = inst_buf[0][OUT_PE_LO +: OUT_SEL_W];
            end
        
            // the switch vector: the bytes of the instruction concatenated (first byte in the MSBs), vector right-aligned in them
 000069     logic [SW_BYTES * MEM_W - 1 : 0] sw_cat;
 249056     always_comb begin
 498112         for (int i = 0; i < SW_BYTES; i++) sw_cat[(SW_BYTES - 1 - i) * MEM_W +: MEM_W] = inst_buf[i];
            end
            // ------------------------------------------
        
 249178     always_comb begin
                // default output ports
 249178         cfg_we = 1'b0;
 249178         sw_en = 1'b0;
 249178         out_set = 1'b0;
        
                // direct index from instructions
 249178         cfg_slot = inst_buf[0][LDCTX_SLOT_LO +: SLOT_W];
 747534         for (int i = 0; i < REC_BYTES; i++) cfg_rec[(REC_BYTES - 1 - i) * MEM_W +: MEM_W] = inst_buf[LDCTX_REC_BYTE + i];   // first record byte in the MSBs
                // ---------------- [scaled] ----------------
 249178         sw_vec   = sw_cat[SW_VEC_W - 1 : 0];     // cfg_pe and out_pe are assigned above (they depend on the CLUSTER register)
                // ------------------------------------------
        
                // one-cycle strobes, end and wait are handled in the registers
 247728         if (exec) begin
 001450             case (opcode)
 000364                 OPC_LDCTX: begin
                // ---------------- [scaled] ----------------
~001450                     cfg_we = !cl_bad;
                // ------------------------------------------
                        end
 000044                 OPC_SWITCH: begin
 000044                     sw_en = 1'b1;
                        end
 000371                 OPC_OUT: begin
                // ---------------- [scaled] ----------------
~001450                     out_set = !cl_bad;
                // ------------------------------------------
                        end
 000671                 default: begin
                        end
                    endcase
                end
            end
        
            // done: end or a reserved opcode, stays until reset. flag: sticky
 035705     always_ff @(posedge clk or negedge rst_n) begin
 032577         if (!rst_n) begin
 003128             done_q <= 1'b0;
 003128             flag_q <= 1'b0;
 032577         end else begin
 032524             if ((exec && opcode == OPC_END) || exec_rsvd) done_q <= 1'b1;
                    // ---------------- [scaled] ----------------
~032529             if (exec_rsvd || ovf || active_slot_write || cl_err) flag_q <= 1'b1;
                    // ------------------------------------------
                end
            end
        
            assign done = done_q;
            assign flag = flag_q;
        
        endmodule
