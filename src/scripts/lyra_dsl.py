# Lyra DSL: PECluster, Program, CGRA and RunResult. User kernels go in their own file (see examples/dsl_example.py).

import sys
from dataclasses import dataclass
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from chip import Chip, Pins, cycles_to_done, load_pins
from isa import (AluConfig, AluOp, End, LdCtx, MacConfig, Out, Params, Sel, Switch, Wait,
                 assemble, cost, expand, program_cycles)

GAP, TAIL = 4, 8

class PECluster(tuple):
    def __new__(cls, *mac): return super().__new__(cls, mac)

@dataclass
class RunResult:
    outputs: list
    cycles: int
    done: bool
    flag: bool
    timeout: bool

class Program:
    def __init__(self, p, grid_mac):
        self.p, self.grid_mac = p, grid_mac
        self.instructions, self.active = [], [0] * p.n_pe

    def _check_pe(self, pe):
        if not 0 <= pe < self.p.n_pe:
            raise ValueError(f"PE{pe} does not exist (0..{self.p.n_pe - 1})")

    def _check_slot(self, slot):
        if not 0 <= slot < self.p.n_slots:
            raise ValueError(f"slot {slot} does not exist (0..{self.p.n_slots - 1})")

    def ldctx(self, cfg, pe, slot):
        self._check_pe(pe); self._check_slot(slot)
        if isinstance(cfg, MacConfig) != bool(self.grid_mac[pe]):
            raise ValueError(f"PE{pe} is {'a MAC' if self.grid_mac[pe] else 'an ALU'}, got {type(cfg).__name__}")
        if self.active[pe] == slot:
            raise ValueError(f"PE{pe} slot {slot} is active, load the other slot")
        self.instructions.append(LdCtx(slot, pe, cfg))

    def switch(self, changes):
        for pe, slot in changes.items():
            self._check_pe(pe); self._check_slot(slot)
            self.active[pe] = slot
        self.instructions.append(Switch(list(self.active)))

    def wait(self, n): self.instructions.append(Wait(n))

    def out(self, pe):
        self._check_pe(pe)
        self.instructions.append(Out(pe))

class CGRA:
    def __init__(self, rows, cols, grid, n_slots=2, board=None):
        self.params = p = Params(rows=2 * rows, cols=2 * cols, n_slots=n_slots)
        if len(grid) != rows * cols or any(len(c) != 4 for c in grid):
            raise ValueError("grid needs one PECluster of 4 entries per cluster")
        self.grid_mac = [False] * p.n_pe
        for cl, cluster in enumerate(grid):
            for i, mac in enumerate(cluster):
                self.grid_mac[p.from_addr(cl, i)] = bool(mac)
        self.board = board

    def build(self, kernel, **kwargs):
        k = Program(self.params, self.grid_mac)
        kernel(k, **kwargs)
        return k.instructions + [End()]

    def show(self, kernel, **kwargs):
        prog = self.build(kernel, **kwargs)
        for i in expand(prog, self.params):
            print(f"{cost(i, self.params):5d}  {i}")
        print(f"{len(assemble(prog, self.params))}/{self.params.mem_depth} bytes, "
              f"{program_cycles(prog, self.params)} cycles")

    def run(self, kernel, samples, backend="sim", **kwargs):
        if backend not in ("sim", "board", "both"):
            raise ValueError('backend must be "sim", "board" or "both"')
        if backend != "sim" and self.board is None:
            raise ValueError("no board connected")
        prog = self.build(kernel, **kwargs)
        image = assemble(prog, self.params)      # raises if over the memory size
        if backend == "sim":
            return self._sim(prog, image, samples)
        real = self._result(self.board.run(image, samples, gap=GAP))
        if backend == "both":
            sim = self._sim(prog, image, samples)
            if sim != real:
                raise RuntimeError(f"board and model differ:\n board {real}\n model {sim}")
        return real

    def _sim(self, prog, image, samples):
        chip = Chip(self.params, self.grid_mac)
        pins = load_pins(image)
        c = cycles_to_done(program_cycles(prog, self.params))
        lead = pins + [Pins(0)] * (c + GAP + 2)
        outs = chip.run(lead + [Pins(s & 0xFF) for s in samples] + [Pins(0)] * TAIL)
        return self._result({"cap": [o.uo_out for o in outs[len(lead):]], "cycles": c,
                             "done": bool(outs[-1].done), "flag": bool(outs[-1].flag), "timeout": False})

    @staticmethod
    def _result(r):
        signed = [b - 256 if b > 127 else b for b in r["cap"]]
        return RunResult(signed, r["cycles"], r["done"], r["flag"], r["timeout"])
