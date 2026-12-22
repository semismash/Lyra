"""cocotb 2.1 testbench for lyra_top.

Everything is checked cycle by cycle against scripts/chip.py (the reference model of the whole chip), and a few
tests also check results that do not depend on the model (hand-computed accumulator values, `flag`, the cycle `done`
rises), so the model and the RTL cannot be wrong in the same way unnoticed.

Pin conventions (same as the model): pins are driven on the falling clock edge, the outputs are read 1 ns later, before
the next rising edge. Cycle 0 is the first clock after reset is released.

Environment variables:
    LYRA_SEED   seed of the random tests (default: random, always printed)
    LYRA_N      random scenarios (default 200)
    LYRA_GRID_MAC  PE types of the DUT, one char per PE, PE 3 first: "1111" = all MAC, "0000" = all ALU, "0110" = PE1 and
                PE2 MAC. run_tests.py builds the DUT with the same layout (default "1111").
    LYRA_ROWS, LYRA_COLS, LYRA_NSLOTS, LYRA_DATAW, LYRA_EDGE, LYRA_MEMAW
                array shape, context slots, data width and edge-only sampling of the DUT build (defaults 2, 2, 2, 16, 0).
                They must match the RTL build; verify.py `variants` builds copies of the RTL to match.
    LYRA_RANDINIT  1 = the DUT was built with random initial register values (verify.py `randinit`): the first reset is
                followed by a 256-byte all-zero load, so the program memory is defined and matches the model.
"""
import os
import random
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from chip import Chip, Outs, Pins, cycles_to_done, load_pins        # noqa: E402
from isa import (AluConfig, AluOp, End, LdCtx, MacConfig, Out, Params, Reserved, Sel, Switch,   # noqa: E402
                 Wait, WAIT_MAX, assemble, load_bits, program_cycles)


