// lyra_fpga_top - Arty A7-100T: 100 MHz in, MMCM to the chip clock, UART to the host.
// Chip clock = 100 MHz * 8 / (CLKOUT_DIV8 / 8): CLKOUT_DIV8 = 128 gives 50 MHz, 160 gives 40 MHz, 107 gives about 60 MHz.
module lyra_fpga_top #(
    parameter logic [lyra::NUM_PES-1:0] GRID_MAC = '1,
    parameter int         CLKOUT_DIV8 = 128,
    parameter int         BAUD      = 1_000_000
) (
    input  logic       clk100,
    input  logic       btn0,            // reset, active high
    input  logic       uart_txd_in,     // from the USB-UART chip (Digilent naming: its TX, our RX)
    output logic       uart_rxd_out,    // to the USB-UART chip
    output logic [3:0] led
);
    localparam int CLK_HZ = int'(800_000_000 / (CLKOUT_DIV8 / 8.0));

    logic clk_fb, clk_raw, clk, locked;

    MMCME2_BASE #(
        .BANDWIDTH("OPTIMIZED"), .CLKIN1_PERIOD(10.0), .DIVCLK_DIVIDE(1),
        .CLKFBOUT_MULT_F(8.0), .CLKOUT0_DIVIDE_F(CLKOUT_DIV8 / 8.0), .STARTUP_WAIT("FALSE")
    ) u_mmcm (
        .CLKIN1(clk100), .CLKFBIN(clk_fb), .CLKFBOUT(clk_fb), .CLKOUT0(clk_raw), .LOCKED(locked),
        .PWRDWN(1'b0), .RST(btn0),
        .CLKOUT0B(), .CLKOUT1(), .CLKOUT1B(), .CLKOUT2(), .CLKOUT2B(), .CLKOUT3(), .CLKOUT3B(),
        .CLKOUT4(), .CLKOUT5(), .CLKOUT6(), .CLKFBOUTB()
    );
    BUFG u_bufg (.I(clk_raw), .O(clk));

    logic [1:0] rst_sync;
    always_ff @(posedge clk or negedge locked) begin
        if (!locked) rst_sync <= 2'b00;
        else         rst_sync <= {rst_sync[0], 1'b1};
    end

    lyra_fpga_core #(.GRID_MAC(GRID_MAC), .CLK_HZ(CLK_HZ), .BAUD(BAUD)) u_core (
        .clk(clk), .rst_n(rst_sync[1]), .uart_rx(uart_txd_in), .uart_tx(uart_rxd_out), .led(led)
    );
endmodule
