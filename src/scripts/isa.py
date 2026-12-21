# Lyra instruction set and configuration contract.
#
# Everything the chip's inputs can mean lives here: the parameter set, PE configs and their bit layout,
# and the program bytes. It mirrors rtl/lyra.sv. There is no state and no timing in this file;
# chip.py builds the behaviour on top of it.

from dataclasses import dataclass
from enum import Enum
from typing import Callable, Dict, List, Tuple

type ArrayLoc = Tuple[int, int]
type ArrayType[T] = Dict[ArrayLoc, T]


# ---------------------------------------------------------------- parameters
@dataclass(frozen=True)
class Params:
    rows: int = 2
    cols: int = 2
    in_w: int = 8
    data_w: int = 16
    shift_w: int = 3
    out_w: int = 8
    sample_edge_only: bool = False
    # context slots per PE (RTL N_SLOTS). Every PE has one select register, reset value 0.
    n_slots: int = 1

    def __post_init__(self):
        if self.n_slots < 1:
            raise ValueError(f"n_slots must be >= 1, got {self.n_slots}")

    @property
    def n_pe(self) -> int:
        return self.rows * self.cols


SEL_W = 3
ALU_OP_W = 3
MEM_W = 8                # program memory word (bits)
MEM_DEPTH = 256          # program memory bytes (RTL MEM_DEPTH, 8-bit address)


# ---------------------------------------------------------------- PE configs
class AluOp(Enum):
    ADD = 0; SUB = 1
    AND = 2; OR = 3; XOR = 4
    SRA = 5; MIN = 6; MAX = 7


class Sel(Enum):    # operand select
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


def bits_msb_first(value: int, width: int) -> List[int]:
    return [(value >> i) & 1 for i in range(width - 1, -1, -1)]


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


def decode_cfg(v: int, is_mac: bool, p: Params) -> PEConfig:
    """Inverse of encode_cfg. Bits above the config width are ignored (a record is right-aligned)."""
    def take(w: int) -> int:
        nonlocal v
        x, v = v & ((1 << w) - 1), v >> w
        return x

    def signed(x: int) -> int:
        return x - (1 << p.in_w) if x >> (p.in_w - 1) else x

    if is_mac:
        shift = take(p.shift_w)
        const = signed(take(p.in_w))
        sel_c = Sel(take(SEL_W)); sel_b = Sel(take(SEL_W)); sel_a = Sel(take(SEL_W))
        return MacConfig(sel_a, sel_b, sel_c, const, shift)
    const = signed(take(p.in_w))
    sel_b = Sel(take(SEL_W)); sel_a = Sel(take(SEL_W))
    return AluConfig(AluOp(take(ALU_OP_W)), sel_a, sel_b, const)


# ---------------------------------------------------------------- switch vector
def slot_w(p: Params) -> int:
    """Bits of one PE's select register (RTL SLOT_W = ceil(log2 N_SLOTS), min 1)."""
    return max(1, (p.n_slots - 1).bit_length())


def pe_idx_w(p: Params) -> int:
    """Bits of a PE index (RTL PE_IDX_W = ceil(log2 NUM_PES), min 1)."""
    return max(1, (p.n_pe - 1).bit_length())


def sw_vec_w(p: Params) -> int:
    return p.n_pe * slot_w(p)


def sw_bytes(p: Params) -> int:
    """A switch is 1 byte when the vector fits in the opcode byte's low 4 bits, else 2 (RTL SW_BYTES)."""
    return 1 if sw_vec_w(p) <= 4 else 2


def encode_switch_vector(vector: List[int], p: Params) -> int:
    """Pack a slot vector: PE0 (row 0, col 0) in the MSBs, PE index = r*cols + c.
    n_slots = 2 gives one bit per PE: [0, 1, 1, 0] -> 0b0110."""
    if len(vector) != p.n_pe or any(not 0 <= s < p.n_slots for s in vector):
        raise ValueError(f"switch vector {vector} must have {p.n_pe} entries in 0..{p.n_slots - 1}")
    v = 0
    for s in vector:
        v = (v << slot_w(p)) | s
    return v


def decode_switch_vector(v: int, p: Params) -> List[int]:
    w = slot_w(p)
    return [(v >> ((p.n_pe - 1 - i) * w)) & ((1 << w) - 1) for i in range(p.n_pe)]


# ---------------------------------------------------------------- instructions
OPC_END, OPC_WAIT, OPC_LDCTX, OPC_SWITCH, OPC_OUT = 0, 1, 2, 3, 4    # 5, 6, 7 are reserved
OPC_SHIFT = 5          # opcode in bits [7:5] of the first byte
WAIT_W = 13
WAIT_MAX = (1 << WAIT_W) - 1
REC_BYTES = 3          # one stored PE config record (24 bits, config right-aligned, first byte = MSB)


@dataclass
class End:
    pass


@dataclass
class Wait:
    n: int


@dataclass
class LdCtx:
    slot: int
    pe: int
    cfg: PEConfig


@dataclass
class Switch:
    vector: List[int]       # one slot number per PE, PE0 first


@dataclass
class Out:
    pe: int


@dataclass
class Reserved:
    opcode: int             # 5..7: behaves as END and raises the flag


