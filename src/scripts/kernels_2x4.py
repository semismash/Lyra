# Kernels that need the 2x4 array (the scaled default). They sit next to kernels.py and import from it; nothing there changes.
#
#   fir8   8-tap transposed FIR on a snake path through all 8 PEs. Needs every PE to be a MAC (GRID_MAC = 11111111).
#   chain  FIR (4 MAC taps on row 0) -> scale (SRA) -> subtract threshold -> rectify (MAX with 0), all on chip.
#          Needs row 0 = MAC and row 1 = ALU (GRID_MAC = 00001111 in the string form: PE 7 first).
#
# The references are written from the maths with one register per stage, the way the PE model delays them, and do not
# use the PE objects.

from typing import List

from chip import sat, sra
from isa import AluConfig, AluOp, ArrayLoc, Params, Sel
from kernels import Kernel, fir

P24 = Params(rows=2, cols=4)

# Row 0 left to right, then back along row 1. Consecutive cells are neighbours, so it is a valid FIR path.
SNAKE: List[ArrayLoc] = [(0, 0), (0, 1), (0, 2), (0, 3), (1, 3), (1, 2), (1, 1), (1, 0)]
ROW0: List[ArrayLoc] = [(0, 0), (0, 1), (0, 2), (0, 3)]

FIR8_TAPS = [6, 12, 20, 26, 26, 20, 12, 6]        # smoothing filter, DC gain about 1 at shift 7


def fir8(h: List[int] = FIR8_TAPS, p: Params = P24, shift: int = 7) -> Kernel:
    assert len(h) == 8
    return fir(h, path=SNAKE, p=p, shift=shift)


def chain(h: List[int] = (16, 32, 32, 16), scale_shift: int = 1, thr: int = 20, p: Params = P24, shift: int = 7) -> Kernel:
    """y = max(sra(FIR(x), scale_shift) - thr, 0), seven PEs, one output per cycle after a 3-cycle pipeline fill.

    Row 0 (MAC):  four FIR taps, partial sums hop to the right; PE (0,3) holds the FIR output.
    Row 1 (ALU):  (1,3) SRA by CONST, reads (0,3) through N;  (1,2) SUB CONST, reads (1,3) through E;
                  (1,1) MAX with ZERO, reads (1,2) through E, and is the output;  (1,0) is an idle ALU PE
                  so that the whole row has one PE type."""
    assert len(h) == 4
    fk = fir(list(h), path=ROW0, p=p, shift=shift)
    cfgs = dict(fk.cfgs)
    cfgs[(1, 3)] = AluConfig(AluOp.SRA, Sel.N, Sel.CONST, scale_shift)
    cfgs[(1, 2)] = AluConfig(AluOp.SUB, Sel.E, Sel.CONST, thr)
    cfgs[(1, 1)] = AluConfig(AluOp.MAX, Sel.E, Sel.ZERO)
    cfgs[(1, 0)] = AluConfig(AluOp.ADD, Sel.ZERO, Sel.ZERO)

    def ref(xs: List[int]) -> List[int]:
        fir_out = fk.reference(xs)            # PE (0,3) register after each step
        f_prev = r1 = r2 = 0                  # every register resets to 0 and every stage reads the PREVIOUS value of its source
        out = []
        for f_now in fir_out:
            n1 = sat(sra(f_prev, scale_shift & (p.data_w - 1)), p.data_w)
            n2 = sat(r1 - thr, p.data_w)
            n3 = max(r2, 0)
            f_prev, r1, r2 = f_now, n1, n2
            out.append(n3)
        return out

    return Kernel("chain_fir4_scale_thr", p, cfgs, (1, 1), ref,
                  "FIR4 -> SRA -> SUB threshold -> MAX 0, seven PEs, three pipeline stages after the FIR")


def kernels_2x4() -> dict:
    ks = [fir8(), chain()]
    return {k.name: k for k in ks}
