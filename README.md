# Lyra

Lightweight CGRA-based reconfigurable accelerator toolchain.

Lyra is a small, deterministic, parameterised int8 accelerator built as a grid of processing elements (PEs) connected to their four neighbours. The RTL targets the IHP SG13G2 130 nm process on a Tiny Tapeout shuttle, with a second build for an FPGA (PYNQ-Z2). A Python golden model and a set of kernels define the intended behaviour.

Built during the Junction programme (Bangalore, December 2026).

## Status

| Area | State |
|---|---|
| RTL (array, ALU PE, MAC PE, config chain, top level) | Written. Lints clean in Verilator and Slang. |
| Physical flow (LibreLane, IHP SG13G2) | Done for `lyra_top` (2x2 MAC), `mac_pe` and `alu_pe`. DRC, LVS and antenna clean, timing met at 20 ns. |
| Golden reference model (Python) | Exists. Being aligned with the RTL encodings and the output narrowing stage. |
| Functional verification (cocotb vs golden model) | **Not done yet.** The RTL has not been simulated, so correct behaviour is not yet demonstrated. |
| SRAM macros, runtime reconfiguration, time multiplexing | Under investigation (see [area report](docs/area_report.md), section 7). |

## Architecture

### Array

`pe_array` is an `R × C` grid (default 2x2, parameters `ROWS` and `COLS` in `lyra.sv`). Each PE has one 16-bit output register, `acc`, that drives its north, east, south and west neighbours. Links are unidirectional, and an edge with no neighbour reads 0. All registers reset to 0, so an unconfigured PE outputs 0.

The PE type is chosen per position with the `GRID_MAC` parameter of `pe_array`: bit `r*C + c` is 0 for an ALU PE and 1 for a MAC PE (default: all MAC). For example, `.GRID_MAC(9'b101_010_110)` gives a mixed 3x3 array.

One PE's output, selected by `out_sel`, is narrowed to 8 bits (saturating) and presented as the array result. The full-width value is also available inside the design as `result_full`.

### Numeric format

- Inputs and the array result are 8-bit, interpreted as Q1.7 (value = integer / 128).
- PE outputs (`acc`) are 16-bit on the chip build. `DATA_W` is 32 when built with `LYRA_FPGA` defined. It is a package-level constant chosen at build time, so no module takes it as a parameter.
- Adds and the MAC accumulate saturate instead of wrapping.

### ALU PE

Computes `acc_next` from two selected sources A and B, with 8 operations: ADD, SUB, AND, OR, XOR, SRA, MIN, MAX. There is no PASS operation; pass-through is ADD with B = ZERO. Operands are sign-extended to `DATA_W`, ADD and SUB saturate, and SRA uses `b & (DATA_W-1)` as the shift amount.

### MAC PE

```
acc_next = sat16( sra( sat8(A) * sat8(B), shift ) + C )
```

A and B are each saturated (not truncated) to 8 bits before the multiply. C is not narrowed, so partial sums travel through C. `shift` is 3 bits (0–7).

### Operand sources

