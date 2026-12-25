// lyra_fpga_core - UART-driven test wrapper around lyra_top. Everything runs on the chip clock (one clock domain).
//
// Host -> FPGA, one transaction:
//   'R'  plen(2, LE)  nsamp(2, LE)  gap(1)  flags(1)   then plen program bytes, then nsamp sample bytes
//        flags bit0 = reset the chip first.
//   'P'  ping
// FPGA does: (reset), shift the program in on cfg_in (MSB first, cfg_en high), count clocks from the last cycle cfg_en is high to the
// first cycle done reads 1, wait `gap` clocks, drive the samples one per clock, capture uo_out every clock for nsamp+TAIL clocks.
// FPGA -> host:
//   'K' status(1) cycles(2, LE) ncap(2, LE) then ncap bytes of uo_out      (ncap = 0 if done never came)
//        status bit0 done seen, bit1 timeout, bit2 flag seen
//   'Q' version(1)                                                          (ping)
// cap[n] is uo_out in the clock where sample n is on ui_in (same convention as the cocotb tests). The host sees no timing:
// the program and samples are buffered first, so UART jitter never reaches the chip.
module lyra_fpga_core #(
    parameter logic [lyra::NUM_PES-1:0] GRID_MAC = '1,
    parameter int CLK_HZ = 50_000_000,
    parameter int BAUD   = 1_000_000,
    parameter int TAIL   = 8
) (
    input  logic       clk,
    input  logic       rst_n,
    input  logic       uart_rx,
    output logic       uart_tx,
    output logic [3:0] led
);
    localparam int CPB = CLK_HZ / BAUD;

    // ------------------------------------------------------------ UART receiver
    logic rx_s1, rx_s2;
    always_ff @(posedge clk) begin rx_s1 <= uart_rx; rx_s2 <= rx_s1; end

    logic [15:0] rx_cnt;
    logic [3:0]  rx_bit;
    logic [7:0]  rx_sh, rx_data;
    logic        rx_busy, rx_valid;

    always_ff @(posedge clk) begin
        rx_valid <= 1'b0;
        if (!rst_n) begin
            rx_busy <= 1'b0;
        end else if (!rx_busy) begin
            if (!rx_s2) begin rx_busy <= 1'b1; rx_cnt <= 16'(CPB / 2); rx_bit <= 4'd0; end
        end else if (rx_cnt != 0) begin
            rx_cnt <= rx_cnt - 1'b1;
        end else begin
            rx_cnt <= 16'(CPB - 1);
            if (rx_bit == 0) begin                       // middle of the start bit
                if (rx_s2) rx_busy <= 1'b0; else rx_bit <= 4'd1;
            end else if (rx_bit <= 8) begin              // data bits, LSB first
                rx_sh  <= {rx_s2, rx_sh[7:1]};
                rx_bit <= rx_bit + 1'b1;
            end else begin                               // stop bit
                rx_busy <= 1'b0;
                if (rx_s2) begin rx_valid <= 1'b1; rx_data <= rx_sh; end
            end
        end
    end

    // ------------------------------------------------------------ UART transmitter
    logic [9:0]  tx_sh;
    logic [15:0] tx_cnt;
    logic [3:0]  tx_n;
    logic        tx_busy, tx_line, tx_go;
    logic [7:0]  tx_byte;
    assign uart_tx = tx_line;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            tx_busy <= 1'b0;
            tx_line <= 1'b1;
        end else if (!tx_busy) begin
            if (tx_go) begin
                tx_sh   <= {1'b1, tx_byte, 1'b0};
                tx_busy <= 1'b1;
                tx_cnt  <= 16'(CPB - 1);
                tx_n    <= 4'd0;
                tx_line <= 1'b0;
            end
        end else if (tx_cnt != 0) begin
            tx_cnt <= tx_cnt - 1'b1;
        end else begin
            tx_cnt <= 16'(CPB - 1);
            if (tx_n == 4'd9) begin
                tx_busy <= 1'b0;
                tx_line <= 1'b1;
            end else begin
                tx_n    <= tx_n + 1'b1;
                tx_line <= tx_sh[tx_n + 1'b1];
            end
        end
    end

    // ------------------------------------------------------------ the chip
    logic       chip_rst_req, chip_rst_n;
    logic       cfg_en_r, cfg_in_r;
    logic [7:0] ui_r, uo_w;
    logic [7:0] uio_o;
    logic       done_w, flag_w;

    always_ff @(posedge clk) begin
        if (!rst_n) chip_rst_n <= 1'b0;
        else        chip_rst_n <= !chip_rst_req;
    end

    lyra_top #(.GRID_MAC(GRID_MAC)) u_chip (
        .clk(clk), .rst_n(chip_rst_n), .ena(1'b1),
        .ui_in(ui_r), .uo_out(uo_w),
        .uio_in({5'b0, 1'b1, cfg_in_r, cfg_en_r}),
        .uio_out(uio_o), .uio_oe()
    );
    assign done_w = uio_o[3];
    assign flag_w = uio_o[4];

    // ------------------------------------------------------------ buffers
    logic [7:0] prog_ram [256];
    logic [7:0] samp_ram [4096];
    logic [7:0] cap_ram  [8192];
    logic [7:0] prog_q, samp_q, cap_q;
    logic [7:0]  paddr;
    logic [11:0] saddr;
    logic [12:0] raddr, cidx;
    logic        we_prog, we_samp, cap_we;
    logic [7:0]  waddr_p;
    logic [11:0] waddr_s;

    always_ff @(posedge clk) begin
        if (we_prog) prog_ram[waddr_p] <= rx_data;
        prog_q <= prog_ram[paddr];
    end
    always_ff @(posedge clk) begin
        if (we_samp) samp_ram[waddr_s] <= rx_data;
        samp_q <= samp_ram[saddr];
    end
    always_ff @(posedge clk) begin
        if (cap_we) cap_ram[cidx] <= uo_w;
        cap_q <= cap_ram[raddr];
    end

    // ------------------------------------------------------------ control
    typedef enum logic [4:0] {
        S_IDLE, S_HDR, S_PROG, S_SAMP, S_RST, S_PRE0, S_PRE1, S_PRE2, S_SHIFT, S_END,
        S_WAITDONE, S_GAP, S_STREAM, S_TX
    } state_t;
    state_t state;

    logic [2:0]  hcnt;
    logic [15:0] plen, ns, pcnt, scnt, cnt, cycles, t, tidx;
    logic [7:0]  gap, flags, gcnt;
    logic [3:0]  rcnt;
    logic [2:0]  bcnt;
    logic [15:0] jbyte;
    logic [7:0]  shreg;
    logic        got_done, timeout, flag_seen, stream_d, is_ping;
    logic [2:0]  tsub;
    logic [15:0] ntx, ntotal;
    logic [26:0] beat;

    assign we_prog = (state == S_PROG) && rx_valid;
    assign we_samp = (state == S_SAMP) && rx_valid;
    assign waddr_p = pcnt[7:0];
    assign waddr_s = scnt[11:0];
    assign cap_we  = stream_d;
    assign ntx     = got_done ? 16'(ns + TAIL) : 16'd0;
    assign ntotal  = is_ping ? 16'd2 : 16'd6 + ntx;

    logic [7:0] tx_sel;
    always_comb begin
        tx_sel = cap_q;
        if (is_ping) tx_sel = (tidx == 0) ? 8'h51 : 8'h01;
        else case (tidx)
            16'd0: tx_sel = 8'h4B;
            16'd1: tx_sel = {5'b0, flag_seen, timeout, got_done};
            16'd2: tx_sel = cycles[7:0];
            16'd3: tx_sel = cycles[15:8];
            16'd4: tx_sel = ntx[7:0];
            16'd5: tx_sel = ntx[15:8];
            default: tx_sel = cap_q;
        endcase
    end

    always_ff @(posedge clk) begin
        beat     <= beat + 1'b1;
        tx_go    <= 1'b0;
        stream_d <= (state == S_STREAM);
        if (flag_w) flag_seen <= 1'b1;
        if (cfg_en_r) cnt <= 16'd1; else if (state == S_WAITDONE) cnt <= cnt + 1'b1;
        if (stream_d) cidx <= cidx + 1'b1;

        if (!rst_n) begin
            state <= S_IDLE; cfg_en_r <= 1'b0; cfg_in_r <= 1'b0; ui_r <= '0; chip_rst_req <= 1'b0;
            got_done <= 1'b0; timeout <= 1'b0; flag_seen <= 1'b0; is_ping <= 1'b0; beat <= '0;
            paddr <= '0; saddr <= '0; cidx <= '0; raddr <= '0;
        end else case (state)
            S_IDLE: if (rx_valid) begin
                hcnt <= 3'd0;
                if (rx_data == 8'h52) state <= S_HDR;                                   // 'R'
                else if (rx_data == 8'h50) begin is_ping <= 1'b1; tidx <= 16'd0; tsub <= 3'd0; state <= S_TX; end   // 'P'
            end

            S_HDR: if (rx_valid) begin
                hcnt <= hcnt + 1'b1;
                case (hcnt)
                    3'd0: plen[7:0]  <= rx_data;
                    3'd1: plen[15:8] <= rx_data;
                    3'd2: ns[7:0]    <= rx_data;
                    3'd3: ns[15:8]   <= rx_data;
                    3'd4: gap        <= rx_data;
                    default: begin
                        flags <= rx_data; pcnt <= '0; scnt <= '0;
                        state <= (plen != 0) ? S_PROG : (ns != 0) ? S_SAMP : S_RST;
                        rcnt <= '0; cidx <= '0; got_done <= 1'b0; timeout <= 1'b0; flag_seen <= 1'b0; is_ping <= 1'b0;
                    end
                endcase
            end

            S_PROG: if (rx_valid) begin
                pcnt <= pcnt + 1'b1;
                if (pcnt + 1'b1 == plen) state <= (ns != 0) ? S_SAMP : S_RST;
            end

            S_SAMP: if (rx_valid) begin
                scnt <= scnt + 1'b1;
                if (scnt + 1'b1 == ns) state <= S_RST;
            end

            S_RST: begin                                       // 4 clocks of chip reset (if asked), then 4 idle clocks
                paddr <= '0; saddr <= '0;
                chip_rst_req <= flags[0] && (rcnt < 4);
                rcnt <= rcnt + 1'b1;
                if (rcnt == 4'd8) begin chip_rst_req <= 1'b0; state <= S_PRE0; end
            end

            S_PRE0: begin paddr <= '0; flag_seen <= 1'b0; state <= S_PRE1; end   // the chip reset is over: forget the old flag
            S_PRE1: state <= S_PRE2;
            S_PRE2: begin shreg <= prog_q; paddr <= 8'd1; bcnt <= '0; jbyte <= '0; state <= S_SHIFT; end

            S_SHIFT: begin                                      // pins are registered: this clock's bit is on the pins next clock
                cfg_en_r <= 1'b1;
                cfg_in_r <= shreg[7];
                shreg    <= {shreg[6:0], 1'b0};
                bcnt     <= bcnt + 1'b1;
                if (bcnt == 3'd7) begin
                    if (jbyte + 1'b1 == plen) state <= S_END;
                    else begin jbyte <= jbyte + 1'b1; shreg <= prog_q; paddr <= paddr + 1'b1; end
                end
            end

            S_END: begin cfg_en_r <= 1'b0; cfg_in_r <= 1'b0; state <= S_WAITDONE; end   // cfg_en is high in this clock: the last one

            S_WAITDONE: begin
                if (done_w) begin cycles <= cnt; got_done <= 1'b1; gcnt <= gap; state <= S_GAP; end
                else if (cnt == 16'hFFFF) begin timeout <= 1'b1; tidx <= '0; tsub <= '0; state <= S_TX; end
            end

            S_GAP: if (gcnt == 0) begin state <= S_STREAM; saddr <= 12'd1; t <= '0; end
                   else gcnt <= gcnt - 1'b1;

            S_STREAM: begin
                ui_r  <= (t < ns) ? samp_q : 8'd0;
                saddr <= saddr + 1'b1;
                t     <= t + 1'b1;
                if (t == ns + TAIL - 1) begin tidx <= '0; tsub <= '0; state <= S_TX; end
            end

            S_TX: case (tsub)                                   // one byte at a time: set read address, wait, send, wait
                3'd0: begin raddr <= 13'(tidx - 16'd6); tsub <= 3'd1; end
                3'd1: tsub <= 3'd2;
                3'd2: if (!tx_busy) begin tx_byte <= tx_sel; tx_go <= 1'b1; tsub <= 3'd3; end
                3'd3: tsub <= 3'd4;
                default: if (!tx_busy) begin
                    tidx <= tidx + 1'b1;
                    tsub <= 3'd0;
                    if (tidx + 1'b1 == ntotal) begin ui_r <= '0; state <= S_IDLE; end
                end
            endcase

            default: state <= S_IDLE;
        endcase
    end

    assign led = {beat[26], state != S_IDLE, flag_w, done_w};
endmodule
