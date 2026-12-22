"""Operation-level tests for lyra_top (cocotb 2.1). Independent of chip.py.

Every expected value below comes from plain Python arithmetic written from the spec, not from the reference model, so a
mistake that the model and the RTL share would show up here. The chip is observed through uo_out only, which is the
accumulator of the selected PE saturated to 8 bits, so each test uses configurations whose result fits (or deliberately
saturates) in that window.

    test_alu_ops       every ALU op x every ALU PE x many constants, all 256 sample values:   acc = op(sample, const)
    test_mac_ops       every MAC shift x every MAC PE x C source x constants, all 256 samples: acc = (sample*const >> shift) + c
    test_connectivity  every PE reads each of N/E/S/W: the neighbour's value, or 0 where there is no neighbour
    test_lag           (helper test) the output lags the sample bus by a fixed number of clocks; it must be one number

Environment variables:
    LYRA_GRID_MAC   PE types of the DUT (same meaning as in test_lyra.py)
    LYRA_OPS_FULL   1 = all 256 constants per op (about 20 times longer), default: a set of 24 edge and random constants
"""
import os
import random
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from chip import Pins, cycles_to_done                                          # noqa: E402
from isa import AluConfig, AluOp, End, LdCtx, MacConfig, Out, Sel, program_cycles   # noqa: E402
from test_lyra import GRID_MAC, P, drive, idle, load, reset                    # noqa: E402

FULL = os.environ.get("LYRA_OPS_FULL", "0") == "1"
SAMPLES = list(range(-128, 128))
EDGE_CONSTS = [-128, -127, -64, -17, -8, -2, -1, 0, 1, 2, 7, 8, 15, 16, 17, 31, 64, 126, 127]
CONSTS = list(range(-128, 128)) if FULL else EDGE_CONSTS + random.Random(11).sample(range(-128, 128), 5)
TAIL = 8
LAG = None                                  # set by calibrate(), the same for every PE


def sat8(v: int) -> int:
    return max(-128, min(127, v))


def byte(v: int) -> int:
    return v & 0xFF


async def stream(dut, prog, samples):
    """Reset, load `prog`, wait for it to finish, then present `samples` one per clock (ui_in is held at 0 until then).
    Returns (preroll, outs): uo_out for 8 clocks before the first sample, and from the first sample on."""
    await reset(dut)
    pins, _ = load(prog)
    gap = cycles_to_done(program_cycles(prog, P)) + 4
    stim = idle(2) + pins + idle(gap) + [Pins(s & 0xFF) for s in samples] + idle(TAIL)
    got = [o.uo_out for o in await drive(dut, stim)]
    start = 2 + len(pins) + gap
    return got[start - 8:start], got[start:]


def pass_through(pe: int):
    """acc = sample, for either PE type."""
    if GRID_MAC[pe]:
        return MacConfig(Sel.SAMPLE, Sel.CONST, Sel.ZERO, 1, 0)
    return AluConfig(AluOp.ADD, Sel.SAMPLE, Sel.ZERO, 0)


async def calibrate(dut) -> int:
    """Find the number of clocks between a sample on ui_in and its result on uo_out, using acc = sample. It must be exactly
    one value for the whole chip. The tests below check every output at this lag."""
    global LAG
    if LAG is not None:
        return LAG
    rng = random.Random(3)
    samples = [-128, 127, 0, 1, -1] + [rng.randint(-128, 127) for _ in range(59)]
    found = set()
    for pe in range(P.n_pe):
        _, outs = await stream(dut, [LdCtx(0, pe, pass_through(pe)), Out(pe), End()], samples)
        fits = {lag for lag in range(0, 6) if all(outs[n + lag] == byte(s) for n, s in enumerate(samples))}
        assert fits, f"PE{pe}: uo_out never equals the sample at a fixed lag of 0..5 clocks: {outs[:12]}"
        found = fits if not found else found & fits
        assert found, f"PE{pe}: lag differs from the other PEs"
    assert len(found) == 1, f"lag is not unique: {sorted(found)}"
    LAG = found.pop()
    dut._log.info(f"output lag: {LAG} clocks after the sample")
    return LAG


def check_outs(outs, preroll, samples, expect, lag, what):
    """expect(sample) -> the uo_out byte that sample must produce, `lag` clocks later. (None of these configs reads its own
    accumulator, so the result never depends on what came before and the pre-roll is not checked.)"""
    bad = [(n, s, expect(s), outs[n + lag]) for n, s in enumerate(samples) if outs[n + lag] != expect(s)]
    assert not bad, f"{what}: {len(bad)} wrong outputs; first (index, sample, expected, got): {bad[:3]}"


