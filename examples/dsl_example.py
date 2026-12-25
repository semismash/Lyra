# Example Lyra kernel: python examples/dsl_example.py

# Cluster layout:
# [PE0  PE1]
# [PE2  PE3]

import sys
from pathlib import Path
REPO = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(REPO / "src" / "scripts"), str(REPO / "fpga" / "host")]
from lyra_dsl import CGRA, PECluster, AluConfig, AluOp, MacConfig, Sel

BACKEND = "both"    # "sim" (no board needed), "board" or "both"
PORT = "COM5"

def example_kernel(k, loops=16):
    alu_add = AluConfig(op=AluOp.ADD, sel_a=Sel.N, sel_b=Sel.SAMPLE, const=42)
    alu_or = AluConfig(op=AluOp.OR, sel_a=Sel.E, sel_b=Sel.SAMPLE, const=-1)
    mac = MacConfig(sel_a=Sel.W, sel_b=Sel.SAMPLE, sel_c=Sel.SELF, const=1, shift=3)
    # every PE starts on slot 0, so load the inactive slot first
    k.ldctx(alu_add, pe=2, slot=1)
    k.ldctx(mac, pe=3, slot=1)
    k.switch({2: 1, 3: 1})
    k.ldctx(alu_or, pe=2, slot=0)
    k.wait(6)
    for i in range(loops):  # unrolled when the program is built
        k.switch({2: 0 if i % 2 == 1 else 1})
    k.out(pe=3)

board = None
if BACKEND != "sim":
    import lyra_host as H
    board = H.Board(PORT)

# 1 = MAC. rows and cols count clusters; this matches the 0101101001011010 bitstream
cgra = CGRA(rows=2, cols=2, grid=[PECluster(0, 1, 1, 0)] * 4, board=board)
cgra.show(example_kernel, loops=16)
result = cgra.run(example_kernel, samples=[15] * 16, backend=BACKEND, loops=16)
print(result)
