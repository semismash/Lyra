# Extended verification (software only)

One command runs everything in this file and writes a one-page summary:

    python src/tb/verify.py extra            # all checks, full size
    python src/tb/verify.py extra --quick    # same checks, smaller sets (about a third of the time)

Results go to `results/verification/` (one JSON per check) and `results/verification/extra_summary.md`. Copy the summary
and the terminal log into the chat and I will go through them. A check whose tool is missing is reported as SKIPPED, it never
counts as passed.

## What you need

| Tool | Needed for | Notes |
|---|---|---|
| Verilator 5.046+, cocotb 2.1 in `~/lyra-venv` | all simulations | already set up |
| `-fcoroutines` support in g++ | `macro` (the vendor SRAM model has `#0` and delays, so it builds with `--timing`) | any g++ 10+; the script retries without the flag |
| `yosys` with the **slang** frontend | latch check in `lint`, and `formal` | the plain yosys parser cannot read `lyra.sv` (`$bits` in parameters). The OSS CAD Suite includes yosys-slang |
| `sby` (SymbiYosys) | `formal` | in the OSS CAD Suite |
| one SMT solver: `yices-smt2`, `boolector` or `z3` | `formal` | the first one found is used; yices is the fastest here |

Easiest way to get the last three: install the OSS CAD Suite (https://github.com/YosysHQ/oss-cad-suite-build/releases), unpack it
and `source <folder>/environment` in the shell before running `verify.py`. Without them `lint` still runs the Verilator part and
`formal` is SKIPPED.

## The checks

| Name | What it does | Command |
|---|---|---|
| `unit` | the reference model's own 43 unit tests | `verify.py unit` |
| `lint` | Verilator `-Wall` on the flop-memory build, the FPGA build (`LYRA_FPGA`) and the SRAM-model build; yosys proves there are no latches and no combinational loops | `verify.py lint` |
| `boundary` | full 256-byte memory, program counter wrap without END, a 260-byte load that wraps, back-to-back waits, truncated last instruction, a second load at every alignment, and the `run` pin (see below) | `verify.py boundary` |
| `alusweep` | every int8 pair on every ALU op and MAC op (`ops --full`), plus all 8 ALU ops on 16-bit operands (`test_wide`) | `verify.py alusweep` |
| `monitors` | the CU and memory signals are checked every clock during random and paused runs (done/flag sticky, one strobe at a time, no fetch after done, buffer pointer range, address steps, ...) | `verify.py monitors` |
| `randinit` | random initial values in every flop, three seeds, layouts 1111 and 0110 | `verify.py randinit` |
| `macro` | the vendor's functional SRAM model in place of the flop memory | `verify.py macro` |
| `variants` | builds the main tests never see: `N_SLOTS` 1 and 4, arrays 1x1, 1x2, 2x1, 1x3, 3x1, 1x4, 4x1, `N_SLOTS=4` on 1x2 and 1x3, and 32-bit data. Each is built from a patched copy of the RTL in a temporary folder, your files are not touched | `verify.py variants` (`--variants n4,r1c3` for some) |
| `formal` | SymbiYosys on the CU: `bmc` (depth 50), `bmc_noasw` (depth 40), `cover` (all 6 cover points must be reached) and `prove_noasw` (unbounded proof by k-induction) | `verify.py formal` (`--formal-timeout 3600` if slow) |

The edits to `test_lyra.py`, `test_ops.py` and `test_kernels.py` only add environment variables (`LYRA_ROWS`, `LYRA_COLS`, `LYRA_NSLOTS`, `LYRA_DATAW`, `LYRA_EDGE`, `LYRA_RANDINIT`) that `variants` and `randinit` set; with none set they behave as before (I re-ran `regress`, `ops` and `kernels` at the default settings: pass). `verify.py all` now also runs `unit` first.

### The `run` pin

The reference model refuses `run` low, so pausing was never checked against anything. `boundary` checks it without the model:

- `test_run_pause_array`: after `done`, a counter PE must freeze while `run` is low and carry on after it. The output with a pause of k
  clocks has to equal the output without the pause, with exactly those k clocks removed.
- `test_run_pause_cu`: random programs of constant configs with `run` low at random clocks while the CU executes. Whatever the pauses do to the
  timing, the CU must run every instruction once and in order, so the final `uo_out`, `done` and `flag` must equal a small interpreter's.

## Reading the results

- A test that does not apply to a build (for example the one-slot tests with `N_SLOTS=1`, the saturation windows with 32-bit data) returns early
  and is counted as passed. The log line says "skipped".
- `SAMPLE_EDGE` cannot be tested with the 4-PE ISA (interior PEs need at least 3x3) and is not covered.
- A failure in an odd shape can be a wrong assumption in a test or a real RTL bug. Send me the failing line and I will sort it out; I will not
  change RTL without asking.
- `formal` proves things about the CU alone, with the memory and `active_slot_write` as free inputs. It does not say anything about the cluster.

## What was run, and where

Everything above was smoke-tested in a sandbox at small sizes (Verilator 5.054, cocotb 2.1.0, yosys 0.72 with slang, z3). Nothing was run
at full size on your machine. The numbers below are my own.

| Check | Result in the sandbox | Time |
|---|---|---|
| `unit`, `lint` (with yosys) | pass | seconds |
| `boundary`, layouts 1111 and 0110 | 8 of 8 tests pass on each | 12 s |
| `alusweep` (full ops sweep, both layouts, wide ALU) | pass | 4 min |
| `monitors`, `randinit`, `macro` (quick sizes) | pass | under 1 min each |
| `variants --quick` (12 variants, 2 layouts each) | pass | 6 min |
| `formal bmc` (z3, depth 50) | pass | 6 min |
| `formal cover` | 6 of 6 points reached | seconds |
| `formal prove_noasw` (z3) | proved by k-induction | 2 min |
| `formal bmc_noasw` | not run to the end; `prove_noasw` already covers it unbounded | |

I also checked that the new checks can fail. A CU that keeps fetching after `done` is caught by `monitors` and by `formal bmc` (within 5 clocks).
A CU that loses the byte in flight when `run` goes low is caught by `boundary`. A pause expectation moved by one clock is caught by
`boundary`, and an altered expected `SUB` result is caught by `test_wide`. A yosys latch check on a deliberate latch fails as it should.

Expected time for `extra` at full size on your machine, my estimate only: 30 to 45 minutes without `formal`, plus about 10 to 20 minutes for
`formal`.

## Result worth knowing about

`prove_noasw` proves, for every state and any inputs, that when no instruction raises `active_slot_write`, the flag can only come with `done`.
The buffer-overflow guard in `cu.sv` therefore cannot fire from the pins, which is why the mutation run left that one mutant alive.
