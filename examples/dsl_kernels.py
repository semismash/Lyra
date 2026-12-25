# Four kernels resident on a 4x4 array, all reading the same input. out() picks which one you see.
#   python examples/dsl_kernels.py          board and model must agree (needs the 0101101001011010 bitstream)
#   python examples/dsl_kernels.py --sim    model only, no board
#
# Checkerboard layout (A = ALU, M = MAC):
#   [ 0A  1M  2A  3M ]    smooth: 0 1 2 3 7
#   [ 4M  5A  6M  7A ]    peak:   5
#   [ 8A  9M 10A 11M ]    clip:   13 12 8
#   [12M 13A 14M 15A ]    edge:   9 10 11 14 15

import math
import random
import sys
from pathlib import Path
REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src" / "scripts"), str(REPO / "fpga" / "host")]
from lyra_dsl import CGRA, PECluster, AluConfig, AluOp, MacConfig, Sel

PORT = "COM5"
LIMIT = 30          # clipper range is -LIMIT..LIMIT


def alu(op, a, b=Sel.ZERO, const=0):
    return AluConfig(op=op, sel_a=a, sel_b=b, const=const)


def mac(a, c=Sel.ZERO, coeff=1):            # a * coeff + c
    return MacConfig(sel_a=a, sel_b=Sel.CONST, sel_c=c, const=coeff, shift=0)


CONFIGS = {
    # smooth: 4-tap moving average, one tap added per PE
    0:  alu(AluOp.ADD, Sel.SAMPLE),
    1:  mac(Sel.SAMPLE, c=Sel.W),
    2:  alu(AluOp.ADD, Sel.SAMPLE, Sel.W),
    3:  mac(Sel.SAMPLE, c=Sel.W),
    7:  alu(AluOp.SRA, Sel.N, Sel.CONST, const=2),
    # peak: largest sample so far
    5:  alu(AluOp.MAX, Sel.SELF, Sel.SAMPLE),
    # clip: lower bound, copy, upper bound
    13: alu(AluOp.MAX, Sel.SAMPLE, Sel.CONST, const=-LIMIT),
    12: mac(Sel.E),
    8:  alu(AluOp.MIN, Sel.S, Sel.CONST, const=LIMIT),
    # edge: |x[n] - x[n-1]|
    9:  mac(Sel.SAMPLE),                            # x[n-1]
    10: alu(AluOp.SUB, Sel.SAMPLE, Sel.W),          # x[n] - x[n-1]
    11: mac(Sel.W),                                 # +diff
    14: mac(Sel.N, coeff=-1),                       # -diff
    15: alu(AluOp.MAX, Sel.N, Sel.W),               # abs
}
OUTPUT = {"smooth": 7, "peak": 5, "clip": 8, "edge": 15}


def four_kernels(k, show):
    for pe, cfg in CONFIGS.items():                 # slot 0 is active (idle), so fill slot 1
        k.ldctx(cfg, pe=pe, slot=1)
    k.switch({pe: 1 for pe in CONFIGS})             # all kernels start on the same cycle
    k.out(pe=OUTPUT[show])


def reference(name, x):                             # the same four functions in plain Python
    at = lambda n: x[n] if n >= 0 else 0
    f = {"smooth": lambda n: (at(n) + at(n - 1) + at(n - 2) + at(n - 3)) >> 2,
         "peak":   lambda n: max([0] + x[:n + 1]),
         "clip":   lambda n: max(-LIMIT, min(LIMIT, at(n))),
         "edge":   lambda n: abs(at(n) - at(n - 1))}[name]
    return [f(n) for n in range(len(x))]


def test_signal(n=200):
    rng = random.Random(1)
    x = [round(40 * math.sin(2 * math.pi * i / 80) + rng.gauss(0, 6)) for i in range(n)]
    x[60] += 45                                     # a spike
    return [max(-100, min(100, v)) for v in x]


def lag_of(out, ref, max_lag=12):
    for lag in range(max_lag):
        if all(out[i + lag] == ref[i] for i in range(len(ref) - max_lag)):
            return lag
    return None


def write_svg(path, title, x, outputs, width=1000, height=200):      # one panel per kernel, no libraries needed
    lo = min(map(min, [x, *outputs.values()])) - 5
    hi = max(map(max, [x, *outputs.values()])) + 5
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{40 + height * len(outputs)}" '
           f'font-family="sans-serif" font-size="14"><rect width="100%" height="100%" fill="white"/>'
           f'<text x="50" y="25" font-size="18">{title}</text>']
    for k, (name, y) in enumerate(outputs.items()):
        top = 40 + k * height
        px = lambda i: 50 + i * (width - 70) / (len(x) - 1)
        py = lambda v: top + 10 + (hi - v) * (height - 20) / (hi - lo)
        for v in (-40, 0, 40):
            out.append(f'<line x1="50" x2="{width - 20}" y1="{py(v):.1f}" y2="{py(v):.1f}" stroke="#ddd"/>'
                       f'<text x="42" y="{py(v) + 5:.1f}" text-anchor="end" fill="#666">{v}</text>')
        for data, color in ((x, "#bbb"), (y, "#1f6fb4")):
            pts = " ".join(f"{px(i):.1f},{py(v):.1f}" for i, v in enumerate(data))
            out.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.8"/>')
        out.append(f'<text x="60" y="{top + 18}" fill="#1f6fb4">{name}</text>')
    Path(path).write_text("\n".join(out) + "</svg>\n")


def main():
    sim = "--sim" in sys.argv
    board = None
    if not sim:
        import lyra_host as H
        board = H.Board(PORT)
    cgra = CGRA(rows=2, cols=2, grid=[PECluster(0, 1, 1, 0)] * 4, board=board)
    x = test_signal()
    outputs, ok = {}, True
    for name in OUTPUT:
        r = cgra.run(four_kernels, x, backend="sim" if sim else "both", show=name)
        lag = lag_of(r.outputs, reference(name, x))
        good = lag is not None and r.done and not r.flag and not r.timeout
        ok &= good
        print(f"{name:7s} PE{OUTPUT[name]:<3d} {r.cycles} cycles  " +
              (f"matches Python, {lag} cycles late" if good else "FAIL"))
        outputs[name] = r.outputs[lag or 0:][:len(x)]
    print("ALL PASS" if ok else "SOMETHING FAILED")

    title = "Lyra 4x4: four kernels, one input" + (" (model)" if sim else " (FPGA)")
    write_svg("lyra_kernels.svg", title, x, outputs)
    print("plot written to lyra_kernels.svg")


if __name__ == "__main__":
    main()