def alu_ref(op: AluOp, a: int, b: int) -> int:
    match op:
        case AluOp.ADD: return a + b
        case AluOp.SUB: return a - b
        case AluOp.AND: return a & b
        case AluOp.OR:  return a | b
        case AluOp.XOR: return a ^ b
        case AluOp.SRA: return a >> (b & (P.data_w - 1))
        case AluOp.MIN: return min(a, b)
        case AluOp.MAX: return max(a, b)


@cocotb.test()
async def test_lag(dut):
    """The sample-to-output lag is one fixed number for every PE and every PE type."""
    await calibrate(dut)


@cocotb.test()
async def test_alu_ops(dut):
    """acc = op(sample, const) for all 8 ALU ops, all 256 samples, and the constants in CONSTS, on every ALU PE."""
    lag = await calibrate(dut)
    pes = [pe for pe in range(P.n_pe) if not GRID_MAC[pe]]
    if not pes:
        dut._log.info("no ALU PE in this layout: skipped")
        return
    for pe in pes:
        for op in AluOp:
            for k in CONSTS:
                prog = [LdCtx(0, pe, AluConfig(op, Sel.SAMPLE, Sel.CONST, k)), Out(pe), End()]
                pre, outs = await stream(dut, prog, SAMPLES)
                check_outs(outs, pre, SAMPLES, lambda s: byte(sat8(alu_ref(op, s, k))), lag, f"ALU PE{pe} {op.name} const {k}")


@cocotb.test()
async def test_mac_ops(dut):
    """acc = ((sample * const) >> shift) + c for every shift 0..7, c in {0, sample}, all 256 samples, on every MAC PE."""
    lag = await calibrate(dut)
    pes = [pe for pe in range(P.n_pe) if GRID_MAC[pe]]
    if not pes:
        dut._log.info("no MAC PE in this layout: skipped")
        return
    consts = CONSTS if FULL else CONSTS[::2] + [-128, 127]          # the MAC grid is 8 shifts x 2 sources: keep it shorter
    for pe in pes:
        for shift in range(8):
            for csel in (Sel.ZERO, Sel.SAMPLE):
                for k in consts:
                    prog = [LdCtx(0, pe, MacConfig(Sel.SAMPLE, Sel.CONST, csel, k, shift)), Out(pe), End()]
                    pre, outs = await stream(dut, prog, SAMPLES)
                    expect = lambda s: byte(sat8(((s * k) >> shift) + (s if csel is Sel.SAMPLE else 0)))
                    check_outs(outs, pre, SAMPLES, expect, lag, f"MAC PE{pe} shift {shift} C={csel.name} const {k}")


DIRS = {Sel.N: (-1, 0), Sel.S: (1, 0), Sel.E: (0, 1), Sel.W: (0, -1)}


@cocotb.test()
async def test_connectivity(dut):
    """Each PE under test reads one of N/E/S/W. The other PEs hold distinct constants (11, 31, 51, 71 by PE number), so the
    value that arrives says which PE was read. An edge side must read 0."""
    await calibrate(dut)
    rows, cols = P.rows, P.cols
    const_of = lambda j: 11 + 20 * j if j < 6 else -(5 + 12 * (j - 6))      # distinct and non-zero for up to 16 PEs (11, 31, 51, 71 on a 2x2)
    for i in range(P.n_pe):
        for sel, (dr, dc) in DIRS.items():
            r, c = divmod(i, cols)
            nr, nc = r + dr, c + dc
            want = const_of(nr * cols + nc) if 0 <= nr < rows and 0 <= nc < cols else 0
            prog = []
            for j in range(P.n_pe):
                if j == i:
                    cfg = MacConfig(sel, Sel.CONST, Sel.ZERO, 1, 0) if GRID_MAC[j] else AluConfig(AluOp.ADD, sel, Sel.ZERO, 0)
                else:
                    cfg = (MacConfig(Sel.ZERO, Sel.ZERO, Sel.CONST, const_of(j), 0) if GRID_MAC[j]
                           else AluConfig(AluOp.ADD, Sel.CONST, Sel.ZERO, const_of(j)))
                prog.append(LdCtx(0, j, cfg))
            _, outs = await stream(dut, prog + [Out(i), End()], [0] * 12)
            # [scaled] uo_out is an unsigned byte, so compare against byte(want)
            assert all(v == byte(want) for v in outs[6:12]), \
                f"PE{i} reading {sel.name}: expected {byte(want)}, got {outs[6:12]}"
