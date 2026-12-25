# Two kernels resident on the SAME five PEs, one in each config slot. One switch instruction picks which one runs.
# (The FPGA wrapper sends samples after the program ends, so the switch happens before the data, not during it.)
import math
import random
from demo_common import *

PES, OUT = [0, 1, 2, 3], 7


def two_contexts(k, which):
    low, high, prev = {}, {}, None
    for i, pe in enumerate(PES):
        low[pe] = tap(pe, prev)                                                  # +1 +1 +1 +1: keeps slow changes
        if i % 2:
            high[pe] = tap(pe, prev, coeff=-1)                                   # +1 -1 +1 -1: keeps fast changes
        else:
            high[pe] = tap(pe, prev)
        prev = pe
    low[OUT] = high[OUT] = shift_right(OUT, prev, 2)
    for pe, cfg in low.items():
        k.ldctx(cfg, pe=pe, slot=1)
    k.switch({pe: 1 for pe in low})                                              # low-pass is now active
    for pe, cfg in high.items():
        k.ldctx(cfg, pe=pe, slot=0)                                              # load the other slot meanwhile
    if which == "high":
        k.switch({pe: 0 for pe in high})
    k.out(pe=OUT)


rng = random.Random(3)
x = [round(40 * math.sin(2 * math.pi * i / 100) + (18 if i % 2 else -18) * (60 <= i < 140) + rng.gauss(0, 2))
     for i in range(200)]
low = lambda x, n: (at(x, n) + at(x, n - 1) + at(x, n - 2) + at(x, n - 3)) >> 2
high = lambda x, n: (at(x, n - 3) - at(x, n - 2) + at(x, n - 1) - at(x, n)) >> 2
cgra = connect()
a = run(cgra, "slot 1: low-pass", two_contexts, x, low, which="low")
b = run(cgra, "slot 0: high-pass", two_contexts, x, high, which="high")
plot("demo_4_contexts.svg", "Two contexts on the same PEs", [("slot 1: low-pass", x, a), ("slot 0: high-pass", x, b)])
