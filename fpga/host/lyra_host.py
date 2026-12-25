#!/usr/bin/env python3
"""Host for the Lyra FPGA wrapper (UART). Run from the repo root.

    pip install pyserial
    python fpga/host/lyra_host.py --port COM5 ping
    python fpga/host/lyra_host.py --port COM5 --grid 1111 vectors      # replay src/scripts/vectors/*.json for this layout
    python fpga/host/lyra_host.py --port COM5 --grid 1111 selftest -n 200
    python fpga/host/lyra_host.py --port COM5 --grid 1111 jitter  -n 100
    python fpga/host/lyra_host.py --port COM5 --rows 4 --cols 4 selftest -n 200

--rows, --cols and --grid must equal what the bitstream was built with (grid: highest PE first, 1 = MAC; default all MAC). On WSL2 use usbipd to pass the USB port through,
or just run this on Windows (COMx). Results go to results/fpga/<command>.json.
"""
import argparse
import json
import random
import struct
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src" / "scripts"))
from chip import Chip, Pins, cycles_to_done, load_pins                                    # noqa: E402
from isa import (AluConfig, AluOp, End, LdCtx, MacConfig, Out, Params, Sel, Switch, Wait,  # noqa: E402
                 assemble, program_cycles)

P = Params(n_slots=2)
TAIL = 8            # must match the TAIL parameter in lyra_fpga_core


class Board:
    def __init__(self, port: str, baud: int = 1_000_000, slow: bool = False):
        import serial
        self.s = serial.Serial(port, baud, timeout=2)
        self.slow = slow
        self.s.reset_input_buffer()

    def _send(self, data: bytes) -> None:
        if not self.slow:
            self.s.write(data)
            return
        i = 0                                       # jitter mode: random chunk sizes and random pauses
        while i < len(data):
            n = random.randint(1, 7)
            self.s.write(data[i:i + n])
            self.s.flush()
            time.sleep(random.choice([0, 0, 0.001, 0.005, 0.02]))
            i += n

    def _read(self, n: int) -> bytes:
        b = self.s.read(n)
        if len(b) != n:
            raise TimeoutError(f"expected {n} bytes from the board, got {len(b)} (wrong port, baud, or bitstream not loaded?)")
        return b

    def ping(self) -> int:
        self.s.write(b"P")
        r = self._read(2)
        assert r[0] == 0x51, f"bad ping reply {r!r}"
        return r[1]

    def run(self, prog_bytes: bytes, samples: list[int], gap: int = 4, reset: bool = True) -> dict:
        assert 0 < len(prog_bytes) <= 256 and len(samples) <= 4000
        end = assemble([End()], P)
        if reset and prog_bytes != end:     # program memory survives reset: overwrite the old program so it cannot run first
            self.run(end, [], gap=0)
        hdr = struct.pack("<cHHBB", b"R", len(prog_bytes), len(samples), gap, 1 if reset else 0)
        self._send(hdr + prog_bytes + bytes(s & 0xFF for s in samples))
        if self._read(1) != b"K":
            raise RuntimeError("no 'K' reply")
        status, cycles, ncap = struct.unpack("<BHH", self._read(5))
        cap = list(self._read(ncap)) if ncap else []
        return {"done": bool(status & 1), "timeout": bool(status & 2), "flag": bool(status & 4), "cycles": cycles, "cap": cap}


# ---------------------------------------------------------------- helpers
def grid_list(grid: str) -> list[bool]:
    return [c == "1" for c in grid[::-1]]           # index = PE number


def cfg_of(d: dict):
    if d["kind"] == "mac":
        return MacConfig(Sel[d["sel_a"]], Sel[d["sel_b"]], Sel[d["sel_c"]], d["const"], d["shift"])
    return AluConfig(AluOp[d["op"]], Sel[d["sel_a"]], Sel[d["sel_b"]], d["const"])


