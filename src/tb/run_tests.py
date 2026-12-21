"""Build lyra_top with Verilator and run the cocotb tests in test_lyra.py (cocotb 2.1).

    pip install "cocotb>=2.1,<2.2" pytest
    python src/tb/run_tests.py                        # every test, on four PE-type layouts
    python src/tb/run_tests.py --grid 0000            # one layout only (all ALU)
    python src/tb/run_tests.py --waves                # also write a waveform into the build folder
    python src/tb/run_tests.py -k test_random --seed 1234 -n 500
    pytest -s src/tb/run_tests.py                     # same thing through pytest

The DUT is built once per layout (GRID_MAC parameter of lyra_top, one char per PE, PE 3 first, 1 = MAC) and the same
string is passed to test_lyra.py in LYRA_GRID_MAC so the model uses the same PE types.
The program memory is the flop array (-DLYRA_MEM_FLOPS), so no SRAM macro model is needed.
"""
import argparse
import os
import sys
from pathlib import Path

import pytest
from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
RTL = HERE.parent / "rtl"
SCRIPTS = HERE.parent / "scripts"
TOP = "lyra_top"

# the package first, the macro model is not needed with the flop memory
SOURCES = [RTL / "lyra.sv", *sorted((RTL / "core").glob("*.sv")), RTL / "top.sv"]


LAYOUTS = ["1111", "0000", "0110", "1010"]      # all MAC, all ALU, mixed (PE 3 first, 1 = MAC)


def run(grid: str, waves: bool = False, testcase: str | None = None, seed: int | None = None, n: int | None = None) -> int:
    runner = get_runner(os.environ.get("SIM", "verilator"))
    build_dir = HERE / f"sim_build_{grid}"
    runner.build(
        sources=SOURCES,
        hdl_toplevel=TOP,
        defines={"LYRA_MEM_FLOPS": 1},
        parameters={"GRID_MAC": int(grid, 2)},
        build_args=["-Wno-fatal", "-Wno-TIMESCALEMOD"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
        waves=waves,
    )
    env = {"PYTHONPATH": os.pathsep.join([str(HERE), str(SCRIPTS), os.environ.get("PYTHONPATH", "")]),
           "LYRA_GRID_MAC": grid}
    if seed is not None:
        env["LYRA_SEED"] = str(seed)
    if n is not None:
        env["LYRA_N"] = str(n)
    results = runner.test(
        hdl_toplevel=TOP,
        test_module="test_lyra",
        testcase=testcase,
        extra_env=env,
        waves=waves,
        build_dir=build_dir,
        test_dir=build_dir,
    )
    from cocotb_tools.check_results import get_results
    total, failed = get_results(results)
    print(f"GRID_MAC {grid}: {total - failed}/{total} tests passed")
    return failed


@pytest.mark.parametrize("grid", LAYOUTS)
def test_lyra(grid):                                # for pytest
    assert run(grid) == 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--grid", action="append", help="PE types, one char per PE, PE 3 first (1 = MAC); repeatable. "
                    f"Default: {', '.join(LAYOUTS)}")
    ap.add_argument("--waves", action="store_true")
    ap.add_argument("-k", dest="testcase", help="run only this test")
    ap.add_argument("--seed", type=int, help="seed of test_random")
    ap.add_argument("-n", type=int, help="scenarios in test_random")
    a = ap.parse_args()
    bad = sum(run(g, a.waves, a.testcase, a.seed, a.n) for g in (a.grid or LAYOUTS))
    sys.exit(1 if bad else 0)
