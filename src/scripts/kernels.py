# reference kernels for the golden model
#
# A Kernel bundles: a per-PE config, which PE is the output, and a FUNCTIONAL
# reference (plain Python, no PE objects). The reference is written from the
# maths and the arithmetic spec, NOT from the PE model, so a bug in one shows
# up as a mismatch against the other.

from dataclasses import dataclass
from typing import Callable, Dict, List

from isa import AluConfig, AluOp, ArrayLoc, ArrayType, MacConfig, Params, PEConfig, Sel
from chip import sat, sra

# Walk around the 2x2 ring. Any 4 consecutive cells form a valid chain.
U_PATH: List[ArrayLoc] = [(0, 0), (0, 1), (1, 1), (1, 0)]


@dataclass
class Kernel:
    name: str
    p: Params
    cfgs: ArrayType[PEConfig]
    out_loc: ArrayLoc                              # the PE whose register is the result
    reference: Callable[[List[int]], List[int]]    # samples -> expected out_loc register after each step
    note: str = ""


def pass_(sel: Sel, const: int = 0) -> AluConfig:
    return AluConfig(AluOp.ADD, sel, Sel.ZERO, const)


def sel_toward(dst: ArrayLoc, src: ArrayLoc) -> Sel:
    """Which input select on `dst` reads the register of the adjacent PE `src`."""
    d = (src[0] - dst[0], src[1] - dst[1])
    table = {(-1, 0): Sel.N, (1, 0): Sel.S, (0, 1): Sel.E, (0, -1): Sel.W}
    if d not in table:
        raise ValueError(f"{src} is not adjacent to {dst}")
    return table[d]


# --- FIR (the chip demo kernel) -------------------------------------------------
def fir(h: List[int], path: List[ArrayLoc] = U_PATH, p: Params = Params(), shift: int = 7) -> Kernel:
    """Transposed-form FIR: the sample is broadcast to every PE, partial sums hop along `path`.
    path[0] holds the LAST tap; the output is the last PE in the path (tap h[0])."""
    assert len(h) == len(path)
    taps = list(reversed(h))
    cfgs: ArrayType[PEConfig] = {}
    for i, loc in enumerate(path):
        sel_c = Sel.ZERO if i == 0 else sel_toward(loc, path[i - 1])
        cfgs[loc] = MacConfig(Sel.SAMPLE, Sel.CONST, sel_c, const=taps[i], shift=shift)

    def ref(xs: List[int]) -> List[int]:
        # y[n] = sum_k floor(h[k]*x[n-k] / 2^shift), saturated. Assumes the partial sums
        # never overflow data_w on the way (true for in-range Q1.7 data).
        out = []
        for n in range(len(xs)):
            acc = 0
            for k, hk in enumerate(h):
                if n - k >= 0:
                    acc += sra(hk * xs[n - k], shift)
            out.append(sat(acc, p.data_w))
        return out

    return Kernel(f"fir{len(h)}", p, cfgs, path[-1], ref,
                  "transposed FIR; partial sums hop along the path, one hop per cycle")


# --- reduction (single MAC accumulating) ---------------------------------------
def weighted_sum(w: int, p: Params = Params(), shift: int = 7, name: str = "weighted_sum") -> Kernel:
    """acc += floor(w*x / 2^shift) every cycle (a MAC PE with C = SELF).
    Read the result at the cycle you choose."""
    cfg = MacConfig(Sel.SAMPLE, Sel.CONST, Sel.SELF, w, shift)

    def ref(xs: List[int]) -> List[int]:
        acc, out = 0, []
        for x in xs:
            acc = sat(acc + sra(w * x, shift), p.data_w)   # saturates at every step, like the PE
            out.append(acc)
        return out

    return Kernel(name, p, {(0, 0): cfg}, (0, 0), ref,
                  "single-PE accumulate; no per-PE counters, the host reads at a known cycle")


# --- ALU kernels ----------------------------------------------------------------
def running_max(p: Params = Params()) -> Kernel:
    cfg = AluConfig(AluOp.MAX, Sel.SAMPLE, Sel.SELF)

    def ref(xs):
        acc, out = 0, []                  # register resets to 0, so the max is at least 0
        for x in xs:
            acc = max(acc, x); out.append(acc)
        return out

    return Kernel("running_max", p, {(0, 0): cfg}, (0, 0), ref,
                  "note: starts from the reset value 0, so an all-negative stream stays 0")