def program_of(v: dict):
    cols = v["params"]["cols"]
    prog = [LdCtx(0, int(k.split(",")[0]) * cols + int(k.split(",")[1]), cfg_of(d)) for k, d in v["config"].items()]
    return prog + [Out(v["out_pe"][0] * cols + v["out_pe"][1]), End()]


def rand_cfg(rng, is_mac):
    sel = lambda: rng.choice(list(Sel))
    if is_mac:
        return MacConfig(sel(), sel(), sel(), rng.randint(-128, 127), rng.randint(0, 7))
    return AluConfig(rng.choice(list(AluOp)), sel(), sel(), rng.randint(-128, 127))


def rand_program(rng, gm):
    """Load every slot of every PE first (config memory is not reset, so a slot the program never loads holds leftovers from
    earlier runs), then a few random rewrites, an optional switch and wait, and an output."""
    prog = [LdCtx(s, pe, rand_cfg(rng, gm[pe])) for pe in range(P.n_pe) for s in range(P.n_slots)]
    for _ in range(rng.randint(0, 3)):
        pe = rng.randrange(P.n_pe)
        prog.append(LdCtx(rng.randrange(P.n_slots), pe, rand_cfg(rng, gm[pe])))
    if rng.random() < 0.5:
        prog.append(Switch([rng.randrange(P.n_slots) for _ in range(P.n_pe)]))
    if rng.random() < 0.5:
        prog.append(Wait(rng.choice([1, 2, 5, 20])))
    return prog + [Out(rng.randrange(P.n_pe)), End()]


def expected_outputs(gm, prog, samples, gap):
    """Model run with the same timing as the board: samples start (done + gap + 3) clocks after the last cfg_en clock."""
    pins = load_pins(assemble(prog, P))
    c = cycles_to_done(program_cycles(prog, P))
    chip = Chip(P, gm)
    chip.reset()
    stim = pins + [Pins(0)] * (c + gap + 2) + [Pins(s & 0xFF) for s in samples] + [Pins(0)] * TAIL
    start = len(pins) + c + gap + 2
    outs = chip.run(stim)
    return c, [o.uo_out for o in outs[start:]], outs[-1].flag


def save(name: str, obj: dict) -> None:
    out = REPO / "results" / "fpga"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.json").write_text(json.dumps({"date": time.strftime("%Y-%m-%dT%H:%M:%S"), **obj}, indent=2))
    print(f"results written to results/fpga/{name}.json")


# ---------------------------------------------------------------- commands
def cmd_ping(b: Board, a):
    print(f"board answered, wrapper version {b.ping()}")


def cmd_vectors(b: Board, a):
    folder = {(2, 2): "vectors", (2, 4): "vectors_2x4"}.get((P.rows, P.cols))
    if folder is None:
        print(f"no kernel vectors for a {P.rows}x{P.cols} array, use selftest")
        return
    files = sorted((REPO / "src" / "scripts" / folder).glob("*.json"))
    rows, lag_fit = [], None
    for f in files:
        v = json.loads(f.read_text())
        if "".join(str(x) for x in reversed(v["grid_mac"])) != a.grid:
            continue
        prog = program_of(v)
        r = b.run(assemble(prog, P), v["sample_bytes"])
        exp = v["expected_uo_out"]
        want = cycles_to_done(program_cycles(prog, P))
        _, _, model_flag = expected_outputs(grid_list(a.grid), prog, v["sample_bytes"], 4)
        fits = {lag for lag in range(6) if r["cap"] and all(r["cap"][n + lag] == e for n, e in enumerate(exp))}
        lag_fit = fits if lag_fit is None else lag_fit & fits
        rows.append({"vector": f.stem, "cycles": r["cycles"], "cycles_expected": want, "cycles_ok": r["cycles"] == want,
                     "lags_that_fit": sorted(fits), "flag": r["flag"], "flag_model": bool(model_flag),
                     "flag_ok": r["flag"] == bool(model_flag), "timeout": r["timeout"]})
        print(f"  {f.stem:28s} cycles {r['cycles']:3d} (expected {want:3d})  lags {sorted(fits)}  flag={r['flag']} (model {bool(model_flag)})")
    ok = bool(rows) and all(x["cycles_ok"] and x["flag_ok"] for x in rows) and bool(lag_fit) and len(lag_fit) == 1
    print(f"{len(rows)} vectors for layout {a.grid}; common lag {sorted(lag_fit or [])}; {'PASS' if ok else 'FAIL'}")
    save("vectors", {"grid": a.grid, "pass": ok, "common_lag": sorted(lag_fit or []), "vectors": rows})