type Instruction = End | Wait | LdCtx | Switch | Out | Reserved


def _check_fields(p: Params) -> None:
    # the instruction fields are fixed 2-bit slot and PE numbers
    if p.n_pe > 4 or p.n_slots > 4:
        raise ValueError("this ISA format carries 2-bit PE and slot fields: at most 4 PEs and 4 slots")


def encode(i: Instruction, p: Params) -> bytes:
    _check_fields(p)
    match i:
        case End():
            return bytes([OPC_END << OPC_SHIFT])
        case Wait(n):
            if not 0 <= n <= WAIT_MAX:
                raise ValueError(f"wait count {n} not in 0..{WAIT_MAX}")
            return bytes([OPC_WAIT << OPC_SHIFT | n >> 8, n & 0xFF])
        case LdCtx(slot, pe, cfg):
            if not 0 <= slot < p.n_slots or not 0 <= pe < p.n_pe:
                raise ValueError(f"ldctx slot {slot} / pe {pe} out of range")
            validate_cfg((pe // p.cols, pe % p.cols), cfg, p)
            return bytes([OPC_LDCTX << OPC_SHIFT | slot << 3 | pe << 1]) + encode_cfg(cfg, p).to_bytes(REC_BYTES, "big")
        case Switch(vector):
            d = encode_switch_vector(vector, p)
            if sw_bytes(p) == 1:
                return bytes([OPC_SWITCH << OPC_SHIFT | d])
            return bytes([OPC_SWITCH << OPC_SHIFT, d])
        case Out(pe):
            if not 0 <= pe < p.n_pe:
                raise ValueError(f"out pe {pe} out of range")
            return bytes([OPC_OUT << OPC_SHIFT | pe << 2])
        case Reserved(opcode):
            if not 5 <= opcode <= 7:
                raise ValueError(f"opcode {opcode} is not reserved")
            return bytes([opcode << OPC_SHIFT])
    raise TypeError(f"not an instruction: {i!r}")


def inst_length(first_byte: int, p: Params) -> int:
    """Bytes in the instruction that starts with this byte (what the CU decodes from byte 0)."""
    match first_byte >> OPC_SHIFT:
        case 1:
            return 2
        case 2:
            return 1 + REC_BYTES
        case 3:
            return sw_bytes(p)
        case _:
            return 1


def decode_one(byte_at: Callable[[int], int], p: Params, grid_mac: List[bool]) -> Tuple[Instruction, int]:
    """Decode the instruction whose bytes are byte_at(0), byte_at(1), ... Returns (instruction, length).
    grid_mac says which PEs are MACs, because a config record is 17 bits for an ALU and 20 for a MAC."""
    b0 = byte_at(0)
    op, n = b0 >> OPC_SHIFT, inst_length(b0, p)
    match op:
        case 0:
            return End(), n
        case 1:
            return Wait((b0 & 0x1F) << 8 | byte_at(1)), n
        case 2:
            # the slot and PE fields are 2 bits wide in the byte, the hardware uses only their low bits
            pe = (b0 >> 1 & 3) & ((1 << pe_idx_w(p)) - 1)
            slot = (b0 >> 3 & 3) & ((1 << slot_w(p)) - 1)
            rec = int.from_bytes(bytes(byte_at(k) for k in range(1, 1 + REC_BYTES)), "big")
            is_mac = grid_mac[pe] if pe < len(grid_mac) else True
            return LdCtx(slot, pe, decode_cfg(rec, is_mac, p)), n
        case 3:
            d = b0 & 0xF if n == 1 else byte_at(1)
            return Switch(decode_switch_vector(d, p)), n
        case 4:
            return Out((b0 >> 2 & 3) & ((1 << pe_idx_w(p)) - 1)), n
        case _:
            return Reserved(op), n


def decode(image: bytes, p: Params, grid_mac: List[bool]) -> List[Instruction]:
    """Instructions of a program image, up to and including the first END or reserved opcode."""
    out: List[Instruction] = []
    k = 0
    while k < len(image):
        need = inst_length(image[k], p)
        if k + need > len(image):
            break                                   # truncated instruction at the end of the image
        inst, n = decode_one(lambda j, k=k: image[k + j], p, grid_mac)
        out.append(inst)
        k += n
        if isinstance(inst, (End, Reserved)):
            break
    return out


def assemble(prog: List[Instruction], p: Params) -> bytes:
    image = b"".join(encode(i, p) for i in prog)
    if len(image) > MEM_DEPTH:
        raise ValueError(f"program is {len(image)} bytes, the memory holds {MEM_DEPTH}")
    return image


def load_bits(image: bytes) -> List[int]:
    """What goes on cfg_in while cfg_en is high: every byte MSB first, first byte first."""
    return [b for byte in image for b in bits_msb_first(byte, MEM_W)]


# ---------------------------------------------------------------- static cost
def cost(i: Instruction, p: Params) -> int:
    """Cycles this instruction occupies in the CU: one per byte fetched, and a wait adds its count."""
    n = len(encode(i, p))
    return n + i.n if isinstance(i, Wait) else n


def program_cycles(prog: List[Instruction], p: Params) -> int:
    return sum(cost(i, p) for i in prog)
