"""Invariant monitors on the CU and the program memory (cocotb 2.1, needs a build with --public-flat-rw).

A coroutine samples a set of internal signals once per clock (at the falling edge plus 2 ns, when everything has settled) and
checks properties that must hold in every cycle of every simulation, whatever the program. They are checked while two stimulus
sets run:

    test_invariants_random   the random scenarios of test_lyra.py (also compared with the model, as usual)
    test_invariants_paused   the same scenarios with the chip paused (run low) at random clocks, driven without the model
                             (the model does not implement run = 0), so the freeze logic of the CU is exercised on arbitrary programs

Properties (S(t) = the sampled state in cycle t):
    done_sticky        done falls only when the CU is in reset (a load, or rst_n)
    flag_sticky        same for flag
    buf_ptr_range      the instruction buffer pointer never exceeds the number of buffer bytes
    no_overflow        the buffer-overflow guard `ovf` never fires
    exec_needs_run     an instruction executes only while run is high and done is low
    one_strobe         at most one of cfg_we / sw_en / out_set per cycle, and only when an instruction executes
    asw_needs_write    active_slot_write only together with cfg_we
    mem_we_re_excl     the program memory never sees a write and a read in the same cycle
    no_fetch_when_done the CU issues no read once done is high
    pc_step            the program counter moves by 0, +1 or -1 per cycle (modulo the memory size), and not by +1 while run was low
    uio_oe_constant    the pin directions never change

Environment variables:
    LYRA_N            random scenarios per test (default 200)
    LYRA_SEED         seed (default random, printed)
    LYRA_NUM_BUF      bytes in the CU instruction buffer (default: the longest instruction, 4 or the SWITCH length if that is longer)
    LYRA_MON_REPORT   path prefix; the counts and violations go to <prefix>.<test name>.json
"""
import json
import os
import random
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

import cocotb
from cocotb.triggers import FallingEdge, Timer

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from chip import Pins                                                    # noqa: E402
from test_lyra import P, check, drive, reset, scenario                      # noqa: E402

from isa import sw_bytes                                                  # noqa: E402  [scaled]
NUM_BUF = int(os.environ.get("LYRA_NUM_BUF", max(4, sw_bytes(P))))   # [scaled] the longest instruction: LDCTX (4), or a streamed SWITCH
MEM_DEPTH = 1 << int(os.environ.get('LYRA_MEMAW', 8))
STATS: Counter = Counter()
VIOL: list = []


def snap(dut) -> dict:
    cu, core = dut.u_core.u_cu, dut.u_core
    v = lambda h: int(h.value)
    return {"rst_n": v(dut.rst_n), "cu_rst_n": v(core.cu_rst_n), "done": v(cu.done_q), "flag": v(cu.flag_q),
            "ptr": v(cu.inst_buf_ptr), "ovf": v(cu.ovf), "exec": v(getattr(cu, "exec")), "cfg_we": v(cu.cfg_we),
            "sw_en": v(cu.sw_en), "out_set": v(cu.out_set), "pc": v(cu.pc), "run": v(cu.run), "inst_re": v(cu.inst_re),
            "asw": v(core.u_cluster.active_slot_write), "we": v(core.u_mem.we), "re": v(core.u_mem.re),
            "oe": v(dut.uio_oe)}


def note(rule: str, t: int, cur: dict, prev: dict | None) -> None:
    VIOL.append({"rule": rule, "cycle": t, "state": cur, "previous": prev})


