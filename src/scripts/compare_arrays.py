# 2x2 against 2x4: the same job, counted in clock cycles, using the golden model and the ISA's own cost functions.
#
#   python src/scripts/compare_arrays.py                    print the comparison
#   python src/scripts/compare_arrays.py -n 4096            longer stream
#   python src/scripts/compare_arrays.py --vectors DIR      also write the 2x4 test vectors into DIR (for the RTL replay)
#
# What is counted: cycles from the first cfg_en clock until the last sample has been applied.
#   load   = cycles_to_done(program_cycles(program))     (program bytes loaded, executed, `done` high; chip.py's own predictor)
#   stream = one sample per clock (ui_in), one output per clock after a fixed lag of at most 5 clocks (not counted)
# The array has no sample memory (LD / ST are reserved), so a job that does not fit one configuration needs the host to
# replay the stream through the chip once per configuration and to combine the results itself.

import argparse
import random
from pathlib import Path
from typing import List

from chip import cycles_to_done, narrow_out, sat, sra
from isa import End, LdCtx, Out, Params, assemble, program_cycles
from kernels import U_PATH, Kernel, fir
from kernels_2x4 import FIR8_TAPS, P24, chain, fir8
from runner import check, run_kernel, write_vector

P22 = Params()


def program_of(k: Kernel):
    cols = k.p.cols
    prog = [LdCtx(0, r * cols + c, cfg) for (r, c), cfg in sorted(k.cfgs.items())]
    return prog + [Out(k.out_loc[0] * cols + k.out_loc[1]), End()]


def load_cycles(k: Kernel) -> int:
    return cycles_to_done(program_cycles(program_of(k), k.p))


def program_bytes(k: Kernel) -> int:
    return len(assemble(program_of(k), k.p))


def burst_stimulus(n: int, seed: int = 3, noise: int = 8, burst=(60, 120), gap: int = 20, width: int = 5) -> List[int]:
    """Low-level noise with a burst every `gap` + `width` samples: a stand-in for a pulse in a sensor signal."""
    rng = random.Random(seed)
    xs: List[int] = []
    while len(xs) < n:
        xs += [rng.randint(-noise, noise) for _ in range(gap)]
        xs += [rng.randint(*burst) for _ in range(width)]
    return xs[:n]


def table(rows: List[List[str]]) -> str:
    w = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return "\n".join("  " + "  ".join(c.ljust(w[i]) for i, c in enumerate(r)) for r in rows)


# ---------------------------------------------------------------------------------------------------- job A: 8-tap FIR
def job_fir8(n: int):
    h = FIR8_TAPS
    xs = burst_stimulus(n)
    k8 = fir8(h)
    r8 = check(k8, xs)

    ka, kb = fir(h[:4], U_PATH, P22), fir(h[4:], U_PATH, P22)       # the two halves, each fits 2x2
    ra, rb = run_kernel(ka, xs), run_kernel(kb, xs)
    # the host sees only the 8-bit pins; the second half is 4 samples late
    ya, yb = ra.pins, rb.pins
    host = [sat(ya[t] + (yb[t - 4] if t >= 4 else 0), 16) for t in range(n)]
    exact = host == r8.outputs

    l24, l22a, l22b = load_cycles(k8), load_cycles(ka), load_cycles(kb)
    t24 = l24 + n
    t22 = (l22a + n) + (l22b + n)
    return dict(name="8-tap FIR", k24=k8, exact=exact, t24=t24, t22=t22, passes22=2, passes24=1,
                prog24=program_bytes(k8), prog22=[program_bytes(ka), program_bytes(kb)],
                pes24=8, pes22=4, macs24=8, macs22=4,
                host22="add the two result streams, delay one by 4 samples (1 add per sample)",
                host24="nothing")


