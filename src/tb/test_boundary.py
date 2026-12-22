"""Boundary programs and the run pin (cocotb 2.1).

Two kinds of test:

  model-checked (RTL vs chip.py every cycle, like test_lyra.py): corner cases the random generator rarely or never builds
    test_full_memory           a program that fills all 256 bytes of program memory, END in the last byte
    test_pc_wrap_no_end        256 OUT instructions and no END: the program counter wraps past address 255 and keeps going
    test_load_longer_than_memory   a load of 260 bytes: the memory pointer wraps and the last 4 bytes overwrite addresses 0..3
    test_back_to_back_waits    WAIT 0 / 1 / 2 / 3 in every order next to each other and next to other instructions
    test_truncated_last_instruction   an image that stops in the middle of an instruction, followed by the old memory contents
    test_reload_alignment      a second load that starts at every cycle from "immediately" to just after `done` of the first

  independent of the model (the model refuses run = 0, so these use their own expectations):
    test_run_pause_array       after `done`, pausing the chip for k clocks (run low) must freeze every accumulator: the output
                               with the pause equals the output without it, with those k clocks removed
    test_run_pause_cu          pausing the chip at random clocks while the CU executes a program must not lose, repeat or
                               reorder an instruction: the final output, `done` and `flag` equal an interpreter's result

Environment variables (besides those of test_lyra.py):
    LYRA_PAUSE_N     trials of test_run_pause_cu (default 40); test_run_pause_array uses a quarter of that
    LYRA_SEED        seed (default: random, printed)
"""
import os
import random
import sys
from dataclasses import replace
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from chip import Pins, cycles_to_done, load_pins                                              # noqa: E402
from isa import (AluConfig, AluOp, End, LdCtx, MacConfig, Out, Sel, Switch, Wait,   # noqa: E402
                 assemble, encode, expand, program_cycles)
from test_lyra import (GRID_MAC, P, check, count_cfg, drive, idle, load, pe_n, rand_cfg,          # noqa: E402
                       reset, slot_n, vec)

SEED = int(os.environ.get("LYRA_SEED", random.SystemRandom().randrange(1 << 30)))


def noisy(pins: list[Pins], rng: random.Random) -> list[Pins]:
    """The same pins with a random sample on the sample bus (the samples must not matter to the program, only to the PEs)."""
    for q in pins:
        q.ui_in = rng.randrange(256)
    return pins


# ---------------------------------------------------------------- model-checked corner cases
def size(prog) -> int:
    """Bytes of the program once assemble() has put the CLUSTER instructions in (no memory-size check)."""
    return sum(len(encode(i, P)) for i in expand(prog, P))    # [scaled]


def cl0_pe(k: int) -> int:
    """A PE of cluster 0 (the cluster every program starts in), so a long run of OUTs needs no CLUSTER instruction."""
    return P.from_addr(0, k % min(4, P.n_pe)) if P.multi_cl else pe_n(k)    # [scaled]


