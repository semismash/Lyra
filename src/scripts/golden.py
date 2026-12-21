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
    out_w: int = 8
    sample_edge_only: bool = False
    # context slots per PE (RTL N_SLOTS). 1 = the old single-config chip.
    # Every PE has one select register of ceil(log2(n_slots)) bits, reset value 0.
    n_slots: int = 1

    def __post_init__(self):
        if self.n_slots < 1:
            raise ValueError(f"n_slots must be >= 1, got {self.n_slots}")

SEL_W = 3
ALU_OP_W = 3

# Config
class AluOp(Enum):
    ADD = 0; SUB = 1
    AND = 2; OR = 3; XOR = 4
    SRA = 5; MIN = 6; MAX = 7

class Sel(Enum):    # Select Input
    N = 1; E = 2; S = 3; W = 4
    SAMPLE = 5
    CONST = 6
    SELF = 7
    ZERO = 0

@dataclass
class AluConfig:
    op: AluOp = AluOp.ADD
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

    def __init__(self, cfgs: PEConfig | List[PEConfig], p: Params, has_sample: bool = True):
        # a PE holds n_slots configs and a select register `slot` (reset value 0).
        # Accumulators are NOT touched by a switch: only the active config changes.
        self.slots: List[PEConfig] = list(cfgs) if isinstance(cfgs, (list, tuple)) else [cfgs]
        self.slot = 0
        self.p = p; self.state = PEState()
        self.has_sample = has_sample
        self.n = self.e = self.s = self.w = None      # wired later by ArrayModelRef.load_cfg
        self._next = 0

    @property
    def cfg(self) -> PEConfig:
        return self.slots[self.slot]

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
                return sample if self.has_sample else 0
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
                return sra(a, b & (self.p.data_w - 1))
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

def narrow_out(v: int, p: Params) -> int:
    """The array edge: saturate the selected PE's data_w register to out_w bits (what uo_out shows, signed)."""
    return sat(v, p.out_w)

def _fits(v: int, bits: int) -> bool:
    return -(1 << (bits - 1)) <= v < (1 << (bits - 1))

def validate_cfg(loc: ArrayLoc, cfg: PEConfig, p: Params, in_array=lambda loc: True) -> None:
    """Reject configs the hardware cannot represent, instead of silently wrapping them."""
    if not in_array(loc):
        raise ValueError(f"PE{loc} is outside the {p.rows}x{p.cols} array")
    sels = (cfg.sel_a, cfg.sel_b) + ((cfg.sel_c,) if isinstance(cfg, MacConfig) else ())
    if not all(isinstance(s, Sel) for s in sels):
        raise ValueError(f"PE{loc}: operand select is not a Sel")
    if isinstance(cfg, AluConfig) and not isinstance(cfg.op, AluOp):
        raise ValueError(f"PE{loc}: op {cfg.op} is not an AluOp")
    if not _fits(cfg.const, p.in_w):
        raise ValueError(f"const {cfg.const} at PE{loc} does not fit in {p.in_w} signed bits")
    if isinstance(cfg, MacConfig) and not 0 <= cfg.shift < (1 << p.shift_w):
        raise ValueError(f"shift {cfg.shift} at PE{loc} does not fit in {p.shift_w} bits")

def cfg_width(is_mac: bool, p: Params) -> int:
    """Bits in one PE's config register (RTL: ALU_CFG_W = 17, MAC_CFG_W = 20 for in_w = 8)."""
    return 3 * SEL_W + p.in_w + p.shift_w if is_mac else ALU_OP_W + 2 * SEL_W + p.in_w

def encode_cfg(cfg: PEConfig, p: Params) -> int:
    """Pack a config the way the RTL's packed structs do (first field = MSB)."""
    cm = (1 << p.in_w) - 1
    if isinstance(cfg, MacConfig):    # sel_a, sel_b, sel_c, const_v, shift_v
        v = cfg.sel_a.value
        for field, w in ((cfg.sel_b.value, SEL_W), (cfg.sel_c.value, SEL_W),
                         (cfg.const & cm, p.in_w), (cfg.shift, p.shift_w)):
            v = (v << w) | field
        return v
    v = cfg.op.value                  # op, sel_a, sel_b, const_v
    for field, w in ((cfg.sel_a.value, SEL_W), (cfg.sel_b.value, SEL_W), (cfg.const & cm, p.in_w)):
        v = (v << w) | field
    return v

def as_slots(v) -> List[PEConfig]:
    """A PE's configs as a list: a bare config means one slot."""
    return list(v) if isinstance(v, (list, tuple)) else [v]

def validate_slots(loc: ArrayLoc, cfgs: List[PEConfig], p: Params, in_array=lambda loc: True) -> None:
    """Every slot of a PE must be valid, and all slots must be the same PE kind (ALU or MAC is fixed per position)."""
    if len(cfgs) != p.n_slots:
        raise ValueError(f"PE{loc}: {len(cfgs)} configs given but n_slots = {p.n_slots}")
    if len({isinstance(c, MacConfig) for c in cfgs}) != 1:
        raise ValueError(f"PE{loc}: all slots of a PE must be the same kind (ALU or MAC is fixed per position)")
    for c in cfgs:
        validate_cfg(loc, c, p, in_array)

