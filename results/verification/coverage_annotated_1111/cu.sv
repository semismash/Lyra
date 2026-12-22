//      // verilator_coverage annotation
        // control unit
        
        module cu import lyra::*; #(
            // parameters
            parameter int R = ROWS,
            parameter int C = COLS,
            parameter int OUT_SEL_W = (R * C > 1) ? $clog2(R * C) : 1   // also the width of a PE index
        ) (
            // clock, reset, and other enable ports & outputs
 438884     input  logic clk,   // clock
 002545     input  logic rst_n, // reset
 001159     input  logic run,                // level from the pin: low freezes the CU (state held, a byte in flight is fetched again), tied high in the full design
 001281     output logic done,               // raised by end (or a reserved opcode), stays high until reset, the array keeps running its last config
 001381     input  logic active_slot_write,  // from the cluster: a record was written into a currently selected slot
 001213     output logic flag,               // sticky: active_slot_write or a reserved opcode
            // ports from/to memory
~009095     output  logic [MEM_AW - 1 : 0]      inst_addr, // instruction address from PC, goes to addr in mem.sv
 001689     output  logic                       inst_re,   // read enable
 004039     input   logic [MEM_W - 1 : 0]       inst_in,   // instruction from mem.sv dout, goes to buffer
            // ports to cluster(s)
            // config write
 001787     output logic                    cfg_we,     // config write enable
 001367     output logic [OUT_SEL_W-1:0]    cfg_pe,     // select which PE to write to
 001105     output logic [SLOT_W-1:0]       cfg_slot,   // select which slot in which PE to write to
 000516     output Record                   cfg_rec,    // config to be written into memory
            // config switch
 000350     output logic                    sw_en,      // switch enable
 001367     output logic [R*C*SLOT_W-1:0]   sw_vec,     // switch vector (for single cluster design, it only refers to the PE & its slot)
            // output sel
 001270     output logic                    out_set,    // if output is to be set
 001367     output logic [OUT_SEL_W-1:0]    out_pe      // PE to MUX the output from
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
            //   end 1, out 1, switch SW_BYTES (1 at N = 2), ldctx 4, wait 2 + n
            // A wait with n != 0 stops the fetch in the cycle it executes (the byte in flight at that moment is the next
            // instruction's first byte and is kept in slot 0), holds it for n cycles and restarts the read one cycle before
            // the count reaches 0, so the next instruction is not delayed by the read latency.
            // -----------------------------------------------------------------------------------------
        
            localparam int CNT_W     = $clog2(NUM_INST_BUF_ELEMS + 1);   // inst_buf_ptr counts the bytes held: 0 to NUM_INST_BUF_ELEMS
            localparam int WAIT_LEN  = WAIT_L_BYTE + 1;                  // bytes in a wait
            localparam int LDCTX_LEN = LDCTX_REC_BYTE + REC_BYTES;       // bytes in an ldctx
        
~009095     logic [MEM_AW - 1 : 0] pc, pc_next; // program counter
 001689     logic pc_en;                        // the PC moves on and a read is issued
 002813     logic byte_vld;                     // inst_in holds the byte that was read in the previous cycle
        
 001621     logic [MEM_W - 1 : 0] inst_buf [NUM_INST_BUF_ELEMS]; // instruction buffer
 006436     logic [CNT_W - 1 : 0] inst_buf_ptr;                  // bytes held in inst_buf = the slot the next byte goes to
 002545     logic buf_ovr;                                       // buffer override: the instruction in the buffer executes now, the next byte goes to slot 0
 002813     logic take;                                          // a byte is taken from inst_in this cycle
%000000     logic ovf;                                           // a byte arrived with the buffer full (cannot happen with correct decode, kept as a guard)
        
 014518     logic [WAIT_W - 1 : 0] wait_buf; // WAIT instruction counter
 001367     logic [WAIT_W - 1 : 0] wait_val; // count in the wait instruction held in the buffer
 000349     logic wait_go;                   // a wait with a non-zero count executes now
        
 001621     Opcode opcode;
 001611     logic [CNT_W - 1 : 0] inst_len;  // length of the instruction in the buffer, from its opcode
 002418     logic complete;                  // all bytes of the instruction in the buffer are in
 002545     logic exec;                      // the instruction in the buffer executes this cycle
 000089     logic exec_rsvd;                 // a reserved opcode executes (acts as end plus the flag)
 001281     logic done_q, flag_q;
        
            // PC incrementation & wait logic
            // wait_buf != 0 stops the fetch. The read restarts when wait_buf reaches 1 (so the byte is back when it hits 0)
            assign wait_val = {inst_buf[WAIT_H_BYTE][WAIT_H_HI : WAIT_H_LO], inst_buf[WAIT_L_BYTE][WAIT_L_HI : WAIT_L_LO]};
            assign wait_go  = exec && (opcode == OPC_WAIT) && (wait_val != '0);   // a wait of 0 is a nop, it costs only its own fetch
        
            assign pc_en     = run && !done_q && !wait_go && (wait_buf <= WAIT_W'(1));
            assign inst_re   = pc_en;
            assign inst_addr = pc;   // always the PC, whatever else is going on
        
 3070070     always_comb begin
 3070070         pc_next = pc;
 829310         if (pc_en) pc_next = pc + 1'b1;
 2240701         else if (byte_vld && !run) pc_next = pc - 1'b1;   // frozen with a byte in flight: it cannot be kept, so read it again later
            end
        
 441426     always_ff @(posedge clk or negedge rst_n) begin
 332836         if (!rst_n) begin
 108590             pc       <= '0;
 108590             byte_vld <= 1'b0;
 332836         end else begin
 332836             pc       <= pc_next;
 332836             byte_vld <= inst_re;
                end
            end
        
            // wait counter: if it is not zero count it down by one (saturates at zero), a wait loads it. Holds while run is low
 441426     always_ff @(posedge clk or negedge rst_n) begin
 332836         if (!rst_n) begin
 108590             wait_buf <= '0;
 331677         end else if (run) begin
 000339             if (wait_go)              wait_buf <= wait_val;
 302524             else if (wait_buf != '0)  wait_buf <= wait_buf - 1'b1;
                end
            end
        
            // Buffer Logic
            assign take    = byte_vld && run && !done_q;
            assign buf_ovr = exec;
            assign ovf     = take && !buf_ovr && (inst_buf_ptr == CNT_W'(NUM_INST_BUF_ELEMS));
        
            // pointer: restarts after an execute (at 1 if the next byte is arriving in the same cycle), otherwise counts the bytes taken
 441426     always_ff @(posedge clk or negedge rst_n) begin
 332836         if (!rst_n)               inst_buf_ptr <= '0;
~005153         else if (buf_ovr)         inst_buf_ptr <= take ? CNT_W'(1) : '0;
~318450         else if (take && !ovf)    inst_buf_ptr <= inst_buf_ptr + 1'b1;
            end
        
            // the new byte always goes to the slot the pointer selects (slot 0 on an override). No reset, the pointer decides what is valid
 438884     always_ff @(posedge clk) begin
 424498         if (take) begin
 005153             if (buf_ovr)   inst_buf[0] <= inst_in;
~009233             else if (!ovf) inst_buf[inst_buf_ptr[INST_PTR_W - 1 : 0]] <= inst_in;
                end
            end
        
            // FSM
            assign opcode = Opcode'(inst_buf[0][OPC_HI : OPC_LO]);   // the opcode is always in byte 0
        
 3066384     always_comb begin
 3066384         case (opcode)
 123570             OPC_WAIT:   inst_len = CNT_W'(WAIT_LEN);
 600274             OPC_LDCTX:  inst_len = CNT_W'(LDCTX_LEN);
 110879             OPC_SWITCH: inst_len = CNT_W'(SW_BYTES);
 2231661             default:    inst_len = CNT_W'(1);                // end, out and the reserved opcodes
                endcase
            end
        
            assign complete  = (inst_buf_ptr != '0) && (inst_buf_ptr >= inst_len);
            assign exec      = run && !done_q && complete && (wait_buf == '0);
            assign exec_rsvd = exec && (opcode inside {OPC_LOOP, OPC_LD, OPC_ST});
        
 3070070     always_comb begin
                // default output ports
 3070070         cfg_we = 1'b0;
 3070070         sw_en = 1'b0;
 3070070         out_set = 1'b0;
        
                // direct index from instructions
 3070070         cfg_pe   = inst_buf[0][LDCTX_PE_LO +: OUT_SEL_W];
 3070070         cfg_slot = inst_buf[0][LDCTX_SLOT_LO +: SLOT_W];
 9210210         for (int i = 0; i < REC_BYTES; i++) cfg_rec[(REC_BYTES - 1 - i) * MEM_W +: MEM_W] = inst_buf[LDCTX_REC_BYTE + i];   // first record byte in the MSBs
 3070070         sw_vec   = inst_buf[SW_VEC_BYTE][SW_VEC_HI : SW_VEC_LO];
 3070070         out_pe   = inst_buf[0][OUT_PE_LO +: OUT_SEL_W];
        
                // one-cycle strobes, end and wait are handled in the registers
 3033923         if (exec) begin
 036147             case (opcode)
 012449                 OPC_LDCTX: begin
 012449                     cfg_we = 1'b1;
                        end
 002789                 OPC_SWITCH: begin
 002789                     sw_en = 1'b1;
                        end
 009176                 OPC_OUT: begin
 009176                     out_set = 1'b1;
                        end
 011733                 default: begin
                        end
                    endcase
                end
            end
        
            // done: end or a reserved opcode, stays until reset. flag: sticky
 441426     always_ff @(posedge clk or negedge rst_n) begin
 332836         if (!rst_n) begin
 108590             done_q <= 1'b0;
 108590             flag_q <= 1'b0;
 332836         end else begin
 331555             if ((exec && opcode == OPC_END) || exec_rsvd) done_q <= 1'b1;
~331378             if (exec_rsvd || ovf || active_slot_write)    flag_q <= 1'b1;
                end
            end
        
            assign done = done_q;
            assign flag = flag_q;
        
        endmodule