def cmd_selftest(b: Board, a):
    rng, gm, bad, rows = random.Random(a.seed), grid_list(a.grid), 0, []
    for i in range(a.n):
        prog = rand_program(rng, gm)
        samples = [rng.randint(-128, 127) for _ in range(rng.choice([8, 16, 32, 64]))]
        gap = rng.choice([0, 1, 4, 9])
        r = b.run(assemble(prog, P), samples, gap=gap)
        c, exp, flag = expected_outputs(gm, prog, samples, gap)
        ok = r["done"] and r["cycles"] == c and r["cap"] == exp and r["flag"] == bool(flag)
        bad += not ok
        rows.append({"i": i, "cycles": r["cycles"], "expected": c, "outputs_ok": r["cap"] == exp, "flag_ok": r["flag"] == bool(flag), "ok": ok})
        if not ok:
            print(f"  run {i}: MISMATCH cycles {r['cycles']} vs {c}; outputs {'ok' if r['cap'] == exp else 'differ'}; flag {r['flag']} vs {bool(flag)}; {prog}")
    print(f"selftest: {a.n - bad}/{a.n} runs match the model (cycle count, every output byte, and the flag)")
    save("selftest", {"grid": a.grid, "seed": a.seed, "n": a.n, "failures": bad, "runs": rows})


def cmd_jitter(b: Board, a):
    """Same transaction again and again with random pauses between UART bytes and between runs. The wrapper buffers the
    whole transaction first, so the chip must see identical timing every time: same cycle count, same outputs."""
    rng, gm = random.Random(a.seed), grid_list(a.grid)
    prog = rand_program(rng, gm)
    samples = [rng.randint(-128, 127) for _ in range(32)]
    image = assemble(prog, P)
    base = b.run(image, samples)
    b.slow = True
    diffs = 0
    for _ in range(a.n):
        time.sleep(random.choice([0, 0.001, 0.01, 0.05]))
        r = b.run(image, samples)
        diffs += (r["cycles"], r["cap"]) != (base["cycles"], base["cap"])
    b.slow = False
    print(f"jitter: {a.n} runs with random UART pacing, {diffs} differed from the reference run (cycles {base['cycles']})")
    save("jitter", {"grid": a.grid, "n": a.n, "differences": diffs, "cycles": base["cycles"]})


def main():
    global P
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", required=True)
    ap.add_argument("--baud", type=int, default=1_000_000)
    ap.add_argument("--rows", type=int, default=2)
    ap.add_argument("--cols", type=int, default=2)
    ap.add_argument("--grid")
    ap.add_argument("-n", type=int, default=100)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("cmd", choices=["ping", "vectors", "selftest", "jitter"])
    a = ap.parse_args()
    P = Params(rows=a.rows, cols=a.cols, n_slots=2)
    a.grid = a.grid or "1" * P.n_pe
    if len(a.grid) != P.n_pe:
        ap.error(f"--grid needs {P.n_pe} bits for a {a.rows}x{a.cols} array")
    b = Board(a.port, a.baud)
    {"ping": cmd_ping, "vectors": cmd_vectors, "selftest": cmd_selftest, "jitter": cmd_jitter}[a.cmd](b, a)


if __name__ == "__main__":
    main()