@cocotb.test()
async def test_full_memory(dut):
    """LDCTX (4 bytes each, plus any CLUSTER bytes) as many as fit, then OUTs and an END: exactly one memory (256 bytes on the
    tapeout build), so the END sits at the last address."""
    rng = random.Random(SEED)
    prog = []
    k = 0
    # [scaled] fill by size, because the number of bytes per LDCTX and the memory depth depend on the build
    while True:
        pe = pe_n(k)
        nxt = LdCtx(slot_n(k // P.n_pe), pe, rand_cfg(rng, GRID_MAC[pe]))
        if size(prog + [nxt, End()]) > P.mem_depth:
            break
        prog.append(nxt)
        k += 1
    last_pe = prog[-1].pe
    while size(prog + [End()]) < P.mem_depth:
        prog.append(Out(last_pe))
    prog.append(End())
    image = assemble(prog, P)
    assert len(image) == P.mem_depth, f"test bug: image is {len(image)} bytes"
    await reset(dut)
    pins, last = load(prog)
    exp = await check(dut, idle(2) + noisy(pins, rng) + idle(cycles_to_done(program_cycles(prog, P)) + 30), "full memory")
    assert exp[-1].done == 1, "the model says a full-memory program never finishes"


@cocotb.test()
async def test_pc_wrap_no_end(dut):
    """One memory of OUT instructions and no END: the CU reads the last address, wraps to 0, and goes on executing the same bytes."""
    prog = [Out(cl0_pe(k)) for k in range(P.mem_depth)]
    image = assemble(prog, P)
    assert len(image) == P.mem_depth
    await reset(dut)
    pins, _ = load(prog)
    exp = await check(dut, idle(2) + pins + idle(P.mem_depth * 3 - 60), "pc wrap, no END")
    assert exp[-1].done == 0, "the model says a program with no END finished"


@cocotb.test()
async def test_load_longer_than_memory(dut):
    """Load one memory of OUT bytes and then 4 END bytes. The memory pointer wraps, so the last 4 bytes land on addresses 0..3
    and the program starts with END."""
    image = bytes(encode(Out(cl0_pe(k)), P)[0] for k in range(P.mem_depth)) + bytes(4)
    await reset(dut)
    exp = await check(dut, idle(2) + load_pins(image) + idle(60), "load of one memory and 4 more bytes")
    assert exp[-1].done == 1, "the model does not wrap the load pointer (END from the wrapped bytes expected)"


@cocotb.test()
async def test_back_to_back_waits(dut):
    """WAIT 0, 1, 2, 3 in every pair order, then mixed with other instructions."""
    rng = random.Random(SEED)
    counts = [0, 1, 2, 3]
    prog = []
    for a in counts:
        for b in counts:
            prog += [Wait(a), Wait(b)]
    prog += [Wait(1)] * 12 + [Wait(0)] * 6
    prog += [LdCtx(0, 0, count_cfg(0)), Wait(1), Out(pe_n(1)), Wait(2), Wait(1), Switch(vec(1, 0, 1, 0)), Wait(3), Out(0),
             Wait(0), Wait(1), End()]
    await reset(dut)
    pins, _ = load(prog)
    await check(dut, idle(2) + noisy(pins, rng) + idle(cycles_to_done(program_cycles(prog, P)) + 20), "back-to-back waits")


@cocotb.test()
async def test_truncated_last_instruction(dut):
    """The image stops in the middle of an instruction (1, 2 or 3 bytes of an LDCTX, or half a WAIT). The CU then reads the
    remaining bytes from whatever the memory held before."""
    rng = random.Random(SEED)
    old = [LdCtx(slot_n(1), pe_n(k), rand_cfg(rng, GRID_MAC[pe_n(k)])) for k in range(6)] + [Out(0), End()]
    for cut in (1, 2, 3):
        for tail in ("ldctx", "wait"):
            await reset(dut)
            head = assemble([Out(pe_n(1)), LdCtx(0, 0, count_cfg(0))], P)
            last = encode(LdCtx(0, pe_n(1), rand_cfg(rng, GRID_MAC[pe_n(1)])) if tail == "ldctx" else Wait(rng.randrange(1, 40)), P)
            image = head + last[:min(cut, len(last) - 1)]
            stim = idle(2) + load_pins(assemble(old, P)) + idle(80) + noisy(load_pins(image), rng) + idle(120)
            await check(dut, stim, f"truncated {tail}, {cut} byte(s)")


@cocotb.test()
async def test_reload_alignment(dut):
    """A second load that starts 0, 1, 2, ... clocks after the first one ends, up to just after the first program's `done`."""
    rng = random.Random(SEED)
    prog_a = [LdCtx(0, 0, count_cfg(0)), Wait(30), Out(0), End()]
    prog_b = [LdCtx(0, pe_n(1), count_cfg(pe_n(1))), Out(pe_n(1)), End()]
    for off in range(cycles_to_done(program_cycles(prog_a, P)) + 8):
        await reset(dut)
        a, _ = load(prog_a)
        b, _ = load(prog_b)
        stim = idle(2) + noisy(a, rng) + [Pins(rng.randrange(256)) for _ in range(off)] + noisy(b, rng) + \
            [Pins(rng.randrange(256)) for _ in range(60)]
        await check(dut, stim, f"second load {off} clocks after the first")


# ---------------------------------------------------------------- run pin, independent expectations
def pause_window(stim: list[Pins], t: int, k: int, rng: random.Random) -> list[Pins]:
    """`stim` with the chip paused for k clocks. run reaches the core two clocks after the pin, and ui_in is not registered,
    so the clocks that are skipped are t+2 .. t+k+1 (core run low). Those k sample clocks are inserted as extra random samples,
    which leaves exactly the samples of `stim` for the clocks that are not skipped."""
    out = [replace(q) for q in stim[:t + 2]] + [Pins(rng.randrange(256)) for _ in range(k)] + [replace(q) for q in stim[t + 2:]]
    for c in range(t, t + k):
        out[c].run = 0
    return out


@cocotb.test()
async def test_run_pause_array(dut):
    """After `done`, an accumulator that counts the samples must freeze while run is low and carry on afterwards: with a pause of
    k clocks the output equals the pause-free output with those k clocks cut out. Checked for random pause positions and lengths."""
    rng = random.Random(SEED)
    trials = max(3, int(os.environ.get("LYRA_PAUSE_N", "40")) // 4)
    dut._log.info(f"run pause (array): seed {SEED}, {trials} trials")
    prog = [LdCtx(0, 0, count_cfg(0)), Out(0), End()]
    pins, _ = load(prog)
    gap = cycles_to_done(program_cycles(prog, P)) + 6
    samples = [Pins(rng.choice([1, 1, 1, 0])) for _ in range(90)]       # small samples: the 16-bit sum stays below 127 and keeps changing
    base = idle(2) + pins + idle(gap) + samples + idle(8)
    start = 2 + len(pins) + gap
    await reset(dut)
    out_b = [o.uo_out for o in await drive(dut, base)]
    assert len(set(out_b[start + 10:start + 60])) > 20, "test bug: the baseline output is not moving"
    for i in range(trials):
        t, k = start + rng.randrange(4, 60), rng.randrange(1, 14)
        stim = pause_window(base, t, k, rng)
        await reset(dut)
        out_p = [o.uo_out for o in await drive(dut, stim)]
        for c, v in enumerate(out_p):
            m = c if c <= t + 2 else (t + 2 if c < t + 3 + k else c - k)
            assert v == out_b[m], (f"trial {i} (seed {SEED}), pause of {k} clocks from clock {t}: uo_out at clock {c} is {v}, "
                                   f"a frozen chip would show {out_b[m]}")


def const_cfg(pe: int, k: int):
    """acc = k (a constant), for either PE type: the result does not depend on when the PE was configured or paused."""
    if GRID_MAC[pe]:
        return MacConfig(Sel.ZERO, Sel.ZERO, Sel.CONST, k, 0)
    return AluConfig(AluOp.ADD, Sel.CONST, Sel.ZERO, k)


def interpret(prog) -> tuple[int, int]:
    """What a correct chip shows at the end of `prog` (an END-terminated list of const-only configs): (uo_out, flag)."""
    slots = [[0] * P.n_slots for _ in range(P.n_pe)]          # a slot that was never loaded holds the all-zero config: acc 0
    sel, out, flag = [0] * P.n_pe, 0, 0
    for i in prog:
        if isinstance(i, LdCtx):
            flag |= int(i.slot == sel[i.pe])
            slots[i.pe][i.slot] = i.cfg.const
        elif isinstance(i, Switch):
            sel = list(i.vector)
        elif isinstance(i, Out):
            out = i.pe
    return slots[out][sel[out]] & 0xFF, flag


@cocotb.test()
async def test_run_pause_cu(dut):
    """Random programs of constant-valued configs (so the final output does not depend on timing) with the chip paused at random
    clocks while the CU runs. Whatever the pauses do to the timing, the CU must execute every instruction once and in order:
    the final output, `done` and `flag` must equal the interpreter's."""
    rng = random.Random(SEED)
    trials = int(os.environ.get("LYRA_PAUSE_N", "40"))
    dut._log.info(f"run pause (CU): seed {SEED}, {trials} trials")
    for i in range(trials):
        prog = [LdCtx(s, pe, const_cfg(pe, rng.randint(-128, 127))) for s in range(P.n_slots) for pe in range(P.n_pe)]
        for _ in range(rng.randint(0, 5)):
            k = rng.random()
            if k < 0.35:
                pe = rng.randrange(P.n_pe)
                prog.append(LdCtx(rng.randrange(P.n_slots), pe, const_cfg(pe, rng.randint(-128, 127))))
            elif k < 0.60:
                prog.append(Switch([rng.randrange(P.n_slots) for _ in range(P.n_pe)]))
            elif k < 0.80:
                prog.append(Wait(rng.choice([0, 1, 2, 3, 6, 12])))
            else:
                prog.append(Out(rng.randrange(P.n_pe)))
        prog += [Out(rng.randrange(P.n_pe)), End()]
        want_out, want_flag = interpret(prog)
        cost = program_cycles(prog, P)
        await reset(dut)
        pins, _ = load(prog)
        run_len = cycles_to_done(cost)
        post = idle(run_len + 40)
        windows = [(rng.randrange(0, run_len + 4), rng.randrange(1, 16)) for _ in range(rng.randint(1, 4))]
        for t, k in windows:
            for c in range(t, t + k):
                post[c].run = 0
        post += idle(60 + 8 * sum(k for _, k in windows))
        seen = await drive(dut, idle(2) + pins + post)
        tail = seen[-6:]
        got = (tail[-1].uo_out, tail[-1].done, tail[-1].flag)
        assert all((o.uo_out, o.done, o.flag) == got for o in tail), f"trial {i}: the output is still changing at the end: {tail}"
        assert got == (want_out, 1, want_flag), (f"trial {i} (seed {SEED}): final (uo_out, done, flag) = {got}, expected "
                                                 f"{(want_out, 1, want_flag)} for program {prog} with pauses {windows}")