def _env(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


P = Params(rows=_env("LYRA_ROWS", 2), cols=_env("LYRA_COLS", 2), n_slots=_env("LYRA_NSLOTS", 2),
           data_w=_env("LYRA_DATAW", 16), sample_edge_only=bool(_env("LYRA_EDGE", 0)), mem_aw=_env("LYRA_MEMAW", 8))
RANDINIT = _env("LYRA_RANDINIT", 0) == 1
GM = os.environ.get("LYRA_GRID_MAC", "1" * P.n_pe)
GRID_MAC = [c == "1" for c in GM[::-1]]      # GRID_MAC[i] is PE i (bit i of the RTL parameter)
assert len(GRID_MAC) == P.n_pe, f"LYRA_GRID_MAC needs {P.n_pe} characters"
CHIP = Chip(P, GRID_MAC)              # one model for the whole simulation: the program memory has no reset, in the RTL
                                      # and in the model, so it must carry over from one test to the next


# ---------------------------------------------------------------- helpers that keep the directed tests valid for any array
# size (they are the identity on the default 2x2 / N = 2 build)
def pe_n(k: int) -> int:
    """PE number k, folded into the array (PE 0..3 on the 2x2)."""
    return k % P.n_pe


def slot_n(k: int) -> int:
    """Slot number k, folded into the available slots."""
    return k % P.n_slots


# [scaled] opcode 5 is CLUSTER when the array has more than one cluster, so it is only reserved on a single-cluster build
RESERVED = (6, 7) if P.multi_cl else (5, 6, 7)


def vec(*slots: int) -> list[int]:
    """A switch vector for the whole array: PE i takes slots[i % len(slots)] (folded into the slots)."""
    return [slot_n(slots[i % len(slots)]) for i in range(P.n_pe)]


# ---------------------------------------------------------------- driver and monitor
def pin_word(q: Pins) -> int:
    return q.ui_in | q.cfg_en << 8 | q.cfg_in << 9 | q.run << 10


_CLOCK = None


async def reset(dut) -> None:
    """Start the clock (once per test), hold rst_n low for 3 clocks, and leave the DUT just before cycle 0 (rst_n goes
    high with the first pins)."""
    global _CLOCK
    dut.rst_n.value = 0
    dut.ena.value = 1
    dut.ui_in.value = 0
    dut.uio_in.value = 0b100                          # run high, no load
    if _CLOCK is None or _CLOCK.done():               # a test's tasks are cancelled when it ends
        _CLOCK = cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    for _ in range(3):
        await FallingEdge(dut.clk)
    CHIP.reset()
    global _FILLED
    if RANDINIT and not _FILLED:
        # random power-up state: the program memory is undefined until it has been written. Fill all of it with zeros (the
        # state the model starts in) and then reset again, so everything else is checked from a defined memory.
        _FILLED = True
        stim = idle(2) + load_pins(bytes(P.mem_depth)) + idle(30)
        CHIP.run(stim)
        await drive(dut, stim)
        dut.rst_n.value = 0
        for _ in range(3):
            await FallingEdge(dut.clk)
        CHIP.reset()


_FILLED = False


async def drive(dut, stim: list[Pins], first: bool = True) -> list[Outs]:
    """Apply one Pins per cycle and return what the host saw each cycle. The caller must be at a falling edge."""
    seen = []
    for t, q in enumerate(stim):
        if first and t == 0:
            dut.rst_n.value = 1
        dut.ui_in.value = q.ui_in
        dut.uio_in.value = q.cfg_en | q.cfg_in << 1 | q.run << 2
        await Timer(1, "ns")
        uio = int(dut.uio_out.value)
        seen.append(Outs(int(dut.uo_out.value), uio >> 3 & 1, uio >> 4 & 1))
        await FallingEdge(dut.clk)
    return seen


def explain(stim, exp, got, t, tag) -> str:
    lo = max(0, t - 6)
    rows = [f"  cycle {k:5d}  pins ui={stim[k].ui_in:3d} cfg_en={stim[k].cfg_en} cfg_in={stim[k].cfg_in}  "
            f"expected {exp[k]}  rtl {got[k]}" + ("   <-- first mismatch" if k == t else "")
            for k in range(lo, min(len(stim), t + 3))]
    return f"{tag}: RTL differs from the model at cycle {t} of {len(stim)}\n" + "\n".join(rows)


async def check(dut, stim: list[Pins], tag: str = "") -> list[Outs]:
    """Run the model over `stim`, then the DUT, and compare every cycle. Returns what the model predicted."""
    exp = CHIP.run(stim)
    got = await drive(dut, stim)
    for t, (e, g) in enumerate(zip(exp, got)):
        assert (e.uo_out, e.done, e.flag) == (g.uo_out, g.done, g.flag), explain(stim, exp, got, t, tag)
    return exp


def count_cfg(pe: int):
    """acc += sample, for either PE type."""
    if GRID_MAC[pe]:
        return MacConfig(Sel.SAMPLE, Sel.CONST, Sel.SELF, 1, 0)
    return AluConfig(AluOp.ADD, Sel.SELF, Sel.SAMPLE, 0)


def hold_cfg(pe: int):
    """acc holds its value, for either PE type."""
    if GRID_MAC[pe]:
        return MacConfig(Sel.ZERO, Sel.ZERO, Sel.SELF, 0, 0)
    return AluConfig(AluOp.ADD, Sel.SELF, Sel.ZERO, 0)


def idle(n: int, ui_in: int = 0) -> list[Pins]:
    return [Pins(ui_in) for _ in range(n)]


def load(prog) -> tuple[list[Pins], int]:
    """Pins that load `prog`, and the index of the last cycle cfg_en is high."""
    pins = load_pins(assemble(prog, P))
    return pins, len(pins) - 1


def first_high(seq: list[int]) -> int | None:
    return next((i for i, v in enumerate(seq) if v), None)


# ---------------------------------------------------------------- random scenarios (port of the Verilator harness)
def rand_cfg(rng: random.Random, is_mac: bool):
    sel = lambda: rng.choice(list(Sel))
    if is_mac:
        return MacConfig(sel(), sel(), sel(), rng.randint(-128, 127), rng.randint(0, 7))
    return AluConfig(rng.choice(list(AluOp)), sel(), sel(), rng.randint(-128, 127))


def rand_program(rng: random.Random, with_end: bool = True):
    prog = []
    for _ in range(rng.randint(1, 12)):
        k = rng.random()
        if k < 0.40:
            pe = rng.randrange(P.n_pe)
            prog.append(LdCtx(rng.randrange(P.n_slots), pe, rand_cfg(rng, GRID_MAC[pe])))
        elif k < 0.60:
            prog.append(Switch([rng.randrange(P.n_slots) for _ in range(P.n_pe)]))
        elif k < 0.80:
            prog.append(Wait(rng.choice([0, 1, 2, 3, 5, 9, 20, 40])))
        elif k < 0.97:
            prog.append(Out(rng.randrange(P.n_pe)))
        else:
            prog.append(Reserved(rng.choice(RESERVED)))
    return prog + ([End()] if with_end else [])


def scenario(rng: random.Random) -> list[Pins]:
    """A few loads (some cut short, some reloaded mid-run) separated by random idle time, random samples throughout."""
    stim: list[Pins] = []
    for _ in range(rng.randint(1, 3)):
        stim += [Pins(rng.randrange(256)) for _ in range(rng.choice([0, 1, 3, 10, 40]))]
        pins, _ = load(rand_program(rng, with_end=rng.random() < 0.9))
        r = rng.random()
        if r < 0.15:
            pins = pins[:rng.randrange(1, len(pins) + 1)]                       # cut mid-byte: the partial byte is dropped
        elif r < 0.25:
            pins = pins + [Pins(0, 0, 0)] * rng.randrange(1, 4) + load(rand_program(rng))[0]   # gap, then reload
        for q in pins:
            q.ui_in = rng.randrange(256)
        stim += pins
        stim += [Pins(rng.randrange(256)) for _ in range(rng.choice([5, 30, 120, 300]))]
    return stim


# ---------------------------------------------------------------- tests
@cocotb.test()
async def test_reset_idle(dut):
    """After reset, with nothing loaded, the DUT behaves as the model for a while (power-up `done`, outputs idle).
    Also checks the pin directions (uio_oe)."""
    await reset(dut)
    await check(dut, idle(30), "idle after reset")
    assert int(dut.uio_oe.value) == 0b0001_1000, f"uio_oe = {int(dut.uio_oe.value):#010b}, expected only done/flag as outputs"


@cocotb.test()
async def test_accumulates(dut):
    """Every PE in turn counts up by the sample (acc += 1 per clock for a sample of 1). The output must climb by exactly 1
    per clock once the program has run, whatever the PE type. This part is checked without the model."""
    for pe in range(P.n_pe):
        await reset(dut)
        prog = [LdCtx(0, pe, count_cfg(pe)), Out(pe), End()]
        pins, last = load(prog)
        for q in pins:
            q.ui_in = 1
        stim = idle(2, 1) + pins + idle(30, 1)
        exp = await check(dut, stim, f"accumulate PE{pe}")
        done = 2 + last + cycles_to_done(program_cycles(prog, P))
        assert exp[done].done == 1 and exp[done - 1].done == 0, f"PE{pe}: done must rise at cycle {done}"
        win = [o.uo_out for o in exp[done + 2: done + 14]]
        assert all(b - a == 1 for a, b in zip(win, win[1:])) and win[-1] < 100, f"PE{pe}: uo_out should climb by 1 per clock: {win}"


@cocotb.test()
async def test_done_timing(dut):
    """`done` rises exactly cycles_to_done(cost) clocks after the last cfg_en clock, for programs of different cost."""
    await reset(dut)
    progs = [[End()],
             [Out(pe_n(1)), End()],
             [LdCtx(slot_n(1), 0, hold_cfg(0)), Wait(7), End()],
             [LdCtx(0, pe_n(1), count_cfg(pe_n(1))), Switch(vec(0, 1, 0, 1)), Wait(300), Out(pe_n(2)), End()],
             [Wait(WAIT_MAX), End()]]
    for prog in progs:
        pins, last = load(prog)
        stim = idle(3) + pins + idle(cycles_to_done(program_cycles(prog, P)) + 6)
        base = 3 + last
        exp = await check(dut, stim, f"done timing {prog}")
        d = first_high([o.done for o in exp][base + 1:])      # `done` is cleared by the load, so look after it
        assert d is not None and d + 1 == cycles_to_done(program_cycles(prog, P)), \
            f"{prog}: done rose {d} clocks after the load, model predicts {cycles_to_done(program_cycles(prog, P)) - 1}"
        await reset(dut)


@cocotb.test()
async def test_active_slot_write_sets_flag(dut):
    """An LDCTX into the slot a PE is running sets the sticky flag; into the idle slot it does not."""
    if P.n_slots < 2:
        dut._log.info("one context slot: there is no idle slot, skipped")
        return
    await reset(dut)
    quiet, last = load([LdCtx(1, 0, hold_cfg(0)), End()])            # slot 1 is not selected after reset
    exp = await check(dut, idle(2) + quiet + idle(20), "write to idle slot")
    assert not any(o.flag for o in exp[2 + last:]), "write to the idle slot raised flag"
    await reset(dut)
    noisy, last = load([LdCtx(0, 0, hold_cfg(0)), End()])            # slot 0 is selected: running slot
    exp = await check(dut, idle(2) + noisy + idle(20), "write to active slot")
    assert exp[-1].flag == 1, "write to the active slot did not raise flag"


@cocotb.test()
async def test_reserved_opcode(dut):
    """Opcodes 5..7 stop the CU like END and also raise flag."""
    for opc in RESERVED:
        await reset(dut)
        pins, last = load([Out(pe_n(1)), Reserved(opc)])
        exp = await check(dut, idle(2) + pins + idle(20), f"reserved opcode {opc}")
        assert exp[-1].done == 1 and exp[-1].flag == 1, f"opcode {opc}: done/flag = {exp[-1].done}/{exp[-1].flag}"


@cocotb.test()
async def test_partial_byte_dropped(dut):
    """A load cut in the middle of a byte drops that byte; the memory keeps what it had before."""
    await reset(dut)
    full, last = load([LdCtx(0, 0, count_cfg(0)), LdCtx(0, pe_n(1), count_cfg(pe_n(1))), Out(0), End()])
    for cut in (len(full) - 1, len(full) - 3, len(full) - 7, 5, 1):
        await reset(dut)
        stim = idle(2) + full[:cut] + idle(40, 17)
        await check(dut, stim, f"load cut after {cut} bits")


@cocotb.test()
async def test_reload_mid_run(dut):
    """Reload a program while the array is running samples: accumulators and selects survive, the CU restarts."""
    await reset(dut)
    a, _ = load([LdCtx(0, 0, count_cfg(0)), Out(0), End()])
    b, _ = load([Switch(vec(1, 0, 0, 0)), LdCtx(slot_n(1), 0, hold_cfg(0)), Out(0), End()])
    rng = random.Random(5)
    stim = idle(2) + a + [Pins(rng.randrange(256)) for _ in range(60)] + b + [Pins(rng.randrange(256)) for _ in range(60)]
    await check(dut, stim, "reload mid run")


@cocotb.test()
async def test_wait_extremes(dut):
    """WAIT 0 is a no-op, WAIT_MAX is the longest delay; both must match the model."""
    for n in (0, 1, WAIT_MAX):
        await reset(dut)
        prog = [Wait(n), Out(pe_n(3)), Wait(n), End()]
        pins, last = load(prog)
        stim = idle(2) + pins + idle(program_cycles(prog, P) + 20)
        await check(dut, stim, f"wait {n}")


@cocotb.test()
async def test_acc_survives_switch(dut):
    """Switching slots changes the config, not the accumulator. PE0 slot 0 counts up by 1 per clock (either PE type), slot 1 holds; after
    switching to slot 1 the output must stay constant, and after switching back it resumes from the held value."""
    if P.n_slots < 2:
        dut._log.info("one context slot: nothing to switch to, skipped")
        return
    await reset(dut)
    s0, s1 = count_cfg(0), hold_cfg(0)
    pins, _ = load([LdCtx(0, 0, s0), LdCtx(1, 0, s1), Out(0), End()])
    sw_prog, sw_last = load([Switch(vec(1, 0, 0, 0)), End()])
    back, _ = load([Switch(vec(0)), End()])
    one = lambda n: [Pins(1) for _ in range(n)]
    stim = idle(2, 1) + pins + one(30) + sw_prog + one(30) + back + one(30)
    exp = await check(dut, stim, "acc survives switch")
    sw_done = 2 + len(pins) + 30 + sw_last + cycles_to_done(program_cycles([Switch(vec(1, 0, 0, 0)), End()], P))
    hold = [o.uo_out for o in exp[sw_done + 2: sw_done + 17]]
    assert len(set(hold)) == 1 and hold[0] > 0, f"slot 1 should hold the accumulator: {hold}"
    assert exp[-1].uo_out > hold[0], "accumulation should resume from the held value after switching back"


@cocotb.test()
async def test_accumulator_rails(dut):
    """Every PE's accumulator is driven into both 16-bit rails and back out, one PE at a time. The random tests never get
    near +-32767, so this is the only test of the saturation direction. uo_out narrows the accumulator to 8 bits (so the
    rails read 127 and 128 = -128), and the windows below are chosen so that a wrap-around or a swapped clamp cannot hide:
      +127 per clock: rail reached after ~260 clocks            -> 127 held
      then -128 per clock for 100 clocks: acc stays >= 19967     -> still 127 (a wrapped acc would read negative)
      then -128 per clock until the negative rail (~410 more)    -> 128 held
      then +127 per clock for 100 clocks: acc stays <= -20068    -> still 128
    The expected values come from this arithmetic, not from the model. (16-bit data only: the rails move with the width.)"""
    if P.data_w != 16:
        dut._log.info(f"data width {P.data_w}: the rail windows are for 16 bits, skipped")
        return
    for pe in range(P.n_pe):
        await reset(dut)
        pins, _ = load([LdCtx(0, pe, count_cfg(pe)), Out(pe), End()])
        base = 2 + len(pins)
        stim = idle(2) + pins + [Pins(127)] * 400 + [Pins(0x80)] * 800 + [Pins(127)] * 100
        exp = await check(dut, stim, f"rails PE{pe}")
        out = [o.uo_out for o in exp]
        for lo, hi, want, what in ((330, 400, 127, "positive rail"), (400, 500, 127, "coming down from the positive rail"),
                                   (1160, 1200, 128, "negative rail"), (1200, 1300, 128, "coming up from the negative rail")):
            bad = [(base + t, out[base + t]) for t in range(lo, hi) if out[base + t] != want]
            assert not bad, f"PE{pe} {what}: uo_out should be {want} for cycles {base + lo}..{base + hi - 1}, got {bad[:4]}"


@cocotb.test()
async def test_mac_operand_clamp(dut):
    """A MAC clamps each operand to int8 before multiplying. PE1 (a MAC) reads PE0's accumulator through W, times 1, so its
    accumulator is clamp8(PE0.acc). PE0 counts by +-127 per clock, so it passes through every 16-bit value on its way to the
    rail, including the ones next to the clamp thresholds (e.g. 16384..16511, -16512..-16385). Once PE0 is beyond int8, PE1 must
    sit on 127 (uo_out 127) or -128 (uo_out 128) for the whole run, with no glitch on the way. Needs PE1 to be a MAC."""
    if P.n_pe < 2 or P.cols < 2 or P.data_w != 16 or not GRID_MAC[1]:
        dut._log.info("needs 16-bit data and PE1 as a MAC to the east of PE0: skipped")
        return
    pe1 = MacConfig(Sel.W, Sel.CONST, Sel.ZERO, 1, 0)
    for sample, want in ((0x81, 128), (127, 127)):        # -127 and +127 per clock
        await reset(dut)
        pins, _ = load([LdCtx(0, 0, count_cfg(0)), LdCtx(0, 1, pe1), Out(1), End()])
        base = 2 + len(pins)
        stim = idle(2) + pins + [Pins(sample)] * 700
        exp = await check(dut, stim, f"mac operand clamp, sample {sample}")
        bad = [(t, exp[t].uo_out) for t in range(base + 60, len(stim)) if exp[t].uo_out != want]
        assert not bad, f"PE1 should hold {want} once PE0 is beyond int8; first deviations (cycle, uo_out): {bad[:4]}"


@cocotb.test()
async def test_random(dut):
    """Constrained-random scenarios, same generator as the Verilator comparison. Prints the seed."""
    seed = int(os.environ.get("LYRA_SEED", random.SystemRandom().randrange(1 << 30)))
    n = int(os.environ.get("LYRA_N", "200"))
    dut._log.info(f"random test: seed {seed}, {n} scenarios  (rerun with LYRA_SEED={seed})")
    rng = random.Random(seed)
    for i in range(n):
        await reset(dut)
        stim = scenario(rng)
        await check(dut, stim, f"random scenario {i} (seed {seed})")
