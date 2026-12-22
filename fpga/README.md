# Lyra on the Arty A7-100T (basic version, not yet run on hardware)

Build (Vivado 2025.1, from the repo root):

    vivado -mode batch -source fpga/build.tcl -tclargs 1111 16 128      # layout, data width, clock divide (128 = 50 MHz)
    vivado -mode batch -source fpga/program.tcl -tclargs fpga/out/lyra_1111_w16_50.bit

Check fpga/out/*_timing.rpt: WNS and WHS must be positive.

Run (Windows Python or Linux; `pip install pyserial`; the USB-UART shows up as COMx or /dev/ttyUSB1):

    python fpga/host/lyra_host.py --port COM5 ping
    python fpga/host/lyra_host.py --port COM5 --grid 1111 vectors
    python fpga/host/lyra_host.py --port COM5 --grid 1111 selftest -n 200
    python fpga/host/lyra_host.py --port COM5 --grid 1111 jitter -n 100

Width 16 is bit-exact with the chip model and the vectors. Width 32 (LYRA_FPGA) has wider accumulators, so results differ
when something saturates. LEDs: 0 done, 1 flag, 2 busy, 3 heartbeat. Reset: BTN0.
