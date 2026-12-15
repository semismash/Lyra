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
    # ALU
    PASS = auto(); ADD = auto(); SUB = auto()
    AND = auto(); OR = auto(); XOR = auto()
    SRA = auto(); MIN = auto(); MAX = auto()
    # MAC
    MUL = auto(); MULADD = auto(); MAC = auto()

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

@dataclass
class PEState:
    acc: int = 0        # accumulator

# Reference Model for PE
class PERef:
    pe_loc: ArrayLoc; cfg: PEConfig; state: PEState
    n: PEState; e: PEState; s: PEState; w: PEState 

    def __init__(self, cfg: PEConfig):
        self.cfg = cfg; self.state = PEState()

    def read(self, sel: Sel, sample: int) -> int:
        match sel:
            case Sel.N:
                return self.n.acc if self.n else 0
            case Sel.E:
                return self.e.acc if self.e else 0
            case Sel.S:
                return self.s.acc if self.s else 0
            case Sel.W:
                return self.w.acc if self.w else 0            
            case Sel.SAMPLE:
                return sample
            case Sel.CONST:
                return self.cfg.const
            case Sel.SELF:
                return self.reg
            case Sel.ZERO:
                return 0

    def compute(self, sample):
        a = self.read(self.cfg.sel_a, sample)
        b = self.read(self.cfg.sel_b, sample)
        c = self.read(self.cfg.sel_c, sample)
        self._next = self.execute(a, b, c)

    def commit(self):
        self.reg = self._next

# ALU PE
class AluPERef(PERef):

    def execute(self, a, b, c) -> int | None :
        match self.cfg.op:
            case Op.PASS:
                return a
            case Op.ADD:
                return a + b
            case Op.SUB:
                return a - b
            case Op.AND:
                return a & b
            case Op.OR:
                return a | b
            case Op.XOR:
                return a ^ b
            case Op.SRA:
                return a >> b
            case Op.MIN:
                return min(a, b)
            case Op.MAX:
                return max(a, b)
            case _:
                return None

# MAC PE
class MacPERef(PERef):

    def execute(self, a, b, c) -> int | None:
        match self.cfg.op:
            case Op.MUL:
                return a * b
            case Op.MULADD:
                return a * b + c
            case Op.MAC:
                return a * b + self.state.reg
            case _:
                return None

# PE Array Reference Model
class ArrayModelRef:
    cycle: int = 0; p: Params; cfg: PEConfig; state: PEState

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
        return {pe: s.acc for pe, s in self.state.items()}

    def run(self, samples: List[int]) -> List[ArrayType[int]]:
        return [self.step(s) for s in samples]
