# Noise removal: moving average over 2, 4 and 8 samples, one after the other. Longer window = smoother and slower.
import math
import random
from demo_common import *


def smooth(k, taps):
    cfg, prev = {}, None
    for pe in SNAKE[:taps]:
        cfg[pe], prev = tap(pe, prev), pe
    out = SNAKE[taps]                                   # the next PE on the path divides by the number of taps
    cfg[out] = shift_right(out, prev, taps.bit_length() - 1)
    load_and_out(k, cfg, out)


rng = random.Random(1)
x = [round(45 * math.sin(2 * math.pi * i / 90) + rng.gauss(0, 12)) for i in range(200)]
cgra, panels = connect(), []
for taps in (2, 4, 8):
    y = run(cgra, f"{taps}-sample average", smooth, x, lambda x, n: sum(at(x, n - i) for i in range(taps)) >> (taps.bit_length() - 1),
            taps=taps)
    panels.append((f"{taps}-sample average ({taps + 1} PEs)", x, y))
plot("demo_1_smoothing.svg", "Moving average", panels)
