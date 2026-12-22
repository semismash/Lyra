# Lyra

A small, deterministic, runtime-reconfigurable int8 DSP coprocessor, built as a CGRA-style grid of processing elements (PEs).

Lyra executes a short, host-written program: load a PE configuration into a context slot, switch the whole array to a slot, wait a fixed number of cycles, read an output. Every instruction has a fixed cycle cost and the array has no caches, arbitration or speculation, so the cycle count of a kernel is known before it runs. The RTL targets the IHP SG13G2 130 nm process on a Tiny Tapeout shuttle (a 2x2-tile slot), with a second build for an FPGA (Arty A7-100T, `LYRA_FPGA`). A Python reference model, a cocotb testbench and a set of kernels define and check the intended behaviour.

Built during the Junction programme (Bangalore, December 2026).

![lyra_top after place and route on the Tiny Tapeout IHP 2x2 tile](docs/images/lyra_top_layout.png)

*`lyra_top` after place and route (LibreLane, IHP SG13G2), on the real Tiny Tapeout 2x2 tile (419.52 x 313.74 µm). The SRAM macro is the block at the bottom-left.*

## Status (21 Dec 2026)

| Area | State |
|---|---|
| RTL (PE array, context memories, control unit, program loader, SRAM wrapper, top level) | Written and frozen. Lints in Verilator and Slang with a few harmless leftovers. |
| Reference model (`chip.py` and `isa.py`) | Cycle-accurate event-schedule model of the whole chip, with a kernel library and tests. |
| Functional verification | cocotb testbench (10 tests) passes on four PE layouts (all MAC, all ALU, two mixes). Still to do: larger random sweeps, a mutation check, end-to-end kernel tests against a mathematical reference, gate-level simulation. |
| Physical flow (LibreLane, IHP SG13G2) | Full chip with the SRAM macro completes on the real 2x2 tile: LVS clean, routing DRC 0, antenna 0, power-grid violations 0, no setup/hold violations at 50 MHz. |
| Signoff DRC | Not clean yet. LibreLane's Magic and KLayout decks report errors that appear to be inside the SRAM macro. IHP's minimal precheck deck finds no geometry violations, only minimum metal density (the tile has no seal ring or fill). See the [command reference](docs/commands.md), section 13. |
| 60 MHz timing | Not run yet. The worst path is the unregistered `ui_in` pin to an accumulator flop. |
| FPGA build | Planned for the 27 Dec demo (cycle counts measured in hardware). |
| Tapeout path | Open: how Tiny Tapeout's own flow treats the SRAM macro, metal density and the `tt_um_*` wrapper. |

## Architecture

### Array and clusters

The array is `ROWS x COLS` PEs (default 2x2, one cluster, `src/rtl/core/cluster.sv`). Each PE has one 16-bit output register `acc` that drives its north, east, south and west neighbours. Links are unidirectional and an edge with no neighbour reads 0. All registers reset to 0.

The PE type is chosen per position with the `GRID_MAC` parameter of `lyra_top`, `core` and `cluster`: bit `r*C + c` is 1 for a MAC PE and 0 for an ALU PE (default all MAC, PE0 is bit 0).

### Numeric format

- External inputs and the result bus are 8-bit, interpreted as Q1.7.
- PE outputs are 16-bit on the chip build. `DATA_W` is 32 when built with `LYRA_FPGA` (a package-level constant, no module takes it as a parameter).
- Adds and the MAC saturate instead of wrapping.

### ALU PE

`acc_next` from two selected sources A and B with 8 operations: ADD, SUB, AND, OR, XOR, SRA, MIN, MAX. There is no PASS; pass-through is ADD with B = ZERO. ADD and SUB saturate, and SRA uses the low bits of B as the shift amount.

### MAC PE

```
acc_next = sat16( sra( sat8(A) * sat8(B), shift ) + C )
```

A and B are saturated (not truncated) to 8 bits before the multiply. C is not narrowed, so partial sums travel through C. `shift` is 3 bits.

