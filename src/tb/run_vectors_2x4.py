"""Replay the 2x4 kernel vectors (written by scripts/compare_arrays.py --vectors DIR) on the RTL, one build per layout.

    python src/scripts/compare_arrays.py --vectors src/scripts/vectors_2x4
    python src/tb/run_vectors_2x4.py                          # 11111111 (fir8) and 00001111 (chain)
    python src/tb/run_vectors_2x4.py --grid 00001111          # one layout
    python src/tb/run_vectors_2x4.py --vectors OTHER_DIR

Same build as run_tests.py (flop memory, Verilator, cocotb 2.1) with -DLYRA_ROWS=2 -DLYRA_COLS=4, and test_kernels.py as the test.
test_kernels runs only the vectors whose PE types match the layout, so each layout runs its own kernel and skips the other's.
"""
import argparse
import os
import sys
from pathlib import Path

from cocotb_tools.runner import get_runner

HERE = Path(__file__).resolve().parent
RTL = HERE.parent / "rtl"
SCRIPTS = HERE.parent / "scripts"
SOURCES = [RTL / "lyra.sv", *sorted((RTL / "core").glob("*.sv")), RTL / "top.sv"]
LAYOUTS = ["11111111", "00001111"]            # PE 7 first, 1 = MAC


def run(grid: str, vectors: Path) -> int:
    runner = get_runner(os.environ.get("SIM", "verilator"))
    build_dir = HERE / f"sim_build_2x4_{grid}"
    runner.build(
        sources=SOURCES,
        hdl_toplevel="lyra_top",
        defines={"LYRA_MEM_FLOPS": 1, "LYRA_ROWS": 2, "LYRA_COLS": 4},
        parameters={"GRID_MAC": int(grid, 2)},
        build_args=["-Wno-fatal", "-Wno-TIMESCALEMOD"],
        timescale=("1ns", "1ps"),
        build_dir=build_dir,
        always=True,
    )
    report = build_dir / "kernel_report.json"
    env = {"PYTHONPATH": os.pathsep.join([str(HERE), str(SCRIPTS), os.environ.get("PYTHONPATH", "")]),
           "LYRA_GRID_MAC": grid, "LYRA_ROWS": "2", "LYRA_COLS": "4",
           "LYRA_VECTORS": str(vectors), "LYRA_KERNEL_REPORT": str(report)}
    results = runner.test(hdl_toplevel="lyra_top", test_module="test_kernels", extra_env=env,
                          build_dir=build_dir, test_dir=build_dir)
    from cocotb_tools.check_results import get_results
    total, failed = get_results(results)
    print(f"GRID_MAC {grid}: {total - failed}/{total} tests passed; report {report}")
    return failed


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--grid", action="append", help=f"PE types, PE 7 first (1 = MAC); repeatable. Default: {', '.join(LAYOUTS)}")
    ap.add_argument("--vectors", default=str(SCRIPTS / "vectors_2x4"), help="directory of 2x4 vectors")
    a = ap.parse_args()
    bad = sum(run(g, Path(a.vectors)) for g in (a.grid or LAYOUTS))
    sys.exit(1 if bad else 0)
