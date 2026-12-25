# Band-pass from two filters running AT THE SAME TIME: a 2-sample average minus an 8-sample average (times 2).
# Removes both the slow drift and most of the sample-to-sample noise. 15 of the 16 PEs.
import math
import random
from demo_common import *


def bandpass(k):
    cfg, prev = {}, None
    for pe in SNAKE[:8]:                                  # long branch: sum of 8
        cfg[pe], prev = tap(pe, prev), pe
    cfg[8] = shift_right(8, prev, 2)                      # sum8 / 4
    cfg[12] = copy(12, 8)
    cfg[15] = tap(15, None)                               # short branch: sum of 2
    cfg[11] = tap(11, 15)
    cfg[10] = copy(10, 11)                                # delay it to line up with the long branch
    cfg[14] = copy(14, 10)
    cfg[13] = alu(AluOp.SUB, toward(13, 14), toward(13, 12))
    load_and_out(k, cfg, 13)


rng = random.Random(4)
x = [round(35 * math.sin(2 * math.pi * i / 200) + 22 * math.sin(2 * math.pi * i / 16) * (50 <= i < 150)
           + rng.gauss(0, 4)) for i in range(220)]
y = run(connect(), "band-pass", bandpass, x,
        lambda x, n: at(x, n) + at(x, n - 1) - (sum(at(x, n - i) for i in range(8)) >> 2))
plot("demo_5_bandpass.svg", "Band-pass: two filters at once", [("band-pass output", x, y)])