### Operand sources

`ZERO`, `N`, `E`, `S`, `W`, `SAMPLE` (the 8-bit `ui_in` bus), `CONST` (8-bit constant from the config), `SELF` (the PE's own `acc`).

### Context slots

Each PE stores `N_SLOTS` configurations (`lyra.sv`, currently 2) in flops (`ctx_mem.sv`). Each PE has a select register that picks the active slot. A PE configuration is a 17-bit (ALU) or 20-bit (MAC) record, stored in a 24-bit instruction record.

### Control unit and program memory

A control unit (`cu.sv`) fetches bytes from the program memory and executes a schedule. The memory is the IHP `RM_IHPSG13_1P_256x8` SRAM macro (256 x 8 bit, `mem.sv`), or a flop array when built with `-DLYRA_MEM_FLOPS` (simulation only). The program is shifted in serially through `fill.sv` while `cfg_en` is high; when the load ends the control unit restarts at address 0.

| Instruction | Opcode (bits 7:5) | Cycles | Effect |
|---|---|---|---|
| `END` | 0 | 1 | Schedule ends, `done` goes high |
| `WAIT n` | 1 | 2 + n | Wait n cycles (13-bit count, 0 is a no-op) |
| `LDCTX slot, pe, cfg` | 2 | 4 | Write a PE configuration into a slot |
| `SWITCH [slots]` | 3 | 1 (N=2) or 2 (N=4) | Select the active slot of each PE (one vector, PE0 first) |
| `OUT pe` | 4 | 1 | Choose which PE drives the result bus |
| 5, 6, 7 | 5-7 | | Reserved: behave as `END` and raise `flag` |

`done` is asserted `7 + program cycles` clocks after the last `cfg_en` clock (checked against the RTL).

### Tiny Tapeout pin map

| Pin | Direction | Signal |
|---|---|---|
| `ui_in[7:0]` | in | sample bus (not registered) |
| `uo_out[7:0]` | out | result (output PE, saturated to 8 bits) |
| `uio[0]` | in | `cfg_en` |
| `uio[1]` | in | `cfg_in`, serial program data, MSB first |
| `uio[2]` | in | `run`, keep high (low pauses the whole chip) |
| `uio[3]` | out | `done` |
| `uio[4]` | out | `flag`, sticky: write into an active slot, or a reserved opcode |

`uio_oe = 8'b0001_1000`. The three control pins go through two-flop synchronisers inside `top.sv`.

## Repository layout

```
src/rtl/
  lyra.sv        package: parameters, types, ISA constants
  top.sv         Tiny Tapeout pin adapter (lyra_top)
  core/          alu, mac, ctx_mem, cluster, cu, fill, mem, core
  macro/         behavioural models of the SRAM macros
src/scripts/
  isa.py         parameters, PE configs and bit layouts, instructions, assembler, cycle costs
  chip.py        cycle-accurate model: array, pins, fill, control unit, chip
  kernels.py     kernel library (FIR, weighted sum, running min/max, ...)
  runner.py      run kernels, write and check JSON vectors
  test_chip.py   model tests
src/tb/          cocotb testbench (test_lyra.py, run_tests.py)
vectors/         generated JSON test vectors
docs/            specification, area_report.md, commands.md, images/
results/         config.yaml, metrics.json and GDS for each physical-design run
```

## Getting started

### Reference model (Python 3.12 or later)

From the repository root:
```powershell
python -m unittest discover -s src/scripts -v       # model tests
python src/scripts/runner.py                         # run every kernel, print PASS/FAIL
python src/scripts/runner.py --trace fir4            # per-PE trace of one kernel
python src/scripts/runner.py --vectors vectors/      # write the JSON vectors
```

### cocotb testbench (WSL or Linux, Verilator 5, cocotb 2.1)

```bash
pip install "cocotb>=2.1,<2.2" pytest
python src/tb/run_tests.py                            # all tests on four PE layouts
python src/tb/run_tests.py --grid 0000                # one layout
python src/tb/run_tests.py -k test_random --seed 1234 -n 500
```
Each test drives the RTL and `chip.py` with the same pin sequence and compares every cycle (`uo_out`, `done`, `flag`).

### Lint

```bash
verilator --lint-only -Wall -Wno-DECLFILENAME -Wno-EOFNEWLINE -DLYRA_MEM_FLOPS --top-module lyra_top \
  src/rtl/lyra.sv src/rtl/core/alu.sv src/rtl/core/mac.sv src/rtl/core/ctx_mem.sv src/rtl/core/cu.sv \
  src/rtl/core/fill.sv src/rtl/core/mem.sv src/rtl/core/cluster.sv src/rtl/core/core.sv src/rtl/top.sv
```

### Physical flow

[LibreLane](https://github.com/librelane/librelane) v3.0.17 with the IHP SG13G2 PDK, using the real Tiny Tapeout IHP tile template. [`docs/commands.md`](docs/commands.md) has the tested config, the PDN script for the SRAM macro, post-layout checks and every command used so far.

## Results so far

Measured with LibreLane on IHP SG13G2. Methods and caveats are in [`docs/area_report.md`](docs/area_report.md) and [`docs/commands.md`](docs/commands.md) (section 15).

### Full chip with the SRAM macro (current RTL, Tiny Tapeout 2x2 tile, 20 ns clock)

| | |
|---|---|
| Tile | 419.52 x 313.74 µm die, core 126,685 µm² |
| Std-cell area | 70,090 µm² (316 flops), plus the 17,547 µm² SRAM macro: about 69% of the core |
| Setup slack | +4.06 ns on the worst path (`ui_in[7]` to an accumulator flop), +11.57 ns register to register |
| Hold slack | +0.112 ns (worst corner) |
| Routing / antenna / power-grid violations | 0 / 0 / 0 |
| LVS | clean |
| IR drop | 0.15% |
| Minimal precheck DRC (IHP) | no geometry violations; six minimum-density rules fail (Metal2-5, TopMetal1-2) because the tile carries no fill |

Per-module synthesis area (hierarchy kept): a MAC PE is about 10.4k µm² plus 3.1k µm² of context memory, an ALU PE about 7.9k plus 2.6k. The control unit is 5.2k µm². An all-ALU 2x2 is about 18% smaller than an all-MAC one.

### Earlier per-design runs (older RTL, no SRAM)

| Design | Std-cell area | Flops | Setup slack | Hold slack |
|---|---|---|---|---|
| `lyra_top` (2x2 MAC) | 53,089 µm² | 163 | +4.86 ns | +0.138 ns |
| `mac_pe` | 12,198 µm² | 16 | +5.35 ns | +0.153 ns |
| `alu_pe` | 9,825 µm² | 16 | +9.06 ns | +0.188 ns |
| `mult8x8` | 5,563 µm² | 16 | +11.68 ns | +3.84 ns |

### What this means

- The 2x2 array with the SRAM fits the 2x2-tile slot with about 31% of the core free. An 8-PE (two-cluster) array does not fit 2x2; by estimate it fits a 3x2 slot at about 68-75% standard-cell utilisation, and 12 PEs do not fit 3x2.
- Power figures use default switching activity and are not meaningful.
- These are single-corner-set results at one clock target; the PDK version and the Tiny Tapeout shuttle variant are not yet confirmed.

## Roadmap

- 60 MHz run, and a decision on registering `ui_in`.
- More verification: larger random sweeps, a mutation check, end-to-end kernel tests, gate-level simulation.
- FPGA build and a demo with measured cycle counts.
- A two-cluster build (FPGA first, then a 3x2 tile for the chip).
- Clear up the macro DRC and metal-density questions with Tiny Tapeout, and the `tt_um_*` wrapper.

## License

MIT. See [`LICENSE`](LICENSE).