def running_min(p: Params = Params()) -> Kernel:
    cfg = AluConfig(AluOp.MIN, Sel.SAMPLE, Sel.SELF)

    def ref(xs):
        acc, out = 0, []
        for x in xs:
            acc = min(acc, x); out.append(acc)
        return out

    return Kernel("running_min", p, {(0, 0): cfg}, (0, 0), ref,
                  "note: starts from the reset value 0, so an all-positive stream stays 0")


def first_difference(p: Params = Params()) -> Kernel:
    """y[t] = x[t] - x[t-1]: PE(0,0) delays the sample by one hop, PE(0,1) subtracts it."""
    cfgs = {
        (0, 0): pass_(Sel.SAMPLE),
        (0, 1): AluConfig(AluOp.SUB, Sel.SAMPLE, Sel.W),
    }

    def ref(xs):
        prev, out = 0, []
        for x in xs:
            out.append(sat(x - prev, p.data_w)); prev = x
        return out

    return Kernel("first_difference", p, cfgs, (0, 1), ref, "two PEs, one neighbour read")


# --- interconnect kernels --------------------------------------------------------
def delay_line(path: List[ArrayLoc] = U_PATH, p: Params = Params()) -> Kernel:
    """pass-through chain (ADD with B = ZERO): the sample enters path[0] and moves one hop per cycle.
    Output is the last PE: y[t] = x[t - (len(path) - 1)]."""
    cfgs: ArrayType[PEConfig] = {}
    for i, loc in enumerate(path):
        a = Sel.SAMPLE if i == 0 else sel_toward(loc, path[i - 1])
        cfgs[loc] = pass_(a)
    d = len(path) - 1

    def ref(xs):
        return [xs[t - d] if t - d >= 0 else 0 for t in range(len(xs))]

    return Kernel(f"delay{d}", p, cfgs, path[-1], ref, "one hop = one registered cycle")


def edge_probe(sel: Sel, p: Params = Params()) -> Kernel:
    """A lone PE adds `sel` to the sample. A side with no neighbour must read 0."""
    cfg = AluConfig(AluOp.ADD, Sel.SAMPLE, sel)

    def ref(xs):
        return [sat(x, p.data_w) for x in xs]       # the probed side contributes 0

    return Kernel(f"edge_{sel.name}", p, {(0, 0): cfg}, (0, 0), ref, "edges and absent PEs read as 0")


def mul_probe(const: int, shift: int, p: Params = Params()) -> Kernel:
    """y = sat16(floor(const * x / 2^shift)): with const = -128 and x = -128 the register hits +16384 >> shift."""
    cfg = MacConfig(Sel.SAMPLE, Sel.CONST, Sel.ZERO, const, shift)
    return Kernel(f"mul_c{const}_s{shift}", p, {(0, 0): cfg}, (0, 0),
                  lambda xs: [sat(sra(const * x, shift), p.data_w) for x in xs], "multiplier corners")


def sra_probe(a: int = -128, p: Params = Params()) -> Kernel:
    """y = a >> (x & (data_w-1)); x supplies B, so negative x and x >= 16 exercise the mask. ALU PE (needs GRID_MAC bit 0 = 0)."""
    cfg = AluConfig(AluOp.SRA, Sel.CONST, Sel.SAMPLE, a)
    return Kernel("sra_probe", p, {(0, 0): cfg}, (0, 0),
                  lambda xs: [sra(a, x & (p.data_w - 1)) for x in xs], "shift amount is masked to log2(data_w) bits")


# --- registry used by the runner / tests -----------------------------------------
def default_kernels() -> Dict[str, Kernel]:
    ks = [
        fir([64, 32, -16, 8]),
        weighted_sum(64),
        running_max(),
        running_min(),
        first_difference(),
        delay_line(),
        edge_probe(Sel.N),
        weighted_sum(127, shift=0, name="acc_sat_pos"),
        weighted_sum(-128, shift=0, name="acc_sat_neg"),
        mul_probe(-128, 0),
        mul_probe(-128, 7),
        sra_probe(),
    ]
    return {k.name: k for k in ks}