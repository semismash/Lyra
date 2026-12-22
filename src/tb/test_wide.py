"""ALU on full 16-bit operands (cocotb 2.1). Independent of chip.py.

test_ops.py checks the ALU on int8 operands (samples and constants). Here both operands are 16-bit accumulator values, which
is the only way a real kernel reaches the upper bits: PE3 computes `op(N, W)`, where N is PE1's accumulator (value a) and W is
PE2's accumulator (value b). a and b are built by letting PE1 and PE2 count up (or down) on the sample bus, one after the other,
and are then held. The accumulators survive a program reload, so one pair (a, b) is tested with all 8 ALU ops by reloading
PE3's config. The expected result comes from plain Python integer arithmetic on the 16-bit two's complement values.

uo_out shows the result saturated to 8 bits. Only the sign and an in-range value are visible, so the operand pairs include many
that give an in-range result for each op (zero, small, equal or complementary values).

Needs: 2x2 array, 16-bit data, PE3 an ALU (layouts 0000 and 0110). Otherwise the test is skipped.

Environment variables:
    LYRA_WIDE_SET   "quick" (6 values, 36 pairs) or "full" (16 values, 256 pairs, default)
"""
import os
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from chip import Pins, cycles_to_done                                                          # noqa: E402
from isa import AluConfig, AluOp, End, LdCtx, Out, Sel, program_cycles                         # noqa: E402
from test_lyra import GRID_MAC, P, count_cfg, drive, hold_cfg, idle, load, reset              # noqa: E402

FULL_SET = [-32768, -32767, -16385, -4096, -257, -129, -128, -1, 0, 1, 127, 128, 256, 4097, 16384, 32767]
QUICK_SET = [-32768, -129, -1, 0, 127, 32767]
VALUES = QUICK_SET if os.environ.get("LYRA_WIDE_SET", "full") == "quick" else FULL_SET


def sat8(v: int) -> int:
    return max(-128, min(127, v))


def ramp(v: int) -> list[int]:
    """Sample bytes that make a counting accumulator (acc += sample) reach exactly v (|v| <= 32768) without ever leaving 16 bits."""
    if v >= 0:
        q, r = divmod(v, 127)
        return [127] * q + [r]
    q, r = divmod(-v, 128)
    return [0x80] * q + [(-r) & 0xFF]


def ref(op: AluOp, a: int, b: int) -> int:
    match op:
        case AluOp.ADD: return a + b
        case AluOp.SUB: return a - b
        case AluOp.AND: return a & b
        case AluOp.OR:  return a | b
        case AluOp.XOR: return a ^ b
        case AluOp.SRA: return a >> (b & 15)
        case AluOp.MIN: return min(a, b)
        case AluOp.MAX: return max(a, b)


def settle(prog) -> int:
    return cycles_to_done(program_cycles(prog, P)) + 6


@cocotb.test()
async def test_wide_alu(dut):
    if (P.rows, P.cols, P.data_w) != (2, 2, 16) or GRID_MAC[3]:
        dut._log.info("needs a 2x2 array, 16-bit data and an ALU at PE3: skipped")
        return
    p1 = [LdCtx(0, 1, count_cfg(1)), LdCtx(0, 2, hold_cfg(2)), End()]       # PE1 counts, PE2 holds
    p2 = [LdCtx(0, 1, hold_cfg(1)), LdCtx(0, 2, count_cfg(2)), End()]       # PE1 holds, PE2 counts
    bad, n = [], 0
    for a in VALUES:
        for b in VALUES:
            stim = idle(2)
            pins, _ = load(p1)
            stim += pins + idle(settle(p1)) + [Pins(s) for s in ramp(a)] + idle(3)
            pins, _ = load(p2)
            stim += pins + idle(settle(p2)) + [Pins(s) for s in ramp(b)] + idle(3)
            reads = []
            for op in AluOp:
                p3 = [LdCtx(0, 2, hold_cfg(2)), LdCtx(0, 3, AluConfig(op, Sel.N, Sel.W, 0)), Out(3), End()]
                pins, _ = load(p3)
                stim += pins + idle(settle(p3))
                reads.append((op, len(stim)))
                stim += idle(4)
            await reset(dut)
            got = [o.uo_out for o in await drive(dut, stim)]
            for op, at in reads:
                want = sat8(ref(op, a, b)) & 0xFF
                seen = got[at:at + 4]
                n += 1
                if any(v != want for v in seen):
                    bad.append((op.name, a, b, want, seen))
    dut._log.info(f"{n} (op, a, b) combinations checked, {len(bad)} wrong")
    assert not bad, f"{len(bad)} wrong results; first (op, a, b, expected, uo_out around the read): {bad[:4]}"
