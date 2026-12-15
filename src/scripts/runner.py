# run a Kernel through the golden model and check it against its functional reference

import argparse
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from golden import AluConfig, ArrayLoc, ArrayModelRef, ArrayType, MacConfig
from kernels import Kernel, default_kernels


@dataclass
class Result:
    kernel: str
    samples: List[int]
    outputs: List[int]                 # out_loc register after each step
    expected: List[int]                # functional reference
    trace: List[ArrayType[int]]        # every PE's register after each step
    cycles: int                        # steps the model ran (= the "hardware counter" to compare)
    ok: bool
    first_mismatch: Optional[int]      # step index of the first difference, if any


def _fits(v: int, bits: int) -> bool:
    return -(1 << (bits - 1)) <= v < (1 << (bits - 1))


def check_inputs(k: Kernel, samples: List[int]) -> None:
    """Samples and constants are in_w-bit signed values on the chip (the pins and the config)."""
    for t, x in enumerate(samples):
        if not _fits(x, k.p.in_w):
            raise ValueError(f"sample {x} at step {t} does not fit in {k.p.in_w} signed bits")
    for loc, cfg in k.cfgs.items():
        if not _fits(cfg.const, k.p.in_w):
            raise ValueError(f"const {cfg.const} at PE{loc} does not fit in {k.p.in_w} signed bits")
        if isinstance(cfg, MacConfig) and not 0 <= cfg.shift < (1 << k.p.shift_w):
            raise ValueError(f"shift {cfg.shift} at PE{loc} does not fit in {k.p.shift_w} bits")


def run_kernel(k: Kernel, samples: List[int]) -> Result:
    check_inputs(k, samples)
    model = ArrayModelRef(k.p)
    model.load_cfg(k.cfgs)
    trace = model.run(samples)
    outputs = [step[k.out_loc] for step in trace]
    expected = k.reference(samples)
    bad = next((i for i, (o, e) in enumerate(zip(outputs, expected)) if o != e), None)
    ok = bad is None and len(outputs) == len(expected)
    return Result(k.name, list(samples), outputs, expected, trace, model.cycle, ok, bad)


def check(k: Kernel, samples: List[int]) -> Result:
    """run_kernel, but raise with a readable message on any mismatch."""
    res = run_kernel(k, samples)
    if not res.ok:
        i = res.first_mismatch
        raise AssertionError(
            f"{k.name}: first mismatch at step {i}: model={res.outputs[i] if i is not None else '?'} "
            f"reference={res.expected[i] if i is not None else '?'}\n"
            f"  samples  {res.samples}\n  model    {res.outputs}\n  expected {res.expected}")
    if res.cycles != len(samples):
        raise AssertionError(f"{k.name}: ran {res.cycles} cycles for {len(samples)} samples")
    return res


def show_trace(k: Kernel, res: Result) -> str:
    """Print every PE's register per cycle. The output PE is marked with *."""
    locs = sorted(k.cfgs)
    head = "cycle |   x | " + " ".join(f"PE{l}{'*' if l == k.out_loc else ' '}".rjust(9) for l in locs)
    lines = [f"{k.name}: {k.note}", head, "-" * len(head)]
    for t, (x, step) in enumerate(zip(res.samples, res.trace)):
        lines.append(f"{t:5d} | {x:3d} | " + " ".join(f"{step[l]:9d}" for l in locs))
    return "\n".join(lines)


def cfg_to_json(cfg) -> dict:
    if isinstance(cfg, MacConfig):
        return {"kind": "mac", "sel_a": cfg.sel_a.name, "sel_b": cfg.sel_b.name, "sel_c": cfg.sel_c.name,
                "const": cfg.const, "shift": cfg.shift}
    assert isinstance(cfg, AluConfig)
    return {"kind": "alu", "op": cfg.op.name, "sel_a": cfg.sel_a.name, "sel_b": cfg.sel_b.name,
            "const": cfg.const}


def write_vector(k: Kernel, samples: List[int], path: Path) -> None:
    """One shared test vector: replayed later against cocotb, the FPGA, gate-level sim."""
    res = check(k, samples)
    vec = {
        "kernel": k.name,
        "params": vars(k.p),
        "config": {f"{r},{c}": cfg_to_json(cfg) for (r, c), cfg in sorted(k.cfgs.items())},
        "out_pe": list(k.out_loc),
        "samples": res.samples,
        "expected_out": res.expected,
        "expected_trace": [{f"{r},{c}": v for (r, c), v in sorted(step.items())} for step in res.trace],
        "expected_cycles": res.cycles,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(vec, indent=2))


def default_stimulus(k: Kernel, seed: int = 1, n: int = 16) -> List[int]:
    lo, hi = -(1 << (k.p.in_w - 1)), (1 << (k.p.in_w - 1)) - 1
    rng = random.Random(seed)
    return [rng.randint(lo, hi) for _ in range(n)]


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the golden model on the reference kernels")
    ap.add_argument("--trace", metavar="KERNEL", help="print the per-PE trace of one kernel")
    ap.add_argument("--vectors", metavar="DIR", help="write a JSON test vector per kernel into DIR")
    args = ap.parse_args()

    kernels = default_kernels()
    for name, k in kernels.items():
        samples = default_stimulus(k)
        res = check(k, samples)
        print(f"PASS  {name:22s} {res.cycles} cycles")
        if args.vectors:
            write_vector(k, samples, Path(args.vectors) / f"{name}.json")
    if args.trace:
        k = kernels[args.trace]
        print()
        print(show_trace(k, run_kernel(k, [64, 0, 0, 0, 0, 0] if args.trace.startswith(("fir", "delay")) else default_stimulus(k, n=8))))


if __name__ == "__main__":
    main()