def check_state(t: int, prev: dict | None, cur: dict) -> None:
    STATS["cycles"] += 1
    STATS["run_low_cycles"] += 1 - cur["run"]
    STATS["exec_cycles"] += cur["exec"]
    STATS["cfg_we"] += cur["cfg_we"]
    STATS["sw_en"] += cur["sw_en"]
    STATS["out_set"] += cur["out_set"]
    in_reset = not cur["cu_rst_n"] or not cur["rst_n"]
    if cur["ptr"] > NUM_BUF:
        note("buf_ptr_range", t, cur, prev)
    if cur["ovf"] and cur["cu_rst_n"]:
        note("no_overflow", t, cur, prev)
    if cur["exec"] and (not cur["run"] or cur["done"]):
        note("exec_needs_run", t, cur, prev)
    if cur["cfg_we"] + cur["sw_en"] + cur["out_set"] > 1 or (cur["cfg_we"] + cur["sw_en"] + cur["out_set"] and not cur["exec"]):
        note("one_strobe", t, cur, prev)
    if cur["asw"] and not cur["cfg_we"]:
        note("asw_needs_write", t, cur, prev)
    if cur["we"] and cur["re"]:
        note("mem_we_re_excl", t, cur, prev)
    if cur["done"] and cur["inst_re"] and cur["cu_rst_n"]:
        note("no_fetch_when_done", t, cur, prev)
    if cur["oe"] != 0b0001_1000:
        note("uio_oe_constant", t, cur, prev)
    if prev is not None and not in_reset and prev["cu_rst_n"] and prev["rst_n"]:
        if prev["done"] and not cur["done"]:
            note("done_sticky", t, cur, prev)
        if prev["flag"] and not cur["flag"]:
            note("flag_sticky", t, cur, prev)
        d = (cur["pc"] - prev["pc"]) % MEM_DEPTH
        if d not in (0, 1, MEM_DEPTH - 1):
            note("pc_step", t, cur, prev)
        if d == 1 and not prev["run"]:
            note("pc_step", t, cur, prev)               # advanced while the chip was paused
        STATS["pc_back_steps"] += d == MEM_DEPTH - 1


async def monitor(dut) -> None:
    t, prev = 0, None
    while True:
        await FallingEdge(dut.clk)
        await Timer(2, "ns")
        cur = snap(dut)
        check_state(t, prev, cur)
        prev, t = cur, t + 1


def finish(dut, name: str) -> None:
    summary = {"test": name, "counts": dict(STATS), "violations": len(VIOL), "first": VIOL[:5]}
    dut._log.info(f"monitors: {dict(STATS)}, {len(VIOL)} violations")
    path = os.environ.get("LYRA_MON_REPORT")
    if path:
        Path(f"{path}.{name}.json").write_text(json.dumps(summary, indent=2, default=str))
    assert not VIOL, f"{len(VIOL)} invariant violations; first: {VIOL[:3]}"


@cocotb.test()
async def test_invariants_random(dut):
    seed = int(os.environ.get("LYRA_SEED", random.SystemRandom().randrange(1 << 30)))
    n = int(os.environ.get("LYRA_N", "200"))
    dut._log.info(f"invariants (random scenarios): seed {seed}, {n} scenarios")
    rng = random.Random(seed)
    STATS.clear(); VIOL.clear()
    task = cocotb.start_soon(monitor(dut))
    for i in range(n):
        await reset(dut)
        await check(dut, scenario(rng), f"scenario {i} (seed {seed})")
    task.cancel()
    finish(dut, "random")


@cocotb.test()
async def test_invariants_paused(dut):
    seed = int(os.environ.get("LYRA_SEED", random.SystemRandom().randrange(1 << 30))) + 1
    n = int(os.environ.get("LYRA_N", "200"))
    dut._log.info(f"invariants (paused chip): seed {seed}, {n} scenarios")
    rng = random.Random(seed)
    STATS.clear(); VIOL.clear()
    task = cocotb.start_soon(monitor(dut))
    for i in range(n):
        await reset(dut)
        stim = [replace(q) for q in scenario(rng)]
        for _ in range(rng.randint(1, 6)):
            t, k = rng.randrange(len(stim)), rng.randrange(1, 20)
            for c in range(t, min(len(stim), t + k)):
                stim[c].run = 0
        await drive(dut, stim)                      # no model: it does not implement run = 0
    task.cancel()
    finish(dut, "paused")
