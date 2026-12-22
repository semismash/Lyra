# Lyra reference model: the whole chip as seen from its pins.
#
#   1. arithmetic    saturation and shifts
#   2. PEs           one ALU or MAC processing element
#   3. array         the PE grid with its context slots and select registers   (rtl: cluster, ctx_mem)
#   4. pins          what the host drives and what it sees                      (rtl: top)
#   5. fill          serial loader and program memory                           (rtl: fill, mem)
#   6. control unit  fetch / decode / execute timing                            (rtl: cu)
#   7. chip          all of the above, one clock per tick                       (rtl: top, core)
#
# The array is cycle-exact by construction. The control unit is modelled by an event schedule: the cycle each
# instruction executes follows from the instruction lengths and waits, and its effect lands at the end of that cycle.
# The pin latencies (2-flop synchronisers, the fill write, the reset flop in front of the CU) are explicit state.
#
# Limit: `run` is assumed tied high. Pausing the chip with `run` low is not modelled.

from dataclasses import dataclass
from typing import Dict, Iterator, List, Tuple

from isa import (
    AluConfig, AluOp, ArrayLoc, ArrayType, End, Instruction, LdCtx, MacConfig, Out, Params, PEConfig, Reserved, Sel,
    Switch, Wait, MEM_DEPTH, as_slots, decode_one, load_bits, validate_slots,
# ---------------- [scaled] ----------------
    Cluster,
# ------------------------------------------
)


# ================================================================ 1. arithmetic (signed two's complement)
def sat(x: int, bits: int) -> int:
    """Clamp x to the signed range of `bits` bits."""
    lo, hi = -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return max(lo, min(hi, x))


def sra(x: int, n: int) -> int:
    """Arithmetic shift right. Python's >> on ints already floors, which is what the spec wants."""
    return x >> n


def narrow_out(v: int, p: Params) -> int:
    """The array edge: saturate the selected PE's data_w register to out_w bits (what uo_out shows, signed)."""
    return sat(v, p.out_w)


# ================================================================ 2. PEs
@dataclass
class PEState:
    acc: int = 0        # accumulator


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


class MacPERef(PERef):
    cfg: MacConfig

    def fetch(self, sample):
        a = sat(self.read(self.cfg.sel_a, sample), self.p.in_w)
        b = sat(self.read(self.cfg.sel_b, sample), self.p.in_w)
        c = self.read(self.cfg.sel_c, sample)          # C is a full data_w value
        return a, b, c

    def execute(self, a, b, c) -> int:                 # the only MAC operation
        return sra(a * b, self.cfg.shift) + c          # product is shifted BEFORE adding c


# ================================================================ 3. array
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
        if len(vector) != self.p.n_pe:
            raise ValueError(f"switch vector has {len(vector)} entries, the array has {self.p.n_pe} PEs")
        if any(not 0 <= s < self.p.n_slots for s in vector):
            raise ValueError(f"switch vector {vector} has a slot outside 0..{self.p.n_slots - 1}")
        for (r, c), pe in self.pe_array.items():
            pe.slot = vector[r * self.p.cols + c]

    def run(self, samples: List[int], switches: Dict[int, List[int]] | None = None) -> List[ArrayType[int]]:
        """switches maps a step index to a slot vector, applied BEFORE that step: `step` is the first step that runs
        on the new slots (key 0 = before the first step). Chip maps a SWITCH instruction to a step for you."""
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


# ================================================================ 4. pins
@dataclass
class Pins:
    """What the host drives in one clock cycle (uio_in[2:0] and ui_in)."""
    ui_in: int = 0      # sample, unsigned 0..255
    cfg_en: int = 0     # uio[0]
    cfg_in: int = 0     # uio[1]
    run: int = 1        # uio[2], tied high


@dataclass
class Outs:
    """What the host sees in one clock cycle."""
    uo_out: int         # result, unsigned 0..255
    done: int           # uio[3]
    flag: int           # uio[4]


def load_pins(image: bytes, ui_in: int = 0) -> List[Pins]:
    """The pin sequence that loads a program image: cfg_en high for 8 clocks per byte, MSB first."""
    return [Pins(ui_in=ui_in, cfg_en=1, cfg_in=b) for b in load_bits(image)]


def idle_pins(n: int, ui_in: int = 0) -> List[Pins]:
    return [Pins(ui_in=ui_in) for _ in range(n)]