# ---------------------------------------------------------------------------------------------------- job B: FIR -> scale -> threshold
def job_chain(n: int, h=(16, 32, 32, 16), scale_shift=1, thr=20):
    xs = burst_stimulus(n)
    kc = chain(list(h), scale_shift, thr)
    rc = check(kc, xs)

    kf = fir(list(h), U_PATH, P22)                                  # all a 2x2 all-MAC chip can do of this job
    rf = run_kernel(kf, xs)

    def host_post(pins):                                            # scale, subtract, rectify, on the host
        return [max(sat(sra(v, scale_shift) - thr, 16), 0) for v in pins]
    z = host_post(rf.pins)
    # the chip's pipeline adds three registers after the FIR; line the host result up with it
    exact = all(rc.outputs[t + 3] == z[t] for t in range(n - 3))

    lc, lf = load_cycles(kc), load_cycles(kf)
    return dict(name="FIR4 -> scale -> threshold", k24=kc, exact=exact, t24=lc + n, t22=lf + n, passes22=1, passes24=1,
                prog24=program_bytes(kc), prog22=[program_bytes(kf)],
                pes24=7, pes22=4, macs24=4, macs22=4,
                host22="scale, subtract, rectify: 3 ops per sample on the host (the chip only does the FIR)",
                host24="nothing")


def range_demo(n: int):
    """The 2x2 hands its FIR result to the host through the 8-bit pins. If that result is out of range the host
    gets a clipped value; on 2x4 the stages after the FIR still see the full 16-bit register."""
    out = []
    for label, h in (("gain 0.75 (normal)", (16, 32, 32, 16)), ("gain 3.1 (needs range)", (100, 90, 80, 70))):
        kc = chain(list(h), 2, 20)
        xs = burst_stimulus(n)
        rc = check(kc, xs)
        rf = run_kernel(fir(list(h), U_PATH, P22), xs)
        z = [max(sat(sra(v, 2) - 20, 16), 0) for v in rf.pins]
        bad = sum(1 for t in range(n - 3) if rc.outputs[t + 3] != z[t])
        clipped = sum(1 for v in rf.outputs if abs(v) > 127)
        out.append((label, bad, clipped))
    return out


# ---------------------------------------------------------------------------------------------------- report
def main() -> None:
    ap = argparse.ArgumentParser(description="2x2 against 2x4, counted in clock cycles")
    ap.add_argument("-n", type=int, default=1024, help="samples in the stream")
    ap.add_argument("--vectors", metavar="DIR", help="write the 2x4 test vectors into DIR")
    a = ap.parse_args()
    n = a.n

    jobs = [job_fir8(n), job_chain(n)]
    print(f"2x2 against 2x4, {n} samples. Cycles = program load + stream (chip.py cycles_to_done, one sample per clock).\n")
    for j in jobs:
        print(f"{j['name']}")
        rows = [["", "2x2 all-MAC", "2x4"],
                ["layout needed", "1111", "11111111" if j["pes24"] == 8 else "00001111 (row 0 MAC, row 1 ALU)"],
                ["PEs used", str(j["pes22"]), str(j["pes24"])],
                ["passes over the stream", str(j["passes22"]), str(j["passes24"])],
                ["program bytes", " + ".join(map(str, j["prog22"])), str(j["prog24"])],
                ["total cycles", str(j["t22"]), str(j["t24"])],
                ["samples per cycle (effective)", f"{n / j['t22']:.3f}", f"{n / j['t24']:.3f}"],
                ["host work", j["host22"], j["host24"]],
                ["result identical to the maths reference", "yes" if j["exact"] else "NO", "yes"]]
        print(table(rows))
        ratio = j["t22"] / j["t24"]
        if j["passes22"] > j["passes24"]:
            print(f"  2x2 total cycles / 2x4 total cycles: {ratio:.2f}x  (the 2x2 needs {j['passes22']} passes over the stream)\n")
        else:
            print(f"  2x2 total cycles / 2x4 total cycles: {ratio:.2f}x  (no cycle gain: both make one pass. The 2x4 gain is host work "
                  f"removed, {3 * n} operations here, and the 16-bit range kept on chip, see below)\n")

    print("Range through the 8-bit pins (job B, scale_shift 2, FIR taps shown by gain):")
    for label, bad, clipped in range_demo(n):
        print(f"  {label:26s} FIR outputs beyond +-127: {clipped:4d}   2x2+host differs from 2x4 on {bad} of {n - 3} outputs")
    print()

    if a.vectors:
        d = Path(a.vectors)
        for j in jobs:
            k = j["k24"]
            write_vector(k, burst_stimulus(96, seed=5), d / f"{k.name}.json")
            write_vector(k, burst_stimulus(96, seed=11, noise=127, burst=(-128, 127), gap=6, width=4), d / f"{k.name}_edge.json")
        print(f"wrote 2x4 vectors to {d}")


if __name__ == "__main__":
    main()
