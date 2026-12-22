"""Kernel test vectors replayed on the RTL (cocotb 2.1). Independent of chip.py at run time.

The vectors in src/scripts/vectors/*.json are written by scripts/runner.py. Each one holds a kernel's PE configs, a sample
stream, and the expected uo_out for every sample. runner.py only writes a vector after checking the model against the
kernel's functional reference, which is written from the maths (scripts/kernels.py), so the expected values here are
mathematical results, not what the model happens to produce.

For every vector whose PE types match this DUT build (LYRA_GRID_MAC) the test loads the configs through the real program
path (LDCTX per PE, OUT, END), waits for `done`, streams the samples, and compares uo_out with the expected values. The
sample-to-output lag is found by the test (one value, 0..5 clocks, must fit every vector).

Environment variables:
    LYRA_GRID_MAC       PE types of the DUT build; only vectors with this layout run
    LYRA_VECTORS        directory of vectors (default scripts/vectors)
    LYRA_KERNEL_REPORT  if set, a JSON file that receives one record per vector
"""
import json
import os
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from chip import Pins, cycles_to_done                                                    # noqa: E402
from isa import AluConfig, AluOp, End, LdCtx, MacConfig, Out, Sel, program_cycles       # noqa: E402
from test_lyra import GM, P, drive, idle, load, reset                                    # noqa: E402

VECDIR = Path(os.environ.get("LYRA_VECTORS", HERE.parent / "scripts" / "vectors"))
REPORT = os.environ.get("LYRA_KERNEL_REPORT")
TAIL = 8


def grid_of(v: dict) -> str:
    """PE 3 first, 1 = MAC: the string the RTL build and LYRA_GRID_MAC use."""
    return "".join(str(b) for b in reversed(v["grid_mac"]))


def cfg_of(d: dict):
    if d["kind"] == "mac":
        return MacConfig(Sel[d["sel_a"]], Sel[d["sel_b"]], Sel[d["sel_c"]], d["const"], d["shift"])
    return AluConfig(AluOp[d["op"]], Sel[d["sel_a"]], Sel[d["sel_b"]], d["const"])


def program_of(v: dict):
    cols = v["params"]["cols"]
    prog = [LdCtx(0, int(rc.split(",")[0]) * cols + int(rc.split(",")[1]), cfg_of(d)) for rc, d in v["config"].items()]
    return prog + [Out(v["out_pe"][0] * cols + v["out_pe"][1]), End()]


async def replay(dut, v: dict):
    prog = program_of(v)
    await reset(dut)
    pins, _ = load(prog)
    gap = cycles_to_done(program_cycles(prog, P)) + 4
    samples = v["sample_bytes"]
    stim = idle(2) + pins + idle(gap) + [Pins(s) for s in samples] + idle(TAIL)
    got = [o.uo_out for o in await drive(dut, stim)]
    start = 2 + len(pins) + gap
    return got[start - 8:start], got[start:]


@cocotb.test()
async def test_vectors(dut):
    """Replay every vector that matches this build. All must match at one common lag."""
    if P.data_w != 16:
        dut._log.info(f"data width {P.data_w}: the vectors are 16-bit results, skipped")
        return
    files = sorted(f for f in VECDIR.glob("*.json")
                   if grid_of(json.loads(f.read_text())) == GM
                   and (json.loads(f.read_text())["params"]["rows"], json.loads(f.read_text())["params"]["cols"]) == (P.rows, P.cols))
    if not files:
        dut._log.info(f"no vectors for layout {GM}: skipped")
        return
    records, lags = [], None
    for f in files:
        v = json.loads(f.read_text())
        pre, outs = await replay(dut, v)
        exp = v["expected_uo_out"]
        fits = {lag for lag in range(0, 6) if all(outs[n + lag] == e for n, e in enumerate(exp))}
        rec = {"vector": f.stem, "kernel": v["kernel"], "samples": len(exp), "lags_that_fit": sorted(fits), "ok": bool(fits)}
        if not fits:
            lag = 1
            rec["first_mismatch"] = next((n for n, e in enumerate(exp) if outs[n + lag] != e), None)
            rec["expected"] = exp[:8]
            rec["got_at_lag1"] = outs[lag:lag + 8]
        records.append(rec)
        lags = fits if lags is None else (lags & fits if fits else lags)
        dut._log.info(f"vector {f.stem}: {'ok' if rec['ok'] else 'FAIL'} (lags {rec['lags_that_fit']})")
    # vectors that fit many lags (flat outputs) say nothing about the lag; the rest must agree on one value
    pinned = [set(r["lags_that_fit"]) for r in records if 0 < len(r["lags_that_fit"]) < 4]
    common = set.intersection(*pinned) if pinned else set()
    lag_ok = (not pinned) or len(common) == 1
    for r in records:
        r["common_lag"] = sorted(common)
        if len(common) == 1 and not set(common) <= set(r["lags_that_fit"]):
            r["ok"] = False                      # fits only at some other lag than the rest of the chip
    if REPORT:
        Path(REPORT).write_text(json.dumps({"layout": GM, "lag": sorted(common), "vectors": records}, indent=2))
    failed = [r["vector"] for r in records if not r["ok"]]
    assert not failed, f"vectors that do not match the expected outputs: {failed}"
    assert lag_ok, f"the vectors do not agree on one sample-to-output lag: {[sorted(p) for p in pinned]}"