def slot_w(p: Params) -> int:
    """Bits of one PE's select register (RTL SLOT_W): 0 for 1 slot, 1 for 2, 2 for 3 or 4."""
    return (p.n_slots - 1).bit_length()

def encode_switch_vector(vector: List[int], p: Params) -> int:
    """Pack a slot vector as the SWITCH data field: PE0 (row 0, col 0) in the MSBs, PE index = r*cols + c.
    n_slots = 2 gives one bit per PE: [0, 1, 1, 0] -> 0b0110."""
    if len(vector) != p.rows * p.cols or any(not 0 <= s < p.n_slots for s in vector):
        raise ValueError(f"switch vector {vector} must have {p.rows * p.cols} entries in 0..{p.n_slots - 1}")
    v = 0
    for s in vector:
        v = (v << slot_w(p)) | s
    return v

def bits_msb_first(value: int, width: int) -> List[int]:
    return [(value >> i) & 1 for i in range(width - 1, -1, -1)]

def out_sel_width(p: Params) -> int:
    return max(1, (p.rows * p.cols - 1).bit_length())      # = $clog2(R*C), min 1

def config_stream(cfgs: ArrayType[PEConfig], out_loc: ArrayLoc, run_len: int, p: Params,
                  run_w: int = 8) -> Tuple[List[int], List[int]]:
    """Bits to drive on cfg_in, one per clock while cfg_en is high, plus the grid_mac mask the RTL must be built with.
    Order: last PE first ... PE0, out_sel, run_len last; each field MSB-first.
    A PE with no config is an all-zero MAC (outputs 0, same as an absent PE). Returns (bits, grid_mac as [R*C] 0/1)."""
    if not 1 <= run_len <= (1 << run_w):
        raise ValueError(f"run_len {run_len} not in 1..{1 << run_w}")
    n = p.rows * p.cols
    grid_mac = [0 if isinstance(cfgs.get((i // p.cols, i % p.cols)), AluConfig) else 1 for i in range(n)]
    bits: List[int] = []
    for i in reversed(range(n)):
        cfg = cfgs.get((i // p.cols, i % p.cols))
        w = cfg_width(bool(grid_mac[i]), p)
        bits += bits_msb_first(encode_cfg(cfg, p) if cfg else 0, w)
    bits += bits_msb_first(out_loc[0] * p.cols + out_loc[1], out_sel_width(p))
    bits += bits_msb_first(run_len & ((1 << run_w) - 1), run_w)       # 256 -> 0 means 2**run_w
    return bits, grid_mac

# PE Array Reference Model
class ArrayModelRef:
    def __init__(self, p: Params):
        self.p = p
        self.pe_array: ArrayType[PERef] = {}
        self.cycle = 0

    def shape_ok(self, loc: ArrayLoc) -> bool:
        return 0 <= loc[0] < self.p.rows and 0 <= loc[1] < self.p.cols

    def load_cfg(self, cfgs: ArrayType[PEConfig | List[PEConfig]]) -> None:   # a PE may give a list of slots
        self.pe_array = {}  # clear array upon loading a new configuration
        for loc, cfg in cfgs.items():
            slots = as_slots(cfg)                      # a bare config is a one-slot list
            cls = MacPERef if isinstance(slots[0], MacConfig) else AluPERef
            validate_slots(loc, slots, self.p, self.shape_ok)
            r, c = loc
            edge = r in (0, self.p.rows - 1) or c in (0, self.p.cols - 1)
            self.pe_array[loc] = cls(slots, self.p, has_sample=edge or not self.p.sample_edge_only)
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
            pe.slot = 0                                # the select registers reset to slot 0 too
        self.cycle = 0

    def step(self, sample: int) -> ArrayType[int]:
        for pe in self.pe_array.values(): pe.compute(sample)   # all read the CURRENT accs
        for pe in self.pe_array.values(): pe.commit()          # then all update together
        self.cycle += 1
        return {loc: pe.state.acc for loc, pe in self.pe_array.items()}

    # vector[i] is the slot for PE i (row-major, i = r*cols + c). PEs with no config ignore their entry.
    # Accumulators are kept. A switch is all-or-nothing: a bad vector changes nothing.
    def switch(self, vector: List[int]) -> None:
        if len(vector) != self.p.rows * self.p.cols:
            raise ValueError(f"switch vector has {len(vector)} entries, the array has {self.p.rows * self.p.cols} PEs")
        if any(not 0 <= s < self.p.n_slots for s in vector):
            raise ValueError(f"switch vector {vector} has a slot outside 0..{self.p.n_slots - 1}")
        for (r, c), pe in self.pe_array.items():
            pe.slot = vector[r * self.p.cols + c]

    def run(self, samples: List[int], switches: Dict[int, List[int]] | None = None) -> List[ArrayType[int]]:
        """switches maps a step index to a slot vector, applied BEFORE that step: `step` is the first step that runs
        on the new slots (key 0 = before the first step). How a SWITCH instruction's cycle maps to a step key is
        the chip model's job (chip.py), not this layer's."""
        switches = switches or {}
        bad = [t for t in switches if not 0 <= t < len(samples)]
        if bad:
            raise ValueError(f"switch steps {bad} are outside the run (0..{len(samples) - 1})")
        out = []
        for t, s in enumerate(samples):
            if t in switches:
                self.switch(switches[t])
            out.append(self.step(s))
        return out
    