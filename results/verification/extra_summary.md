# Extended verification summary

Commit `a97102c` (uncommitted changes in src/), 2026-12-23T14:07:15+05:30, Verilator `Verilator 5.046 2026-02-28 rev fedora-5.046`.

| Check | What | Result | Time (min) | |
|---|---|---|---|---|
| unit | the reference model's own unit tests (scripts/test_chip.py) | PASS 1 (54 tests) | 0.0 | ok |
| lint | Verilator -Wall lint of three RTL builds, yosys latch / loop check | PASS 7 | 0.1 | ok |
| boundary | full memory, pc wrap, over-long load, truncated instruction, back-to-back waits, reload alignment; run-pin pause | 32 passed, 0 failed | 0.3 | ok |
| alusweep | every int8 operand pair on every ALU and MAC op; ALU ops on 16-bit operands | 10 passed, 0 failed | 6.1 | ok |
| monitors | CU / memory invariants checked every clock during random and paused runs | 4 passed, 0 failed | 0.8 | ok |
| randinit | random initial register values (3 seeds), RTL vs model | 72 passed, 0 failed | 0.7 | ok |
| macro | the SRAM macro's functional model in place of the flop memory | 13 passed, 0 failed | 0.3 | ok |
| variants | other builds: N_SLOTS 1 and 4, arrays 1x1 .. 4x1 and the scaled arrays (2x4 .. 4x4, clusters), 32-bit data | 902 passed, 0 failed | 17.2 | ok |
| formal | SymbiYosys on the CU (bounded proofs and cover) | PASS 4 | 0.4 | ok |

## Monitor counts

| Layout | Run | Clocks watched | Instructions executed | Clocks with run low | Violations |
|---|---|---|---|---|---|
| 11111111 | random | 91929 | 2253 | 749 | 0 |
| 11111111 | paused | 86092 | 2140 | 5332 | 0 |
| 01100110 | random | 78211 | 1779 | 749 | 0 |
| 01100110 | paused | 83455 | 2092 | 5437 | 0 |