Each operand picks one of: `ZERO`, `N`, `E`, `S`, `W`, `SAMPLE` (the 8-bit external input), `CONST` (8-bit constant from the config), `SELF` (the PE's own `acc`).

### Configuration

Configuration is loaded through a 1-bit serial chain, so the PEs are always configured the same way regardless of array size. Each PE holds a 17-bit (ALU) or 20-bit (MAC) config register next to it.

Chain order: `cfg_in` → `run_len` → `out_sel` → PE0 → … → PE(R·C−1) → `cfg_out`. The first bits shifted in end up in the last PE, so stream the last PE first, then back to PE0, then `out_sel`, then `run_len` last, each field MSB-first. While `cfg_en` is high the PEs hold their values (`pe_run_en = run_en & ~cfg_en`).

The exact bit layouts are the packed structs `ALUCfg` and `MACCfg` in `src/rtl/lyra.sv`.

### Run controller

A run lasts `run_len` cycles (a value of 0 means 256). `done` goes high when it ends, after which `rd_en` shifts the cycle counter out MSB-first on `counter_out`. A new run starts with a reset. See the header comments in `src/rtl/top.sv` for the authoritative sequence.

### Tiny Tapeout pin map

| Pin | Direction | Signal |
|---|---|---|
| `ui_in[7:0]` | in | `sample_in`, the 8-bit external input |
| `uo_out[7:0]` | out | array result (narrowed to 8 bits) |
| `uio[0]` | in | `cfg_en` |
| `uio[1]` | in | `cfg_in` |
| `uio[2]` | in | `run` |
| `uio[3]` | in | `rd_en` |
| `uio[4]` | out | `cfg_out` |
| `uio[5]` | out | `done` |
| `uio[6]` | out | `valid` |
| `uio[7]` | out | `counter_out` |

`uio_oe = 8'b1111_0000`.

## Repository layout

```
src/rtl/        lyra.sv (package), alu.sv, mac.sv, cfg_shift.sv, array.sv, top.sv
src/scripts/    Python golden model, kernels, runner and tests
docs/           documentation, including area_report.md and commands.md
results/        config.yaml, metrics.json and GDS for each physical-design run
requirements_311.txt
LICENSE         MIT
```

## Getting started

### Golden model

Python 3.12 or later. From the repository root:

```powershell
python src/scripts/runner.py --trace fir4
python -m unittest discover -s src/scripts -v
python src/scripts/runner.py --vectors vectors/
```

Note: the golden model's enum encodings and its ALU operation list are still being aligned with the RTL (the RTL has no PASS and uses different enum values). Treat the golden model and the RTL as not yet cross-checked.

### Lint

```bash
verilator --lint-only -Wall -Wno-DECLFILENAME -Wno-EOFNEWLINE --top-module lyra_top \
  src/rtl/lyra.sv src/rtl/cfg_shift.sv src/rtl/alu.sv src/rtl/mac.sv src/rtl/array.sv src/rtl/top.sv
```

The only expected warnings are two harmless unused-parameter notices (`MAX_CFG_W`, `SAMPLE_EDGE`).

### Physical flow

Uses [LibreLane](https://github.com/librelane/librelane) v3.0.17 with the IHP SG13G2 PDK. See [`docs/commands.md`](docs/commands.md) for the full, tested command sequence, including the `config.yaml` template.

## Results so far

Measured with LibreLane on IHP SG13G2 at a 20 ns clock. Full detail, method and caveats are in [`docs/area_report.md`](docs/area_report.md).

| Design | Std-cell area | Cells | Flops | Setup slack (slow corner) | Hold slack (fast corner) |
|---|---|---|---|---|---|
| `lyra_top` (2x2 MAC array + config chain + controller) | **53,089 µm²** | 4,300 | 163 | +4.86 ns | +0.138 ns |
| `mac_pe` (one PE, config flops not counted) | **12,198 µm²** | 1,128 | 16 | +5.35 ns | +0.153 ns |
| `alu_pe` (one PE, config flops not counted) | **9,825 µm²** | 926 | 16 | +9.06 ns | +0.188 ns |

All three runs pass DRC (Magic and KLayout), LVS and antenna checks with no flow errors.

What the numbers say:

- The 2x2 MAC array fits in about **44%** of a 4-tile Tiny Tapeout budget (assuming about 30,000 µm² per tile, an unofficial estimate).
- Including its config flops, a MAC PE costs about 13.2k µm² and an ALU PE about 10.7k µm². The MAC PE is only about 19% larger than the ALU PE, so the multiplier is a small part of PE area.
- The smallest IHP SRAM macros (about 15–18k µm²) look feasible by area; macro integration in the flow has not been tried yet.

These are early results: one clock target, no functional verification, an estimated tile size, and an unconfirmed PDK version and shuttle variant. Power figures use default switching activity and are not meaningful.

## Roadmap

- cocotb testbench against the golden model (first test: a 4-tap FIR on the 2x2 MAC array).
- Align the golden model with the RTL (SRA masking, remove PASS, enum encodings, output narrowing), then regenerate test vectors.
- Standalone 8×8 multiplier run to measure the multiplier's share of area.
- SRAM macro integration and a config-storage experiment (flops vs shared macro) to assess runtime reconfiguration and time multiplexing.
- Confirm tile size, macro support and PDK variant for the target shuttle.

## License

MIT. See [`LICENSE`](LICENSE).