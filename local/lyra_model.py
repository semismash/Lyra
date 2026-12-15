"""Lyra golden model: skeleton.

Rules for this file:
  * Written from spec/spec.md only. Never copy behaviour from the RTL.
  * Pure Python integers. Widths are enforced by to_signed / sat, never assumed.
  * The only things shared with the RTL are the config word layout and the
    test-vector file format.

Build order (each step is small and testable on its own):
  1. arithmetic primitives          (done below, add edge-case tests)
  2. config fields                  (fill in from the spec)
  3. pe_step                        (TODO)
  4. ArrayModel with two-phase step (TODO)
  5. functional references          (TODO)
  6. vector files                   (TODO)
"""
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Tuple
import json


# --------------------------------------------------------------------------
# 0. Parameters. Mirror the RTL parameter names so the two stay comparable.
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Params:
    rows: int = 2
    cols: int = 2
    in_w: int = 8        # width of samples and coefficients
    data_w: int = 16     # width of links, output register and accumulator
    shift_w: int = 3     # bits in the SHIFT field


# --------------------------------------------------------------------------
# 1. Arithmetic primitives. Written from the spec's number-format section.
# --------------------------------------------------------------------------
def to_signed(x: int, bits: int) -> int:
    """Interpret the low `bits` bits of x as a two's-complement number."""
    x &= (1 << bits) - 1
    return x - (1 << bits) if x >> (bits - 1) else x


def sat(x: int, bits: int) -> int:
    """Clamp x to the signed range of `bits` bits."""
    lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return max(lo, min(hi, x))


def sra(x: int, n: int) -> int:
    """Arithmetic right shift. Python's >> on ints already floors toward minus infinity."""
    return x >> n


# --------------------------------------------------------------------------
# 2. Config. Fill the enums and fields in from the spec once they are settled.
# --------------------------------------------------------------------------
class Op(Enum):
    # High-priority ALU ops
    PASS = auto(); ADD = auto(); SUB = auto()
    AND = auto(); OR = auto(); XOR = auto()
    SRA = auto(); MIN = auto(); MAX = auto()
    # MAC modes;
    MUL = auto(); MULADD = auto(); MAC = auto()
    # Low-priority ALU ops (FPGA instance): add when needed


class Sel(Enum):
    """Where an operand comes from."""
    N = auto(); E = auto(); S = auto(); W = auto()
    SAMPLE = auto()   # the sample bus
    CONST = auto()
    SELF = auto()     # this PE's own register (gives accumulate)
    ZERO = auto()


@dataclass
class PECfg:
    op: Op = Op.PASS
    sel_a: Sel = Sel.ZERO
    sel_b: Sel = Sel.ZERO
    sel_c: Sel = Sel.ZERO
    const: int = 0
    shift: int = 0
    reduce_n: int = 0       # products per reduction, 0 = no reduction
    start_delay: int = 0


@dataclass
class PEState:
    reg: int = 0            # the single data register: output and accumulator
    count: int = 0          # reduction counter
    delay_left: int = 0     # start-delay counter


# --------------------------------------------------------------------------
# 3. One PE step. A pure function: current state and inputs in, next state out.
# --------------------------------------------------------------------------
def pe_step(p: Params, cfg: PECfg, st: PEState, a: int, b: int, c: int) -> PEState:
    """Return the PE's next state.

    a, b, c are the already-selected operand values for this cycle.
    TODO: implement from the spec, in this order:
      - if start delay is still running: hold the register, count down, return
      - compute the result for cfg.op (ALU op, or MUL / MULADD)
      - apply SHIFT then saturate to p.data_w (MULADD shifts the product BEFORE adding c)
      - handle the reduction counter and the clear after reduce_n products
    """
    raise NotImplementedError


# --------------------------------------------------------------------------
# 4. The array model. Two-phase update: compute every next state from the
#    CURRENT registers, then commit them all at once.
# --------------------------------------------------------------------------
class ArrayModel:
    def __init__(self, p: Params):
        self.p = p
        self.cfg: Dict[Tuple[int, int], PECfg] = {}
        self.state: Dict[Tuple[int, int], PEState] = {}
        self.reset()

    def reset(self) -> None:
        self.state = {(r, c): PEState() for r in range(self.p.rows) for c in range(self.p.cols)}
        self.cycle = 0

    def load_config(self, cfg: Dict[Tuple[int, int], PECfg]) -> None:
        self.cfg = cfg

    def operand(self, pe: Tuple[int, int], sel: Sel, sample: int) -> int:
        """TODO: map a Sel to a value. N/E/S/W read the neighbour's CURRENT register;
        decide (from the spec) what an edge PE sees on a side with no neighbour."""
        raise NotImplementedError

    def step(self, sample: int) -> Dict[Tuple[int, int], int]:
        """Advance one clock. Returns every PE's register after the clock."""
        nxt = {}
        for pe, cfg in self.cfg.items():
            a = self.operand(pe, cfg.sel_a, sample)
            b = self.operand(pe, cfg.sel_b, sample)
            c = self.operand(pe, cfg.sel_c, sample)
            nxt[pe] = pe_step(self.p, cfg, self.state[pe], a, b, c)
        self.state = nxt                      # commit all at once
        self.cycle += 1
        return {pe: s.reg for pe, s in self.state.items()}

    def run(self, samples: List[int]) -> List[Dict[Tuple[int, int], int]]:
        """Run the model over a sample stream; return the per-cycle trace."""
        return [self.step(s) for s in samples]


# --------------------------------------------------------------------------
# 5. Functional references: what the kernel's answer should be.
# --------------------------------------------------------------------------
def fir_ref(samples: List[int], coeffs: List[int], shift: int, out_bits: int) -> List[int]:
    """TODO: bit-exact FIR using the spec's scaling and saturation rules.
    Check: an impulse input must return the coefficients (scaled)."""
    raise NotImplementedError


def dot_ref(a: List[int], b: List[int], shift: int, out_bits: int) -> int:
    """TODO: bit-exact dot product."""
    raise NotImplementedError


# --------------------------------------------------------------------------
# 6. Vector files: the shared test format replayed at every level.
# --------------------------------------------------------------------------
def write_vector(path: str, name: str, cfg_bits: List[int], samples: List[int],
                 expected_out: List[int], expected_cycles: int) -> None:
    with open(path, "w") as f:
        json.dump({"name": name, "cfg_bits": cfg_bits, "samples": samples,
                   "expected_out": expected_out, "expected_cycles": expected_cycles}, f, indent=1)


# --------------------------------------------------------------------------
# Self-test for the primitives. Add the edge cases from the spec.
# --------------------------------------------------------------------------
def _selftest() -> None:
    assert to_signed(0xFF, 8) == -1
    assert to_signed(0x80, 8) == -128
    assert to_signed(0x7F, 8) == 127
    assert sat(200, 8) == 127 and sat(-200, 8) == -128
    assert sat(127, 8) == 127 and sat(-128, 8) == -128
    assert sra(-1, 3) == -1          # floors toward minus infinity
    assert sra(-9, 1) == -5
    assert sra(9, 1) == 4
    print("primitive self-test passed")


if __name__ == "__main__":
    _selftest()
