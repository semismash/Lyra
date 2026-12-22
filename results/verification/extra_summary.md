# Extended verification summary

Commit `89af96f` (uncommitted changes in src/), 2026-12-22T18:36:33+05:30, Verilator `Verilator 5.046 2026-02-28 rev fedora-5.046`.

| Check | What | Result | Time (min) | |
|---|---|---|---|---|
| unit | the reference model's own unit tests (scripts/test_chip.py) | PASS 1 (43 tests) | 0.0 | ok |
| lint | Verilator -Wall lint of three RTL builds, yosys latch / loop check | PASS 4 | 0.0 | ok |
| boundary | full memory, pc wrap, over-long load, truncated instruction, back-to-back waits, reload alignment; run-pin pause | 32 passed, 0 failed | 0.2 | ok |
| alusweep | every int8 operand pair on every ALU and MAC op; ALU ops on 16-bit operands | 10 passed, 0 failed | 2.5 | ok |
| monitors | CU / memory invariants checked every clock during random and paused runs | 4 passed, 0 failed | 0.3 | ok |
| randinit | random initial register values (3 seeds), RTL vs model | 72 passed, 0 failed | 0.3 | ok |
| macro | the SRAM macro's functional model in place of the flop memory | 13 passed, 0 failed | 0.1 | ok |
| variants | other builds: N_SLOTS 1 and 4, arrays 1x1 .. 4x1, 32-bit data | 468 passed, 0 failed | 5.7 | ok |
| formal | SymbiYosys on the CU (bounded proofs and cover) | PASS 4 | 0.4 | ok |

## Monitor counts

| Layout | Run | Clocks watched | Instructions executed | Clocks with run low | Violations |
|---|---|---|---|---|---|
| 1111 | random | 78845 | 1757 | 749 | 0 |
| 1111 | paused | 78550 | 1624 | 5416 | 0 |
| 0110 | random | 78045 | 1682 | 749 | 0 |
| 0110 | paused | 78177 | 1747 | 5858 | 0 |