class PinSync:
    """Two flops in series on each of run, cfg_en and cfg_in (rtl: top). A pin value reaches the core two clocks later."""
    def __init__(self):
        self.run = [0, 0]; self.cfg_en = [0, 0]; self.cfg_in = [0, 0]

    @property
    def out(self) -> Tuple[int, int, int]:
        return self.run[1], self.cfg_en[1], self.cfg_in[1]

    def clock(self, pins: Pins) -> None:
        self.run = [pins.run, self.run[0]]
        self.cfg_en = [pins.cfg_en, self.cfg_en[0]]
        self.cfg_in = [pins.cfg_in, self.cfg_in[0]]


# ================================================================ 5. fill (serial loader + program memory)
class Fill:
    """Shifts cfg_in into bytes while cfg_en is high and writes them to the program memory from address 0.
    A byte is written the cycle after its 8th bit. While cfg_en is low the counters clear, so every load starts at
    address 0 and a partial byte is dropped. The memory keeps its contents between loads."""
    def __init__(self, mem: bytearray):
        self.mem = mem
# ---------------- [scaled] ----------------
        self.depth = len(mem)                             # 2 ** MEM_AW
# ------------------------------------------
        self.cfg_buf = 0
        self.bit_ctr = 0
        self.mem_ptr = 0
        self.pend = False

    def busy(self, cfg_en: int) -> bool:
        return bool(cfg_en) or self.pend

    def edge(self, cfg_en: int, cfg_in: int) -> None:
        if self.pend:
            self.mem[self.mem_ptr] = self.cfg_buf          # fill_we: write the assembled byte
        last_bit = self.bit_ctr == 7
        pend_next = bool(cfg_en) and last_bit
        if cfg_en:
            if self.pend:
                self.mem_ptr = (self.mem_ptr + 1) % self.depth   # [scaled] was MEM_DEPTH
            self.bit_ctr = 0 if last_bit else self.bit_ctr + 1
            self.cfg_buf = (self.cfg_buf << 1 | cfg_in) & 0xFF
        else:
            self.bit_ctr = 0
            self.mem_ptr = 0
        self.pend = pend_next


# ================================================================ 6. control unit
RUN_SYNC_LAT = 2        # the run pin reaches the core two clocks after reset release at the earliest


class ControlUnit:
    """Executes the program in memory. Timing: the first instruction executes L0 + 1 cycles after the CU starts
    (L0 = its length), then each instruction executes L_k cycles after the previous one, plus the count of a wait
    that came right before it (a wait stops the fetch while it counts down). The effect of an instruction lands
    at the end of its execute cycle, so it is visible from the next cycle on."""
    def __init__(self, p: Params, grid_mac: List[bool]):
        self.p, self.grid_mac = p, grid_mac
        self.reset()

    def reset(self) -> None:
        """Held in reset (cu_rst_n low): clears done and flag and forgets the program position."""
        self.done = False
        self.flag = False
        self._events: Iterator[Tuple[int, Instruction]] | None = None
        self._next: Tuple[int, Instruction] | None = None

    def start(self, mem: bytes, t_start: int) -> None:
        """Out of reset at cycle t_start: fetch from address 0."""
        self.reset()
        self._events = self._walk(mem, t_start)
        self._next = next(self._events, None)

    def _walk(self, mem: bytes, t: int) -> Iterator[Tuple[int, Instruction]]:
        pc, prev_wait, first = 0, 0, True
# ---------------- [scaled] ----------------
        depth = self.p.mem_depth
        cluster: int | None = 0                                     # the CLUSTER register: reset to 0, None = a cluster that does not exist
# ------------------------------------------
        while True:
# ---------------- [scaled] ----------------
            at = lambda k, pc=pc: mem[(pc + k) % depth]              # the program counter wraps at the memory end
            inst, n = decode_one(at, self.p, self.grid_mac, cluster)
            if isinstance(inst, Cluster):
                cluster = inst.n if inst.n < self.p.n_cl else None
# ------------------------------------------
            t += n + prev_wait + (1 if first else 0)
            yield t, inst
            if isinstance(inst, (End, Reserved)):
                return
# ---------------- [scaled] ----------------
            prev_wait, first, pc = (inst.n if isinstance(inst, Wait) else 0), False, (pc + n) % depth
# ------------------------------------------

    def due(self, t: int) -> Instruction | None:
        """The instruction that executes in cycle t, if any."""
        if self._next is not None and self._next[0] == t:
            inst = self._next[1]
            self._next = next(self._events, None)
            return inst
        return None


