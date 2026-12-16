# run a Kernel through the golden model and check it against its functional reference

import argparse
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from golden import (AluConfig, ArrayLoc, ArrayModelRef, ArrayType, MacConfig, config_stream, narrow_out,
                    validate_cfg)
from kernels import Kernel, default_kernels


@dataclass
class Result:
    kernel: str
    samples: List[int]
    outputs: List[int]                 # out_loc register after each step (full data_w width)
    pins: List[int]                    # outputs saturated to out_w bits, signed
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
        validate_cfg(loc, cfg, k.p, lambda l: 0 <= l[0] < k.p.rows and 0 <= l[1] < k.p.cols)
    if not (0 <= k.out_loc[0] < k.p.rows and 0 <= k.out_loc[1] < k.p.cols):
        raise ValueError(f"out_loc {k.out_loc} is outside the array")


def run_kernel(k: Kernel, samples: List[int]) -> Result:
    check_inputs(k, samples)
    model = ArrayModelRef(k.p)
    model.load_cfg(k.cfgs)
    trace = model.run(samples)
    outputs = [step[k.out_loc] for step in trace]
    pins = [narrow_out(v, k.p) for v in outputs]
    expected = k.reference(samples)
    bad = next((i for i, (o, e) in enumerate(zip(outputs, expected)) if o != e), None)
    ok = bad is None and len(outputs) == len(expected)
    return Result(k.name, list(samples), outputs, pins, expected, trace, model.cycle, ok, bad)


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
    head = "cycle |   x | " + " ".join(f"PE{l}{'*' if l == k.out_loc else ' '}".rjust(9) for l in locs) + " | pins"
    lines = [f"{k.name}: {k.note}", head, "-" * len(head)]
    for t, (x, step) in enumerate(zip(res.samples, res.trace)):
        lines.append(f"{t:5d} | {x:3d} | " + " ".join(f"{step[l]:9d}" for l in locs) + f" | uo_out {res.pins[t]:4d}")
    return "\n".join(lines)


def cfg_to_json(cfg) -> dict:
    if isinstance(cfg, MacConfig):
        return {"kind": "mac", "sel_a": cfg.sel_a.name, "sel_b": cfg.sel_b.name, "sel_c": cfg.sel_c.name,
                "const": cfg.const, "shift": cfg.shift}
    assert isinstance(cfg, AluConfig)
    return {"kind": "alu", "op": cfg.op.name, "sel_a": cfg.sel_a.name, "sel_b": cfg.sel_b.name,
            "const": cfg.const}


FORMAT_VERSION = 2   # bump when the vector layout changes


def write_vector(k: Kernel, samples: List[int], path: Path) -> None:
    """One shared test vector: replayed later against cocotb, the FPGA, gate-level sim."""
    res = check(k, samples)
    run_len = len(samples)
    # the exact bits to drive on cfg_in (while cfg_en is high), in chain order, plus the build the RTL needs
    bits, grid_mac = config_stream(k.cfgs, k.out_loc, run_len, k.p)
    vec = {
        "format_version": FORMAT_VERSION,
        "kernel": k.name,
        "params": vars(k.p),
        "grid_mac": grid_mac,                          # bit r*C+c: 1 = MAC, 0 = ALU (RTL GRID_MAC must match)
        "config": {f"{r},{c}": cfg_to_json(cfg) for (r, c), cfg in sorted(k.cfgs.items())},
        "config_bits": "".join(map(str, bits)),        # irst char goes in first
        "config_len": len(bits),
        "run_len": run_len,                            # 256 is encoded as 0 in the stream
        "out_pe": list(k.out_loc),
        "samples": res.samples,
        "sample_bytes": [s & 0xFF for s in res.samples],           # ui_in values
        "expected_out": res.expected,                  # full data_w width, for the PE-register trace
        "expected_uo_out": [v & ((1 << k.p.out_w) - 1) for v in res.pins],   # uo_out pins, unsigned, saturated
        "expected_trace": [{f"{r},{c}": v for (r, c), v in sorted(step.items())} for step in res.trace],
        "expected_cycles": res.cycles,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(vec, indent=2))


def default_stimulus(k: Kernel, seed: int = 1, n: int = 16) -> List[int]:
    lo, hi = -(1 << (k.p.in_w - 1)), (1 << (k.p.in_w - 1)) - 1
    rng = random.Random(seed)
    return [rng.randint(lo, hi) for _ in range(n)]


# ------------------------------------------------------------------
# corner-heavy stimulus: the 8-bit extremes, +-1, 0 and the narrowing boundary values, then random
EDGE_STIMULUS = [-128, 127, -128, 127, 127, 127, 127, 127, 0, -1, 1, -128, -128, 64, -64, 16, 17, -17]


def edge_stimulus(k: Kernel, seed: int = 2, n: int = 32) -> List[int]:
    return (EDGE_STIMULUS + default_stimulus(k, seed, n))[:n]


def check_vectors(d: Path) -> int:
    """Sanity-check written vector files against their own metadata. Returns the number of problems."""
    from golden import Params, cfg_width, out_sel_width
    bad = 0
    for f in sorted(d.glob("*.json")):
        v = json.loads(f.read_text())
        p = Params(**v["params"])
        want = (sum(cfg_width(bool(m), p) for m in v["grid_mac"]) + out_sel_width(p) + 8)
        errs = []
        if v.get("format_version") != FORMAT_VERSION: errs.append("format_version")
        if v["config_len"] != want or len(v["config_bits"]) != want: errs.append("config length")
        if not len(v["samples"]) == v["expected_cycles"] == len(v["expected_uo_out"]) == len(v["expected_out"]): errs.append("lengths")
        if v["run_len"] != len(v["samples"]): errs.append("run_len")
        if [max(-128, min(127, x)) & 0xFF for x in v["expected_out"]] != v["expected_uo_out"]: errs.append("narrowing")
        print(f"{'ok  ' if not errs else 'BAD '} {f.name} {errs or ''}")
        bad += bool(errs)
    return bad
# ------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the golden model on the reference kernels")
    ap.add_argument("--trace", metavar="KERNEL", help="print the per-PE trace of one kernel")
    ap.add_argument("--vectors", metavar="DIR", help="write a JSON test vector per kernel into DIR")
    ap.add_argument("--check", metavar="DIR", help="sanity-check the vector files in DIR and exit")
    args = ap.parse_args()
    if args.check:
        raise SystemExit(1 if check_vectors(Path(args.check)) else 0)

    kernels = default_kernels()
    for name, k in kernels.items():
        samples = default_stimulus(k)
        res = check(k, samples)
        print(f"PASS  {name:22s} {res.cycles} cycles")
        if args.vectors:
            write_vector(k, samples, Path(args.vectors) / f"{name}.json")
            write_vector(k, edge_stimulus(k), Path(args.vectors) / f"{name}_edge.json")
    if args.trace:
        k = kernels[args.trace]
        print()
        print(show_trace(k, run_kernel(k, [64, 0, 0, 0, 0, 0] if args.trace.startswith(("fir", "delay")) else default_stimulus(k, n=8))))


if __name__ == "__main__":
    main()