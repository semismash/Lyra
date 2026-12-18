// control unit

module name #(
    // parameters
) (
    // clock and reset
    input  logic clk,   // clock
    input  logic rst_n, // reset
    // 
);

    /*
        CU will contain this:
        1. PC with incrementor: For addressing the instruction memorwy
        2. Loader buffer: For loading 8-bit words into buffer per cycle. Uses feedback from FSM to clear/overwrite the buffer when inst/config detected
        3. FSM for matching: Constantly checks the buffer every cycle to see if it matches anything, and gives feedback to loader accordingly
        4. Ports: For input and output, input is with the inst memory (checks the instructions), output is to the PE clusters
    */
    
endmodule
