"""Cluster addressing of the scaled array (arrays with more than 4 PEs). Skipped on a single-cluster build.

    test_cluster_every_pe       every PE of the array, loaded and read out, through the CLUSTER instructions that assemble() puts in
    test_cluster_explicit       explicit CLUSTER instructions in a random order, with ldctx and out for PEs of any cluster
    test_cluster_bad_number     a CLUSTER number that does not exist: flag rises, ldctx and out do nothing until a valid CLUSTER
    test_cluster_reset_on_load  the CLUSTER register is 0 after a new load, whatever the last program left in it

Run through verify.py (`variants` builds the scaled arrays); env: the same as test_lyra (LYRA_ROWS, LYRA_COLS, ...), LYRA_SEED.
"""
import os
import random
import sys
from pathlib import Path

import cocotb

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from chip import Pins, cycles_to_done, load_pins                                   # noqa: E402
from isa import (AluConfig, AluOp, Cluster, End, LdCtx, MacConfig, Out, Sel, Switch, Wait,   # noqa: E402
                 assemble, encode, program_cycles)
from test_lyra import GRID_MAC, P, check, drive, idle, load, reset, vec                   # noqa: E402

SEED = int(os.environ.get("LYRA_SEED", random.SystemRandom().randrange(1 << 30)))


def const_cfg(pe: int, k: int):
    """acc = k (a constant), for either PE type."""
    if GRID_MAC[pe]:
        return MacConfig(Sel.ZERO, Sel.ZERO, Sel.CONST, k, 0)
    return AluConfig(AluOp.ADD, Sel.CONST, Sel.ZERO, k)


def noisy(pins, rng):
    for q in pins:
        q.ui_in = rng.randrange(256)
    return pins


def applies() -> bool:
    if not P.multi_cl or P.n_slots < 2:
        return False
    return True


def tail(prog) -> int:
    return cycles_to_done(program_cycles(prog, P)) + 20


@cocotb.test()
async def test_cluster_every_pe(dut):
    """PE k gets the constant k + 1 in slot 1 (so no write hits the running slot), then each PE is selected with OUT in a
    scrambled order. The model comparison covers the RTL; the check against the constants is independent of the model."""
    if not applies():
        dut._log.info("single cluster build: skipped")
        return
    rng = random.Random(SEED)
    order = list(range(P.n_pe))
    rng.shuffle(order)
    prog = [LdCtx(1, pe, const_cfg(pe, pe + 1)) for pe in order]
    prog.append(Switch(vec(1)))
    outs = list(range(P.n_pe))
    rng.shuffle(outs)
    for pe in outs:
        prog += [Out(pe), Wait(2)]
    prog.append(End())
    await reset(dut)
    pins, _ = load(prog)
    exp = await check(dut, idle(2) + noisy(pins, rng) + idle(tail(prog)), "every PE")
    seen = [o.uo_out for o in exp]
    for pe in range(P.n_pe):
        assert pe + 1 in seen, f"PE {pe} (cluster {P.to_addr(pe)[0]}) never showed its constant {pe + 1}: the model addresses it wrongly"
    assert exp[-1].flag == 0, "a load into a slot that was not running raised the flag"


@cocotb.test()
async def test_cluster_explicit(dut):
    """Programs with explicit CLUSTER instructions (some redundant, some for clusters that are not needed) mixed with ldctx and
    out for PEs of every cluster, in a random order."""
    if not applies():
        dut._log.info("single cluster build: skipped")
        return
    rng = random.Random(SEED + 1)
    for trial in range(max(6, int(os.environ.get("LYRA_N", "40")) // 4)):
        prog = []
        for _ in range(rng.randint(4, 14)):
            k = rng.random()
            pe = rng.randrange(P.n_pe)
            if k < 0.35:
                prog.append(LdCtx(rng.randrange(1, P.n_slots), pe, const_cfg(pe, rng.randint(-128, 127))))
            elif k < 0.50:
                prog.append(Cluster(rng.randrange(P.n_cl)))
            elif k < 0.65:
                prog.append(Switch(vec(rng.randrange(P.n_slots), rng.randrange(P.n_slots))))
            elif k < 0.80:
                prog.append(Wait(rng.choice([0, 1, 2, 5, 9])))
            else:
                prog.append(Out(pe))
        prog.append(End())
        await reset(dut)
        pins, _ = load(prog)
        await check(dut, idle(2) + noisy(pins, rng) + idle(tail(prog)), f"explicit CLUSTER, trial {trial} (seed {SEED + 1})")


@cocotb.test()
async def test_cluster_bad_number(dut):
    """CLUSTER n with n >= the number of clusters: flag rises, a following ldctx and out do nothing, and a valid CLUSTER makes
    them work again. Built from raw encodings, because assemble() would put the right CLUSTER back before every ldctx."""
    if not applies():
        dut._log.info("single cluster build: skipped")
        return
    bad_numbers = sorted({P.n_cl, (1 << P.cl_w) - 1, 31} - set(range(P.n_cl)))
    for n in bad_numbers:
        raw = b"".join(encode(i, P) for i in [
            Cluster(n), LdCtx(1, 0, const_cfg(0, 77)), Out(1),             # both must do nothing
            Switch(vec(1)), Wait(4),                                       # PE 0 now runs slot 1: its zero config if the write was ignored
            Cluster(0), LdCtx(1, 0, const_cfg(0, 55)), Out(0),             # valid again: these work
            Wait(4), End()])
        await reset(dut)
        pins = load_pins(raw)
        stim = idle(2) + pins + idle(160)
        exp = await check(dut, stim, f"bad cluster {n}")
        seen = [o.uo_out for o in exp]
        assert 77 not in seen, f"cluster {n}: the ldctx under a cluster that does not exist wrote a PE"
        assert exp[-1].uo_out == 55 and exp[-1].done == 1, f"cluster {n}: after a valid CLUSTER the model ends at {exp[-1]}"
        assert exp[-1].flag == 1, f"cluster {n}: the flag did not rise for a cluster that does not exist"


@cocotb.test()
async def test_cluster_reset_on_load(dut):
    """A program leaves the CLUSTER register at the last cluster. A second load, without a reset in between, must start at
    cluster 0 again (the second program has no CLUSTER instruction, as assemble() relies on that)."""
    if not applies():
        dut._log.info("single cluster build: skipped")
        return
    rng = random.Random(SEED + 2)
    last_pe = P.n_pe - 1
    prog_a = [Cluster(P.n_cl - 1), LdCtx(1, last_pe, const_cfg(last_pe, 3)), Switch(vec(1)), Out(last_pe), End()]
    prog_b = [LdCtx(1, 0, const_cfg(0, 9)), Switch(vec(1)), Out(0), End()]
    assert not any(isinstance(i, Cluster) for i in __import__("isa").expand(prog_b, P)), "test bug: prog_b needs no CLUSTER"
    await reset(dut)
    a, _ = load(prog_a)
    b, _ = load(prog_b)
    stim = idle(2) + noisy(a, rng) + idle(tail(prog_a)) + noisy(b, rng) + idle(tail(prog_b))
    exp = await check(dut, stim, "reload after a program that left CLUSTER at the last cluster")
    assert exp[-1].uo_out == 9 and exp[-1].done == 1, f"the second program ends at {exp[-1]} in the model, expected 9"
