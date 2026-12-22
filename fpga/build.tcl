# Vivado batch build for the Arty A7-100T.
#   vivado -mode batch -source fpga/build.tcl -tclargs <grid> <width> <div8>
#     grid   PE layout, PE 3 first, 1 = MAC (default 1111)
#     width  16 = bit-exact with the chip and the test vectors (default), 32 = LYRA_FPGA wide accumulators
#     div8   MMCM divide in eighths: 128 = 50 MHz (default), 160 = 40 MHz, 107 = about 60 MHz
# Run it from the repo root. Output: fpga/out/lyra_<grid>_w<width>_<mhz>.bit and reports.
set grid  [expr {[llength $argv] > 0 ? [lindex $argv 0] : "1111"}]
set width [expr {[llength $argv] > 1 ? [lindex $argv 1] : "16"}]
set div8  [expr {[llength $argv] > 2 ? [lindex $argv 2] : "128"}]
set mhz   [expr {int(800.0 / ($div8 / 8.0))}]
set name  "lyra_${grid}_w${width}_${mhz}"
set out   "fpga/out"
file mkdir $out

read_verilog -sv src/rtl/lyra.sv
foreach f [lsort [glob src/rtl/core/*.sv]] { read_verilog -sv $f }
read_verilog -sv src/rtl/top.sv
read_verilog -sv fpga/rtl/lyra_fpga_core.sv
read_verilog -sv fpga/rtl/lyra_fpga_top.sv
read_xdc fpga/arty_a7.xdc

set defs {LYRA_MEM_FLOPS}
if {$width == 32} { lappend defs LYRA_FPGA }
set vdef {}
foreach d $defs { lappend vdef -verilog_define $d }

synth_design -top lyra_fpga_top -part xc7a100tcsg324-1 {*}$vdef \
    -generic GRID_MAC=4'b$grid -generic CLKOUT_DIV8=$div8
write_checkpoint -force $out/${name}_synth.dcp
report_utilization -file $out/${name}_utilization_synth.rpt

opt_design
place_design
route_design
write_checkpoint -force $out/${name}_routed.dcp
report_timing_summary -delay_type min_max -max_paths 5 -file $out/${name}_timing.rpt
report_utilization -file $out/${name}_utilization.rpt
report_power -file $out/${name}_power.rpt

write_bitstream -force $out/${name}.bit
puts "BITSTREAM: $out/${name}.bit  (chip clock about $mhz MHz, layout $grid, ${width}-bit data)"
puts "Check $out/${name}_timing.rpt: WNS and WHS must be positive."