# ================================================================ 7. chip
class Chip:
    """The whole chip, one clock per tick(). The cycle numbering: cycle 0 is the first clock after reset is released.
    tick(pins) returns what the host sees in that cycle, before the clock edge; the pins are driven in the same
    cycle and take effect at the edge."""
    def __init__(self, p: Params = Params(), grid_mac: List[bool] | None = None):
        self.p = p
        self.grid_mac = list(grid_mac) if grid_mac is not None else [True] * p.n_pe   # the RTL default is all MAC
        if len(self.grid_mac) != p.n_pe:
            raise ValueError(f"grid_mac needs {p.n_pe} entries")
        self.mem = bytearray(p.mem_depth)           # the program memory has no reset, it keeps its contents   [scaled] was MEM_DEPTH
        self.reset()

    def reset(self) -> None:
        """rst_n asserted and released: everything but the program memory goes to its reset value."""
        zero = {(i // self.p.cols, i % self.p.cols):
                [(MacConfig() if m else AluConfig()) for _ in range(self.p.n_slots)]    # all-zero config: outputs 0
                for i, m in enumerate(self.grid_mac)}
        self.array = ArrayModelRef(self.p)
        self.array.load_cfg(zero)
        self.sync = PinSync()
        self.fill = Fill(self.mem)
        self.cu = ControlUnit(self.p, self.grid_mac)
        self.cu_rst_n = False                       # a flop: ~fill_busy, one clock late
        self._cu_running = False
        self.out_sel = 0
        self.cycle = 0

    def _uo_out(self) -> int:
        if self.out_sel >= self.p.n_pe:
            return 0
        pe = self.array.pe_array[divmod(self.out_sel, self.p.cols)]
        return narrow_out(pe.state.acc, self.p) & ((1 << self.p.out_w) - 1)

    def tick(self, pins: Pins) -> Outs:
        if not pins.run:
            raise ValueError("run low is not modelled: tie run high")
        run_c, cfg_en_c, cfg_in_c = self.sync.out

        # the CU leaves reset when cu_rst_n goes high, and is cleared while it is low
        if not self.cu_rst_n:
            self.cu.reset()
            self._cu_running = False
        elif not self._cu_running:
            self.cu.start(bytes(self.mem), max(self.cycle, RUN_SYNC_LAT))
            self._cu_running = True

        outs = Outs(self._uo_out(), int(self.cu.done), int(self.cu.flag))

        # the clock edge: every register reads its inputs from before the edge
        if run_c:
            self.array.step(self.p_sample(pins.ui_in))
        inst = self.cu.due(self.cycle) if self._cu_running else None
        if inst is not None:
            self._execute(inst)
        busy = self.fill.busy(cfg_en_c)
        self.fill.edge(cfg_en_c, cfg_in_c)
        self.cu_rst_n = not busy
        self.sync.clock(pins)
        self.cycle += 1
        return outs

    def p_sample(self, ui_in: int) -> int:
        return ui_in - (1 << self.p.in_w) if ui_in >> (self.p.in_w - 1) & 1 else ui_in

    def _execute(self, inst: Instruction) -> None:
        match inst:
            case LdCtx(slot, pe, cfg):
                if pe < self.p.n_pe and slot < self.p.n_slots:
                    target = self.array.pe_array[divmod(pe, self.p.cols)]
                    if target.slot == slot:
                        self.cu.flag = True             # a write into the slot that is running
                    target.slots[slot] = cfg
            case Switch(vector):
                self.array.switch(vector if self.p.n_slots > 1 else [0] * self.p.n_pe)
            case Out(pe):
# ---------------- [scaled] ----------------
                if pe >= 0:                             # -1: the cluster does not exist, out does nothing
                    self.out_sel = pe
            case Cluster(n):
                if n >= self.p.n_cl:
                    self.cu.flag = True                 # a cluster that does not exist
# ------------------------------------------
            case End():
                self.cu.done = True
            case Reserved():
                self.cu.done = True
                self.cu.flag = True
            case Wait():
                pass

    def run(self, stimulus: List[Pins]) -> List[Outs]:
        return [self.tick(p) for p in stimulus]


# ================================================================ timing predictor
LOAD_TO_DONE = 7        # from the last cfg_en clock to the first clock done is high, plus the program's own cycles


def cycles_to_done(prog_cycles: int) -> int:
    """Clocks from the last cycle cfg_en is high to the first cycle done reads 1, for a program that costs prog_cycles."""
    return LOAD_TO_DONE + prog_cycles
