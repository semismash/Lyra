# golden reference model

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Tuple, TypeAlias
import json

type ArrayLoc = Tuple[int, int]
type ArrayType[T] = Dict[ArrayLoc, T]


# --- arithmetic primitives (spec: signed two's complement, read as Q1.7) ---
def sat(x: int, bits: int) -> int:
    """Clamp x to the signed range of `bits` bits."""
    lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return max(lo, min(hi, x))

def sra(x: int, n: int) -> int:
    """Arithmetic shift right. Python's >> on ints already floors, which is what the spec wants."""
    return x >> n


# Parameter class
@dataclass(frozen=True)
class Params:
    rows: int = 2
    cols: int = 2
    in_w: int = 8
    data_w: int = 16
    shift_w: int = 3

# Config
class AluOp(Enum):
    PASS = auto(); ADD = auto(); SUB = auto()
    AND = auto(); OR = auto(); XOR = auto()
    SRA = auto(); MIN = auto(); MAX = auto()

class Sel(Enum):    # Select Input
    N = auto(); E = auto(); S = auto(); W = auto()
    SAMPLE = auto()
    CONST = auto()
    SELF = auto()
    ZERO = auto()

@dataclass
class AluConfig:
    op: AluOp = AluOp.PASS
    sel_a: Sel = Sel.ZERO
    sel_b: Sel = Sel.ZERO
    const: int = 0

@dataclass
class MacConfig:
    sel_a: Sel = Sel.ZERO
    sel_b: Sel = Sel.ZERO
    sel_c: Sel = Sel.ZERO
    const: int = 0
    shift: int = 0

type PEConfig = AluConfig | MacConfig

@dataclass
class PEState:
    acc: int = 0        # accumulator

# Reference Model for PE
class PERef:
    state: PEState
    n: PEState | None; e: PEState | None; s: PEState | None; w: PEState | None

    def __init__(self, cfg: PEConfig, p: Params):
        self.cfg = cfg; self.p = p; self.state = PEState()
        self.n = self.e = self.s = self.w = None      # wired later by ArrayModelRef.load_cfg
        self._next = 0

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
                return self.state.acc
            case Sel.ZERO:
                return 0

    def fetch(self, sample: int) -> tuple:
        raise NotImplementedError

    def execute(self, *ops: int) -> int:
        raise NotImplementedError

    def compute(self, sample):
        self._next = sat(self.execute(*self.fetch(sample)), self.p.data_w)   # every result saturates to data_w

    def commit(self):
        self.state.acc = self._next                    # update in place so neighbour references stay valid

# ALU PE
class AluPERef(PERef):
    cfg: AluConfig

    def fetch(self, sample):
        return self.read(self.cfg.sel_a, sample), self.read(self.cfg.sel_b, sample)

    def execute(self, a, b) -> int:
        match self.cfg.op:
            case AluOp.PASS:
                return a
            case AluOp.ADD:
                return a + b
            case AluOp.SUB:
                return a - b
            case AluOp.AND:
                return a & b
            case AluOp.OR:
                return a | b
            case AluOp.XOR:
                return a ^ b
            case AluOp.SRA:
                return a >> b
            case AluOp.MIN:
                return min(a, b)
            case AluOp.MAX:
                return max(a, b)
            case _:
                raise ValueError(f"unknown ALU op {self.cfg.op}")

# MAC PE
class MacPERef(PERef):
    cfg: MacConfig

    def fetch(self, sample): 
        a = sat(self.read(self.cfg.sel_a, sample), self.p.in_w)
        b = sat(self.read(self.cfg.sel_b, sample), self.p.in_w)
        c = self.read(self.cfg.sel_c, sample)          # C is a full data_w value
        return a, b, c

    def execute(self, a, b, c) -> int:                 # the only MAC operation
        return sra(a * b, self.cfg.shift) + c          # product is shifted BEFORE adding c

# PE Array Reference Model
class ArrayModelRef:
    def __init__(self, p: Params):
        self.p = p
        self.pe_array: ArrayType[PERef] = {}
        self.cycle = 0

    def load_cfg(self, cfgs: ArrayType[PEConfig]) -> None:
        self.pe_array = {}  # clear array upon loading a new configuration
        for loc, cfg in cfgs.items():
            cls = MacPERef if isinstance(cfg, MacConfig) else AluPERef
            self.pe_array[loc] = cls(cfg, self.p)
        for (r, c), pe in self.pe_array.items():      # wire neighbours; None at an edge reads as 0
            pe.n = self._state_at(r - 1, c)
            pe.s = self._state_at(r + 1, c)
            pe.w = self._state_at(r, c - 1)
            pe.e = self._state_at(r, c + 1)
        self.cycle = 0

    def _state_at(self, r: int, c: int) -> PEState | None:
        pe = self.pe_array.get((r, c))
        return pe.state if pe else None

    def reset(self) -> None:
        for pe in self.pe_array.values():
            pe.state.acc = 0
        self.cycle = 0

    def step(self, sample: int) -> ArrayType[int]:
        for pe in self.pe_array.values(): pe.compute(sample)   # all read the CURRENT accs
        for pe in self.pe_array.values(): pe.commit()          # then all update together
        self.cycle += 1
        return {loc: pe.state.acc for loc, pe in self.pe_array.items()}

    def run(self, samples: List[int]) -> List[ArrayType[int]]:
        return [self.step(s) for s in samples]
    