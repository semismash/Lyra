# Shared by the demo_*.py files: PE helpers, running a kernel, checking it against plain Python, and plotting.
# Every demo takes --sim (model only, no board). Without it the board and the model must agree.
#
# 4x4 layout for the 0101101001011010 bitstream (A = ALU, M = MAC):
#   [ 0A  1M  2A  3M ]
#   [ 4M  5A  6M  7A ]
#   [ 8A  9M 10A 11M ]
#   [12M 13A 14M 15A ]

import sys
from pathlib import Path
REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src" / "scripts"), str(REPO / "fpga" / "host")]
from lyra_dsl import CGRA, PECluster, AluConfig, AluOp, MacConfig, Sel

PORT = "COM5"
SIM = "--sim" in sys.argv
# a path through all 16 PEs that alternates ALU, MAC, ALU, MAC, ...
SNAKE = [0, 1, 2, 3, 7, 6, 5, 4, 8, 9, 10, 11, 15, 14, 13, 12]


def is_mac(pe):
    return (pe // 4 + pe % 4) % 2 == 1


def toward(pe, src):                        # operand select that makes `pe` read its neighbour `src`
    return {-4: Sel.N, 1: Sel.E, 4: Sel.S, -1: Sel.W}[src - pe]


def alu(op, a, b=Sel.ZERO, const=0):
    return AluConfig(op=op, sel_a=a, sel_b=b, const=const)


def mac(a, c=Sel.ZERO, coeff=1, shift=0):   # (a * coeff >> shift) + c
    return MacConfig(sel_a=a, sel_b=Sel.CONST, sel_c=c, const=coeff, shift=shift)


def copy(pe, src):                          # one sample of delay, on either PE type
    s = Sel.SAMPLE if src is None else toward(pe, src)
    return mac(s) if is_mac(pe) else alu(AluOp.ADD, s)


def tap(pe, prev, coeff=1):                 # one FIR tap: coeff * sample + the running sum in `prev`
    c = Sel.ZERO if prev is None else toward(pe, prev)
    if is_mac(pe):
        return mac(Sel.SAMPLE, c=c, coeff=coeff)
    assert coeff == 1, "an ALU tap can only have coefficient 1"
    return alu(AluOp.ADD, Sel.SAMPLE, c)


def shift_right(pe, src, n):
    return alu(AluOp.SRA, toward(pe, src), Sel.CONST, const=n)


def load_and_out(k, configs, out):          # the usual kernel: fill slot 1, switch everything at once, pick an output
    for pe, cfg in configs.items():
        k.ldctx(cfg, pe=pe, slot=1)
    k.switch({pe: 1 for pe in configs})
    k.out(pe=out)


def connect():
    board = None
    if not SIM:
        import lyra_host as H
        board = H.Board(PORT)
    return CGRA(rows=2, cols=2, grid=[PECluster(0, 1, 1, 0)] * 4, board=board)


def run(cgra, name, kernel, x, expected, **kwargs):
    r = cgra.run(kernel, x, backend="sim" if SIM else "both", **kwargs)
    ref = [expected(x, n) for n in range(len(x))]
    lag = next((l for l in range(24) if r.outputs[l:l + len(x) - 24] == ref[:len(x) - 24]), None)
    good = lag is not None and r.done and not r.flag and not r.timeout
    print(f"{name:26s} {r.cycles:4d} cycles  " + (f"matches Python, {lag} cycles late" if good else "FAIL"))
    return r.outputs[lag or 0:][:len(x)]


def at(x, n):
    return x[n] if n >= 0 else 0


def plot(file, title, panels, width=1000, height=200):
    """panels = [(label, input, output), ...]; writes an SVG, no libraries needed."""
    values = [v for _, a, b in panels for v in a + b]
    lo, hi = min(values) - 5, max(values) + 5
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{40 + height * len(panels)}" '
           f'font-family="sans-serif" font-size="14"><rect width="100%" height="100%" fill="white"/>'
           f'<text x="50" y="25" font-size="18">{title}{" (model)" if SIM else " (FPGA)"}</text>']
    for k, (name, x, y) in enumerate(panels):
        top = 40 + k * height
        px = lambda i: 50 + i * (width - 70) / (len(x) - 1)
        py = lambda v: top + 24 + (hi - v) * (height - 34) / (hi - lo)
        for v in (-40, 0, 40):
            if lo < v < hi:
                out.append(f'<line x1="50" x2="{width - 20}" y1="{py(v):.1f}" y2="{py(v):.1f}" stroke="#ddd"/>'
                           f'<text x="42" y="{py(v) + 5:.1f}" text-anchor="end" fill="#666">{v}</text>')
        for data, color in ((x, "#bbb"), (y, "#1f6fb4")):
            pts = " ".join(f"{px(i):.1f},{py(v):.1f}" for i, v in enumerate(data))
            out.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1.8"/>')
        out.append(f'<text x="60" y="{top + 16}" fill="#1f6fb4">{name}</text>')
    Path(file).write_text("\n".join(out) + "</svg>\n")
    print("plot written to", file)
