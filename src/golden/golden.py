# golden reference model

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Dict, List, Tuple
import json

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


