# Echo: y[n] = x[n] + x[n-D] / 2. The PEs themselves are the delay line, one sample per PE.
from demo_common import *


def echo(k, delay):                                       # delay must be odd, so that the mixing PE is a MAC
    cfg, prev = {}, None
    for pe in SNAKE[:delay]:
        cfg[pe], prev = copy(pe, prev), pe
    out = SNAKE[delay]
    cfg[out] = MacConfig(sel_a=toward(out, prev), sel_b=Sel.CONST, sel_c=Sel.SAMPLE, const=64, shift=7)
    load_and_out(k, cfg, out)


x = [0] * 120
for start, h in ((5, 80), (50, -70), (80, 60)):
    x[start:start + 3] = [h, h, h]
cgra, panels = connect(), []
for delay in (5, 13):
    y = run(cgra, f"echo after {delay} samples", echo, x, lambda x, n: x[n] + (at(x, n - delay) >> 1), delay=delay)
    panels.append((f"delay {delay} ({delay + 1} PEs)", x, y))
plot("demo_3_echo.svg", "Echo", panels)
