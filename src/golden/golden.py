# golden reference model

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Tuple, TypeAlias
import json

type ArrayLoc = Tuple[int, int]
type ArrayType[T] = Dict[ArrayLoc, T]

# Parameter class
@dataclass(frozen=True)
class Params:
    rows: int = 2
    cols: int = 2
    in_w: int = 8
    data_w: int = 16
    shift_w: int = 3

# Config
class Op(Enum):     # PE Ops
    PASS = auto(); ADD = auto(); SUB = auto()
    AND = auto(); OR = auto(); XOR = auto()
    SRA = auto(); MIN = auto(); MAX = auto()
    MUL = auto(); MULADD = auto()

class Sel(Enum):    # Select Input
    N = auto(); E = auto(); S = auto(); W = auto()
    SAMPLE = auto()
    CONST = auto()
    SELF = auto()
    ZERO = auto()

@dataclass
class PEConfig:
    op: Op = Op.PASS
    sel_a: Sel = Sel.ZERO
    sel_b: Sel = Sel.ZERO
    sel_c: Sel = Sel.ZERO
    const: int = 0
    shift: int = 0
    reduce_n: int = 0       # products per reduction; 0 = no reduction
    start_delay: int = 0    # delay in cycles

@dataclass
class PEState:
    reg_acc: int = 0        # accumulator
    count: int = 0          # counts left (N)
    delay_left: int = 0     # delay counter (in cycles)

# Reference Model for Array
class RefArrayModel:
    cycle: int; p: Params; cfg: PEConfig; state: PEState

    def __init__(self, p: Params):
        self.p = p  # RefArrayModel parameters
        self.cfg: ArrayType[PEConfig] = {} # config array
        self.state: ArrayType[PEState] = {} # state array
        self.reset()

    def reset(self) -> None:
        self.state = {(r, c): PEState() for r in range(self.p.rows) for c in range(self.p.cols)}
        self.cycle = 0

    def load_cfg(self, cfg: PEConfig) -> None:
        self.cfg = cfg

    def operand(self, pe: ArrayLoc, sel: Sel, sample: int) -> int:
        """TODO: map a Sel to a value. N/E/S/W read the neighbour's CURRENT register;
        decide (from the spec) what an edge PE sees on a side with no neighbour."""
        raise NotImplementedError

    def step(self, sample: int) -> ArrayType[int]:
        nxt = {}
        for pe, cfg in self.cfg.items():
            a = self.operand(pe, cfg.sel_a, sample)
            b = self.operand(pe, cfg.sel_b, sample)
            c = self.operand(pe, cfg.sel_c, sample)
            nxt[pe] = pe_step(self.p, cfg, self.state[pe], a, b, c)
        self.state = nxt                      # commit all at once
        self.cycle += 1
        return {pe: s.reg for pe, s in self.state.items()}

    def run(self, samples: List[int]) -> List[ArrayType[int]]:
        return [self.step(s) for s in samples]
