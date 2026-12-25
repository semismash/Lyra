# Spike detector: |x[n] - x[n-1]|, then only the part above a threshold. Both outputs come from one loaded kernel.
import math
import random
from demo_common import *

THRESHOLD = 25


def spikes(k, out):
    load_and_out(k, {
        1:  mac(Sel.SAMPLE),                              # x[n-1]
        2:  alu(AluOp.SUB, Sel.SAMPLE, Sel.W),            # diff = x[n] - x[n-1]
        3:  mac(Sel.W),                                   # +diff
        6:  mac(Sel.N, coeff=-1),                         # -diff
        7:  alu(AluOp.MAX, Sel.N, Sel.W),                 # |diff|
        11: mac(Sel.N),                                   # copy
        10: alu(AluOp.SUB, Sel.E, Sel.CONST, const=THRESHOLD),
        9:  mac(Sel.E),                                   # copy
        8:  alu(AluOp.MAX, Sel.E, Sel.ZERO),              # keep only what is above the threshold
    }, out)


rng = random.Random(2)
x = [round(20 * math.sin(2 * math.pi * i / 100) + rng.gauss(0, 3)) for i in range(200)]
for i, h in ((40, 60), (95, -55), (150, 70), (172, 35)):
    x[i] += h
jump = lambda x, n: abs(at(x, n) - at(x, n - 1))
cgra = connect()
a = run(cgra, "jump size", spikes, x, jump, out=7)
b = run(cgra, "jumps above threshold", spikes, x, lambda x, n: max(jump(x, n) - THRESHOLD, 0), out=8)
plot("demo_2_spikes.svg", "Spike detector", [("jump size", x, a), (f"jump size above {THRESHOLD}", x, b)])
