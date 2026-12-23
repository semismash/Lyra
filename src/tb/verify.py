#!/usr/bin/env python3
"""Lyra verification driver: run one suite at a time, keep the raw results, compile them into a report.

    python src/tb/verify.py env                       tool versions, what is installed
    python src/tb/verify.py regress                   directed tests + a short random run, on 4 PE layouts       (about 20 s)
    python src/tb/verify.py ops                       every ALU op / MAC shift / neighbour link vs plain Python  (about 20 s)
    python src/tb/verify.py kernels                   kernel vectors (math-checked) replayed on the RTL          (about 5 s)
    python src/tb/verify.py random                    long random sweep vs the reference model, many seeds       (about 12 min)
    python src/tb/verify.py mutation                  inject 14 one-line bugs, see which the tests catch         (about 3-5 min)
    python src/tb/verify.py coverage                  Verilator line/toggle coverage of the RTL                  (about 1 min)
    python src/tb/verify.py funcov                    what the random generator exercises (ops, sources, opcodes)(seconds)
    python src/tb/verify.py report                    compile results/verification/*.json into docs/verification_results.md
    python src/tb/verify.py all [--quick]             everything above, in that order, then the report

Extended checks (run them with `extra`, or one by one; each writes its own JSON and `extra` also writes extra_summary.md):
    python src/tb/verify.py unit                      the reference model's own unit tests (scripts/test_chip.py)
    python src/tb/verify.py lint                      Verilator -Wall lint of the RTL (flops, FPGA and SRAM-model builds) + yosys latch check
    python src/tb/verify.py boundary                  full memory, pc wrap, over-long load, truncated instructions, reload alignment, run-pin pause
    python src/tb/verify.py alusweep                  every int8 operand pair on every ALU/MAC op (ops --full) + ALU on 16-bit operands
    python src/tb/verify.py monitors                  invariant monitors on the CU and memory during random and paused runs
    python src/tb/verify.py randinit                  random initial register values, three seeds
    python src/tb/verify.py macro                     the SRAM macro's functional model instead of the flop memory
    python src/tb/verify.py variants                  other builds: N_SLOTS 1 and 4, 1x2 .. 4x1 arrays, the scaled arrays (2x4, 4x2, 2x6, 4x4, N = 4, 512-byte memory), 32-bit data
    python src/tb/verify.py formal                    SymbiYosys on the CU (needs sby, yosys and a solver; skipped if missing)
    python src/tb/verify.py extra [--quick]           all of the above, cheap ones first, then a summary (--quick: smaller sets)

Options: --grid 1111 (repeatable, default: 1111 0000 0110 1010), --seeds 101,202,.. --n 2000 (random), --full (ops: every
constant), --only "text" (mutation: names containing text), --out DIR (raw results), --report FILE,
--variants r1c3,n4 (variants: only these), --formal-timeout SECONDS (per sby task, default 1800).
Raw results (JSON, one file per suite) go to results/verification/, so a suite can be re-run alone and the report rebuilt.
"""
import argparse
import datetime
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent
REPO = SRC.parent
RTL = SRC / "rtl"
SCRIPTS = SRC / "scripts"
TOP = "lyra_top"
DEF_ROWS, DEF_COLS = 2, 4                           # the default build of lyra.sv
DEF_N = DEF_ROWS * DEF_COLS
MAC, ALU = "1" * DEF_N, "0" * DEF_N                 # PE 0 last, 1 = MAC: all MAC, all ALU
MIX_A, MIX_B = ("10" * DEF_N)[:DEF_N], ("0110" * DEF_N)[:DEF_N]   # two mixed layouts
LAYOUTS = [MAC, ALU, MIX_B, MIX_A]
KERNEL_BUILD = {"defines": {"LYRA_ROWS": 2, "LYRA_COLS": 2}}      # the kernel vectors exist for the 2x2 array only
KERNEL_ENV = {"LYRA_ROWS": 2, "LYRA_COLS": 2}
DEFAULT_OUT = REPO / "results" / "verification"
DEFAULT_REPORT = REPO / "docs" / "verification_results.md"
DEFAULT_SEEDS = "101,202,303,404,505,606"


# ================================================================ environment and metadata
def sh(cmd, cwd=None) -> str:
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=60).stdout.strip()
    except Exception:
        return ""


def meta() -> dict:
    try:
        import cocotb
        cocotb_v = cocotb.__version__
    except Exception:
        cocotb_v = "not installed"
    verilator = (sh(["verilator", "--version"]) or "not found").splitlines()[0]
    return {
        "date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "commit": sh(["git", "rev-parse", "--short", "HEAD"], REPO) or "unknown",
        "dirty": bool(sh(["git", "status", "--porcelain", "--", "src"], REPO)),
        "verilator": verilator, "cocotb": cocotb_v, "python": platform.python_version(),
        "host": platform.platform(),
    }


# ================================================================ building and running cocotb tests
BUILT: dict = {}


def build(grid: str, tag: str = "", coverage: bool = False, rtl: Path | None = None, defines: dict | None = None,
          bargs: list | None = None, extra_sources: list | None = None, flops: bool = True):
    """Build lyra_top for one PE layout (cached by layout, tag and coverage). Returns (runner, build_dir): the runner object must
    be reused for the tests, because the build state lives on it. The extra arguments are for the extended checks: another RTL
    folder (a patched copy), more defines, more Verilator arguments, more source files (the SRAM model), and flops=False to
    use the SRAM macro instead of the flop memory. `tag` must be different for every different build."""
    from cocotb_tools.runner import get_runner
    key = (grid, tag, coverage)
    d = HERE / f"sim_build_{grid}{tag}"
    if key not in BUILT:
        base = rtl or RTL
        defs = {**({"LYRA_MEM_FLOPS": 1} if flops else {}), **(defines or {})}
        runner = get_runner("verilator")
        runner.build(
            sources=[base / "lyra.sv", *sorted((base / "core").glob("*.sv")), base / "top.sv", *(extra_sources or [])],
            hdl_toplevel=TOP,
            defines=defs,
            parameters={"GRID_MAC": int(grid, 2)},
            build_args=["-Wno-fatal", "-Wno-TIMESCALEMOD"] + (["--coverage"] if coverage else []) + list(bargs or []),
            timescale=("1ns", "1ps"), build_dir=d, always=True)
        BUILT[key] = (runner, d)
    return BUILT[key]


def parse_results(xml: Path) -> list[dict]:
    tests = []
    for tc in ET.parse(xml).getroot().iter("testcase"):
        status, detail = "pass", ""
        for tag, st in (("failure", "fail"), ("error", "fail"), ("skipped", "skip")):
            e = tc.find(tag)
            if e is not None:
                status, detail = st, (e.get("message") or e.text or "").strip()[:600]
                break
        tests.append({"name": tc.get("name"), "status": status, "detail": detail, "seconds": float(tc.get("time", 0))})
    return tests


def run_module(grid: str, module: str, env: dict | None = None, testcase: str | None = None, tag: str = "",
               coverage: bool = False, label: str = "", bld: dict | None = None, plusargs: list | None = None) -> dict:
    """Build (once per layout) and run one cocotb test module. Never raises: a failure to build or run is a record too."""
    rec = {"module": module, "grid": grid, "label": label, "env": {k: str(v) for k, v in (env or {}).items()},
           "tests": [], "error": None}
    t0 = time.time()
    try:
        runner, d = build(grid, tag, coverage, **(bld or {}))
        suffix = re.sub(r"[^A-Za-z0-9]+", "_", label)
        test_dir = d / f"run_{module}{'_' + testcase if testcase else ''}{suffix}"
        shutil.rmtree(test_dir, ignore_errors=True)
        test_dir.mkdir(parents=True)
        e = {"PYTHONPATH": os.pathsep.join([str(HERE), str(SCRIPTS), os.environ.get("PYTHONPATH", "")]),
             "LYRA_GRID_MAC": grid, **rec["env"]}
        xml = runner.test(hdl_toplevel=TOP, test_module=module, testcase=testcase, extra_env=e, plusargs=plusargs or [],
                          build_dir=d, test_dir=test_dir)
        rec["tests"] = parse_results(Path(xml))
        rec["test_dir"] = str(test_dir)
    except Exception as ex:                                   # build error, simulator crash, missing results.xml
        rec["error"] = f"{type(ex).__name__}: {str(ex)[:400]}"
    rec["seconds"] = round(time.time() - t0, 1)
    rec["passed"] = sum(t["status"] == "pass" for t in rec["tests"])
    rec["failed"] = sum(t["status"] == "fail" for t in rec["tests"]) + (1 if rec["error"] else 0)
    rec["skipped"] = sum(t["status"] == "skip" for t in rec["tests"])
    show(rec)
    return rec


def show(rec: dict) -> None:
    what = f"{rec['module']} {rec.get('label', '')}".strip()
    state = "ERROR " + rec["error"] if rec["error"] else ("PASS" if not rec["failed"] else "FAIL")
    print(f"  [{state}] layout {rec['grid']}  {what}: {rec['passed']} passed, {rec['failed']} failed, "
          f"{rec['skipped']} skipped ({rec['seconds']} s)", flush=True)
    for t in rec["tests"]:
        if t["status"] == "fail":
            print(f"      FAILED {t['name']}: {t['detail'].splitlines()[0] if t['detail'] else ''}", flush=True)


def save(out: Path, suite: str, runs: list, extra: dict | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{suite}.json").write_text(json.dumps({"suite": suite, "meta": meta(), "runs": runs, **(extra or {})}, indent=2))
    print(f"results written to {out / (suite + '.json')}")


# ================================================================ suites
def suite_regress(a) -> list:
    runs = [run_module(g, "test_lyra", {"LYRA_N": a.n or 200, **({"LYRA_SEED": a.seed} if a.seed is not None else {})})
            for g in a.grid]
    save(a.out, "regress", runs)
    return runs


def suite_ops(a) -> list:
    runs = [run_module(g, "test_ops", {"LYRA_OPS_FULL": int(a.full)}, label="(full)" if a.full else "") for g in a.grid]
    save(a.out, "ops", runs, {"full": a.full})
    return runs


def suite_kernels(a) -> list:
    vecdir = Path(os.environ.get("LYRA_VECTORS", SCRIPTS / "vectors"))
    present = set()
    for f in vecdir.glob("*.json"):
        present.add("".join(str(b) for b in reversed(json.loads(f.read_text())["grid_mac"])))
    grids = sorted(present) if not a.grid_given else [g for g in a.grid if g in present]
    runs = []
    a.out.mkdir(parents=True, exist_ok=True)
    for g in grids:
        rep = a.out / f"kernels_{g}_detail.json"
        rep.unlink(missing_ok=True)
        rec = run_module(g, "test_kernels", {"LYRA_KERNEL_REPORT": rep, **KERNEL_ENV}, tag="_k22", bld=KERNEL_BUILD)
        if rep.exists():
            rec["detail"] = json.loads(rep.read_text())
            rep.unlink()
        runs.append(rec)
    save(a.out, "kernels", runs)
    return runs


def suite_random(a) -> list:
    runs = []
    for g in a.grid:
        for s in a.seeds.split(","):
            runs.append(run_module(g, "test_lyra", {"LYRA_SEED": int(s), "LYRA_N": a.n or 2000}, "test_random",
                                   label=f"seed {s}, n={a.n or 2000}"))
    save(a.out, "random", runs, {"seeds": a.seeds, "n": a.n or 2000})
    return runs


# (name, file under rtl/, old text, new text, layouts to run)
MUTANTS = [
    ("alu MIN uses >",             "core/alu.sv",     "(a < b) ? a : b",                           "(a > b) ? a : b",                           [ALU]),
    ("alu SRA is logical",         "core/alu.sv",     "a >>> b[SRA_W-1:0]",                        "a >> b[SRA_W-1:0]",                         [ALU]),
    ("alu saturation swapped",     "core/alu.sv",     "sum[DATA_W] ? DATA_MIN : DATA_MAX",         "sum[DATA_W] ? DATA_MAX : DATA_MIN",         [ALU]),
    ("alu W operand reads E",      "core/alu.sv",     "SRC_W: a = w_in;",                          "SRC_W: a = e_in;",                          [ALU]),
    ("mac shift is logical",       "core/mac.sv",     "prod >>> cfg.shift_v",                      "prod >> cfg.shift_v",                       [MAC]),
    ("mac operand clamp off by one", "core/mac.sv",   "else if (a[DATA_W-1] && !(&a[DATA_W-2 : IN_W-1]))", "else if (a[DATA_W-1] && !(&a[DATA_W-3 : IN_W-1]))", [MAC]),
    ("mac acc saturation swapped", "core/mac.sv",     "sum[DATA_W] ? DATA_MIN : DATA_MAX",         "sum[DATA_W] ? DATA_MAX : DATA_MIN",         [MAC]),
    ("cluster N link mirrored",    "core/cluster.sv", "assign n_wire = pe_out[r-1][c];",           "assign n_wire = pe_out[r-1][C-1-c];",       [MAC]),
    ("cu wait one cycle short",    "core/cu.sv",      "(wait_buf <= WAIT_W'(1))",                  "(wait_buf <= WAIT_W'(0))",                  [MAC]),
    ("cu wait 1 is a nop",         "core/cu.sv",      "(wait_val != '0);",                         "(wait_val > WAIT_W'(1));",                  [MAC]),
    ("cu reserved opcode: no done", "core/cu.sv",     "if ((exec && opcode == OPC_END) || exec_rsvd) done_q", "if ((exec && opcode == OPC_END)) done_q", [MAC]),
    ("cu no flag on active-slot write", "core/cu.sv", "exec_rsvd || ovf || active_slot_write || cl_err)", "exec_rsvd || ovf || cl_err)",                [MAC]),   # [scaled] cl_err
    ("cu no flag on buffer overflow", "core/cu.sv",   "exec_rsvd || ovf || active_slot_write || cl_err)", "exec_rsvd || active_slot_write || cl_err)",    [MAC]),   # [scaled] cl_err
    ("cu ignores run pin",         "core/cu.sv",      "assign pc_en     = run && !done_q",         "assign pc_en     = !done_q",                [MAC]),
]


def suite_mutation(a) -> list:
    """Each mutant: copy src/ to a temp dir, change one line, run regress+ops+kernels there (same driver), see if any test
    fails. SURVIVED = the tests did not notice. ERROR = the mutated RTL did not build (not counted as caught)."""
    rows = []
    for name, f, old, new, grids in MUTANTS:
        if a.only and a.only.lower() not in name.lower():
            continue
        tmp = Path(tempfile.mkdtemp(prefix="lyra_mut_"))
        try:
            shutil.copytree(SRC, tmp / "src", ignore=shutil.ignore_patterns("sim_build_*", "__pycache__", "*.pyc"))
            path = tmp / "src" / "rtl" / f
            text = path.read_text()
            if text.count(old) != 1:
                rows.append({"name": name, "file": f, "layouts": grids, "result": "SKIPPED",
                             "why": f"pattern found {text.count(old)}x, expected once"})
                print(f"  {name:34s} SKIPPED (pattern found {text.count(old)}x)", flush=True)
                continue
            path.write_text(text.replace(old, new))
            killers, errors, total = [], [], 0
            for g in grids:
                out = tmp / "out"
                shutil.rmtree(out, ignore_errors=True)
                p = subprocess.run([sys.executable, str(tmp / "src" / "tb" / "verify.py"), "regress", "ops", "kernels",
                                    "--grid", g, "--seed", "7", "--n", "300", "--out", str(out)],
                                   capture_output=True, text=True)
                for js in out.glob("*.json"):
                    for r in json.loads(js.read_text())["runs"]:
                        total += len(r["tests"])
                        if r["error"]:
                            errors.append(f"{g} {r['module']}: {r['error'][:120]}")
                        killers += [f"{g}:{r['module']}.{t['name']}" for t in r["tests"] if t["status"] == "fail"]
                if not list(out.glob("*.json")):
                    errors.append(f"{g}: driver produced no results ({p.stderr.strip()[-160:]})")
            result = "ERROR" if errors and not killers else ("KILLED" if killers else "SURVIVED")
            rows.append({"name": name, "file": f, "layouts": grids, "result": result, "killed_by": killers[:6],
                         "errors": errors[:3], "tests_run": total})
            print(f"  {name:34s} {result}" + (f"  by {killers[0]}" if killers else "") + (f"  ({errors[0]})" if errors else ""), flush=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    save(a.out, "mutation", [], {"mutants": rows})
    return rows


def suite_coverage(a) -> list:
    """Structural coverage from Verilator (--coverage: line + toggle) over regress+ops+kernels, per layout."""
    runs, summary = [], []
    for g in a.grid:
        tag, dats = "_cov", []
        for module, env in (("test_lyra", {"LYRA_N": a.n or 200}), ("test_ops", {}), ("test_kernels", {})):
            rec = run_module(g, module, env, tag=tag, coverage=True, label="(coverage)")
            runs.append(rec)
            if rec.get("test_dir"):
                dats += [str(p) for p in Path(rec["test_dir"]).glob("coverage*.dat")]
        dats = sorted(set(dats))
        ann = a.out / f"coverage_annotated_{g}"
        shutil.rmtree(ann, ignore_errors=True)
        row = {"grid": g, "dat_files": len(dats), "total": None, "files": {}}
        if dats:
            p = subprocess.run(["verilator_coverage", "--annotate", str(ann), "--annotate-min", "1", *dats],
                               capture_output=True, text=True)
            m = re.search(r"Total coverage \((\d+)/(\d+)\)\s+([\d.]+)%", p.stdout + p.stderr)
            if m:
                row["total"] = {"hit": int(m[1]), "points": int(m[2]), "percent": float(m[3])}
            for f in sorted(ann.glob("*.sv")) if ann.exists() else []:
                miss = [l for l in f.read_text().splitlines() if l.startswith("%")]
                row["files"][f.name] = {"uncovered_points": len(miss)}
            row["note"] = "" if m else (p.stdout + p.stderr).strip()[-200:]
        else:
            row["note"] = "no coverage*.dat files found"
        summary.append(row)
        t = row["total"]
        print(f"  layout {g}: " + (f"{t['hit']}/{t['points']} points ({t['percent']}%)" if t else row["note"]), flush=True)
    save(a.out, "coverage", runs, {"summary": summary})
    return summary


def tally_program(prog, cnt) -> None:
    from isa import LdCtx, MacConfig, Reserved, Switch, Wait
    for i in prog:
        cnt["instruction"][type(i).__name__] += 1
        if isinstance(i, LdCtx):
            cnt["ldctx_slot"][i.slot] += 1
            cnt["ldctx_pe"][i.pe] += 1
            c = i.cfg
            cnt["sel_a"][c.sel_a.name] += 1
            cnt["sel_b"][c.sel_b.name] += 1
            if isinstance(c, MacConfig):
                cnt["mac_shift"][c.shift] += 1
                cnt["sel_c"][c.sel_c.name] += 1
            else:
                cnt["alu_op"][c.op.name] += 1
        elif isinstance(i, Switch):
            cnt["switch_vector"][tuple(i.vector)] += 1
        elif isinstance(i, Wait):
            cnt["wait"][i.n] += 1
        elif isinstance(i, Reserved):
            cnt["reserved_opcode"][i.opcode] += 1


def suite_funcov(a) -> dict:
    """What the random generator actually produces: counts of every instruction, ALU op, MAC shift, operand source, slot,
    switch vector and wait value over the same seeds as the random sweep. A zero in the table is something the random tests
    never exercise (the directed tests may)."""
    sys.path.insert(0, str(HERE))
    sys.path.insert(0, str(SCRIPTS))
    import itertools
    import random
    from collections import Counter
    from isa import AluOp, LdCtx, MacConfig, Reserved, Sel, Switch, Wait
    import test_lyra as T
    cnt = {k: Counter() for k in ("instruction", "alu_op", "mac_shift", "sel_a", "sel_b", "sel_c", "ldctx_slot", "ldctx_pe",
                                  "switch_vector", "wait", "reserved_opcode")}
    import importlib
    for g in a.grid:                                    # the generator picks ALU/MAC configs per PE from the layout
        os.environ["LYRA_GRID_MAC"] = g
        T = importlib.reload(T)
        for s in a.seeds.split(","):
            rng = random.Random(int(s))
            for _ in range(a.n or 2000):
                tally_program(T.rand_program(rng), cnt)
    expected = {"instruction": ["End", "Wait", "LdCtx", "Switch", "Out", "Reserved"], "alu_op": [o.name for o in AluOp],
                "mac_shift": list(range(8)), "sel_a": [s.name for s in Sel], "sel_b": [s.name for s in Sel],
                "sel_c": [s.name for s in Sel], "ldctx_slot": list(range(T.P.n_slots)), "ldctx_pe": list(range(T.P.n_pe)),
                "reserved_opcode": [5, 6, 7],
                "switch_vector": [tuple(v) for v in itertools.product(range(T.P.n_slots), repeat=T.P.n_pe)]}
    table = {}
    for k, c in cnt.items():
        zero = [str(x) for x in expected.get(k, []) if c[x] == 0]
        table[k] = {"distinct": len(c), "total": sum(c.values()), "never_exercised": zero,
                    "counts": {str(x): n for x, n in sorted(c.items(), key=lambda kv: str(kv[0]))} if k != "switch_vector" else {}}
        print(f"  {k:16s} {len(c):4d} distinct, {sum(c.values()):7d} total" + (f", never: {', '.join(zero)}" if zero else ""))
    save(a.out, "funcov", [], {"programs_generated": a.n or 2000, "seeds": a.seeds, "table": table})
    return table


# ================================================================ extended checks
EXTRA_ORDER = ["unit", "lint", "boundary", "alusweep", "monitors", "randinit", "macro", "variants", "formal"]
EXTRA_WHAT = {
    "unit": "the reference model's own unit tests (scripts/test_chip.py)",
    "lint": "Verilator -Wall lint of three RTL builds, yosys latch / loop check",
    "boundary": "full memory, pc wrap, over-long load, truncated instruction, back-to-back waits, reload alignment; run-pin pause",
    "alusweep": "every int8 operand pair on every ALU and MAC op; ALU ops on 16-bit operands",
    "monitors": "CU / memory invariants checked every clock during random and paused runs",
    "randinit": "random initial register values (3 seeds), RTL vs model",
    "macro": "the SRAM macro's functional model in place of the flop memory",
    "variants": "other builds: N_SLOTS 1 and 4, arrays 1x1 .. 4x1 and the scaled arrays (2x4 .. 4x4, clusters), 32-bit data",
    "formal": "SymbiYosys on the CU (bounded proofs and cover)",
}


def mixed_layout(n: int) -> str:
    return ("10" * n)[:n]


def suite_unit(a) -> list:
    """The reference model's unittest suite (scripts/test_chip.py)."""
    t0 = time.time()
    p = subprocess.run([sys.executable, "-m", "unittest", "test_chip"], cwd=SCRIPTS, capture_output=True, text=True)
    text = p.stdout + p.stderr
    m = re.search(r"Ran (\d+) tests?", text)
    ran = int(m[1]) if m else 0
    status = "PASS" if p.returncode == 0 and ran else "FAIL"
    chk = {"name": "test_chip.py", "status": status, "detail": f"{ran} tests" if status == "PASS" else text.strip()[-400:],
           "seconds": round(time.time() - t0, 1)}
    print(f"  [{status}] test_chip.py: {chk['detail'][:100]} ({chk['seconds']} s)")
    save(a.out, "unit", [], {"checks": [chk]})
    return [chk]


LINT_ATTENTION = {"LATCH", "MULTIDRIVEN", "UNOPTFLAT", "COMBDLY", "CASEOVERLAP", "CASEINCOMPLETE", "SELRANGE", "WIDTHEXPAND"}


def verilator_lint(name: str, defines: list, extra: list = (), flags: list = ()) -> dict:
    files = [RTL / "lyra.sv", *sorted((RTL / "core").glob("*.sv")), RTL / "top.sv", *extra]
    cmd = ["verilator", "--lint-only", "-Wall", "-Wno-DECLFILENAME", "-Wno-EOFNEWLINE", "--top-module", TOP, *flags,
           *[f"-D{d}" for d in defines], *map(str, files)]
    t0 = time.time()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except Exception as ex:
        return {"name": f"verilator lint, {name}", "status": "ERROR", "detail": str(ex)[:200], "seconds": 0}
    text = p.stdout + p.stderr
    warns = Counter(re.findall(r"%Warning-(\w+)", text))
    errs = re.findall(r"%Error[^\n]*", text)
    attention = {k: v for k, v in warns.items() if k in LINT_ATTENTION}
    status = "FAIL" if errs and any("Exiting due to" not in e for e in errs) else ("ATTENTION" if attention else "PASS")
    detail = f"{sum(warns.values())} warnings" + (f" ({', '.join(f'{k} {v}' for k, v in sorted(warns.items()))})" if warns else "")
    if attention:
        detail += f"; look at: {', '.join(attention)}"
    if status == "FAIL":
        detail = "; ".join(e for e in errs if "Exiting due to" not in e)[:300]
    return {"name": f"verilator lint, {name}", "status": status, "detail": detail, "warnings": dict(warns),
            "seconds": round(time.time() - t0, 1), "log": text[-3000:]}


def yosys_check() -> dict:
    y = shutil.which("yosys")
    name = "yosys: no latches, no combinational loops"
    if not y:
        return {"name": name, "status": "SKIPPED", "detail": "yosys not found (install it, e.g. from the OSS CAD Suite)", "seconds": 0}
    files = " ".join(map(str, [RTL / "lyra.sv", *sorted((RTL / "core").glob("*.sv")), RTL / "top.sv"]))
    body = ("hierarchy -check -top lyra_top; proc; opt_clean; "
            "select -assert-none t:$dlatch t:$adlatch t:$dlatchsr t:$sr; check -assert; stat")
    attempts = [("slang frontend", f"read_slang -j 1 --top lyra_top -D LYRA_MEM_FLOPS {files}; {body}", [y, "-q"]),
                ("slang plugin", f"read_slang -j 1 --top lyra_top -D LYRA_MEM_FLOPS {files}; {body}", [y, "-q", "-m", "slang"]),
                ("read_verilog -sv", f"read_verilog -sv -D LYRA_MEM_FLOPS {files}; {body}", [y, "-q"])]
    notes = []
    t0 = time.time()
    for label, script, base in attempts:
        try:
            p = subprocess.run([*base, "-p", script], capture_output=True, text=True, timeout=600)
        except Exception as ex:
            notes.append(f"{label}: {str(ex)[:120]}")
            continue
        if p.returncode == 0:
            return {"name": name, "status": "PASS", "detail": f"read with {label}", "seconds": round(time.time() - t0, 1)}
        notes.append(f"{label}: {(p.stdout + p.stderr).strip().splitlines()[-1][:200] if (p.stdout + p.stderr).strip() else 'failed'}")
    return {"name": name, "status": "FAIL", "detail": " | ".join(notes), "seconds": round(time.time() - t0, 1)}


def suite_lint(a) -> list:
    macro = [RTL / "macro" / "RM_IHPSG13_1P_core_behavioral_bm_bist.v", RTL / "macro" / "RM_IHPSG13_1P_256x8_c3_bm_bist.v"]
    checks = [verilator_lint("flop memory", ["LYRA_MEM_FLOPS"]),
              verilator_lint("FPGA build (32-bit data)", ["LYRA_FPGA"]),
              verilator_lint("SRAM macro model", ["FUNCTIONAL"], macro, ["--no-timing", "-Wno-fatal"]),
              # [scaled] the larger arrays (clusters, CLUSTER instruction, streamed SWITCH, 512-byte memory)
              verilator_lint("scaled 2x4", ["LYRA_MEM_FLOPS", "LYRA_ROWS=2", "LYRA_COLS=4"]),
              verilator_lint("scaled 4x4, N=4, 512 bytes", ["LYRA_MEM_FLOPS", "LYRA_ROWS=4", "LYRA_COLS=4", "LYRA_NSLOTS=4", "LYRA_MEM_AW=9"]),
              verilator_lint("scaled 4x4, N=4, 512 bytes, FPGA", ["LYRA_FPGA", "LYRA_ROWS=4", "LYRA_COLS=4", "LYRA_NSLOTS=4", "LYRA_MEM_AW=9"]),
              yosys_check()]
    for c in checks:
        print(f"  [{c['status']}] {c['name']}: {c['detail'][:140]}")
    save(a.out, "lint", [], {"checks": checks})
    return checks


def suite_boundary(a) -> list:
    runs = []
    for g in a.grid:
        runs.append(run_module(g, "test_boundary", {"LYRA_PAUSE_N": 12 if a.quick else 40}))
    save(a.out, "boundary", runs)
    return runs


def suite_alusweep(a) -> list:
    runs = []
    if not a.quick:
        for g in (ALU, MAC):
            runs.append(run_module(g, "test_ops", {"LYRA_OPS_FULL": 1}, label="(full: every constant)"))
    for g in (ALU, MIX_B):
        runs.append(run_module(g, "test_wide", {"LYRA_WIDE_SET": "quick" if a.quick else "full"}))
    save(a.out, "alusweep", runs)
    return runs


def suite_monitors(a) -> list:
    runs = []
    a.out.mkdir(parents=True, exist_ok=True)
    for g in (MAC, MIX_B):
        rep = a.out / f"monitors_{g}_detail.json"
        rec = run_module(g, "test_monitors", {"LYRA_N": a.n or (40 if a.quick else 150), "LYRA_MON_REPORT": rep},
                         tag="_mon", bld={"bargs": ["--public-flat-rw"]})
        rec["detail"] = {}
        for part in ("random", "paused"):
            f = Path(f"{rep}.{part}.json")
            if f.exists():
                rec["detail"][part] = json.loads(f.read_text())
                f.unlink()
        runs.append(rec)
    save(a.out, "monitors", runs)
    return runs


def suite_randinit(a) -> list:
    runs = []
    for g in (MAC, MIX_B):
        for s in (1, 2, 3):
            runs.append(run_module(g, "test_lyra", {"LYRA_RANDINIT": 1, "LYRA_N": a.n or (30 if a.quick else 100), "LYRA_SEED": 1000 + s},
                                   tag="_rand", bld={"bargs": ["--x-initial", "unique", "--x-assign", "unique"]},
                                   plusargs=["+verilator+rand+reset+2", f"+verilator+seed+{s}"], label=f"random init {s}"))
    save(a.out, "randinit", runs)
    return runs


def suite_macro(a) -> list:
    """The vendor's functional SRAM model instead of the flop memory. The model has `#0` and delays, so it needs --timing; some
    compilers also need -fcoroutines for that, others reject the flag, so both are tried."""
    macro = [RTL / "macro" / "RM_IHPSG13_1P_core_behavioral_bm_bist.v", RTL / "macro" / "RM_IHPSG13_1P_256x8_c3_bm_bist.v"]
    runs = []
    for tag, bargs in (("_macro", ["--timing", "-CFLAGS", "-fcoroutines"]), ("_macro2", ["--timing"])):
        bld = {"flops": False, "defines": {"FUNCTIONAL": 1}, "extra_sources": macro, "bargs": bargs}
        first = run_module(MAC, "test_lyra", {"LYRA_N": a.n or (30 if a.quick else 100)}, tag=tag, bld=bld, label="(SRAM model)")
        if first["error"] and "Command failed" in first["error"] and tag == "_macro":
            continue                                    # the build failed: try the next flag set
        kbld = {**bld, "defines": {**bld["defines"], **KERNEL_BUILD["defines"]}}
        runs = [first, run_module("1111", "test_kernels", KERNEL_ENV, tag=tag + "_k22", bld=kbld, label="(SRAM model, 2x2)")]
        break
    else:
        runs = [first]
    save(a.out, "macro", runs)
    return runs


# (name, rows, cols, n_slots, data_w, mem_aw): builds that the main suites never make. Up to 4 PEs the array is a single cluster of
# any shape; the "s..." builds are the scaled arrays (more than 4 PEs: 2x2 clusters, the CLUSTER instruction, a streamed SWITCH).
# [scaled] every build now comes from the -DLYRA_ROWS / COLS / NSLOTS / MEM_AW overrides, not from a patched copy of lyra.sv
VARIANTS = [
    ("n1", 2, 2, 1, 16, 8), ("n4", 2, 2, 4, 16, 8), ("w32", 2, 2, 2, 32, 8),
    ("r1c4", 1, 4, 2, 16, 8), ("r4c1", 4, 1, 2, 16, 8), ("r1c3", 1, 3, 2, 16, 8), ("r3c1", 3, 1, 2, 16, 8),
    ("r1c2", 1, 2, 2, 16, 8), ("r2c1", 2, 1, 2, 16, 8), ("r1c1", 1, 1, 2, 16, 8),
    ("n4_r1c3", 1, 3, 4, 16, 8), ("n4_r1c2", 1, 2, 4, 16, 8),
    ("s2x4", 2, 4, 2, 16, 8), ("s4x2", 4, 2, 2, 16, 8), ("s2x4n4", 2, 4, 4, 16, 8), ("s2x6", 2, 6, 2, 16, 8),
    ("s4x4", 4, 4, 2, 16, 8), ("s4x4n4", 4, 4, 4, 16, 9), ("s4x4w32", 4, 4, 4, 32, 9),
]


def suite_variants(a) -> list:
    """Each variant is a build with the array size, slot count, memory size and data width overridden through defines
    (-DLYRA_ROWS ... -DLYRA_MEM_AW, 32-bit data through -DLYRA_FPGA); it runs the directed and random tests, the cluster tests,
    the ops tests and the kernel replay (which skips itself where no vector fits)."""
    only = set(a.variants.split(",")) if a.variants else None
    runs = []
    for name, rows, cols, ns, dw, aw in VARIANTS:
        if only and name not in only:
            continue
        n = rows * cols
        layouts = list(dict.fromkeys(["1" * n, mixed_layout(n)] if a.quick else ["1" * n, "0" * n, mixed_layout(n)]))
        env = {"LYRA_ROWS": rows, "LYRA_COLS": cols, "LYRA_NSLOTS": ns, "LYRA_DATAW": dw, "LYRA_MEMAW": aw}
        defs = {"LYRA_ROWS": rows, "LYRA_COLS": cols, "LYRA_NSLOTS": ns, "LYRA_MEM_AW": aw, **({"LYRA_FPGA": 1} if dw == 32 else {})}
        bld = {"defines": defs}
        scaled = n > 4
        for g in layouts:
            tag = f"_var_{name}"
            runs.append(run_module(g, "test_lyra", {**env, "LYRA_N": a.n or (25 if a.quick else 60)}, tag=tag, bld=bld,
                                   label=f"{name} {rows}x{cols} N={ns} {dw}-bit"))
            if scaled:
                runs.append(run_module(g, "test_cluster", {**env, "LYRA_N": a.n or (25 if a.quick else 60)}, tag=tag, bld=bld,
                                       label=f"{name}"))
            if not a.quick and g == mixed_layout(n):          # the heavier modules once per variant, on the mixed layout
                runs.append(run_module(g, "test_ops", env, tag=tag, bld=bld, label=f"{name}"))
                if scaled:
                    runs.append(run_module(g, "test_boundary", env, tag=tag, bld=bld, label=f"{name}"))
                    runs.append(run_module(g, "test_monitors", {**env, "LYRA_N": a.n or 60}, tag=tag, bld=bld, label=f"{name}"))
                if (rows, cols) == (2, 2) and ns == 2 and dw == 16:      # the kernel vectors exist for the shipped build only
                    runs.append(run_module(g, "test_kernels", env, tag=tag, bld=bld, label=f"{name}"))
    save(a.out, "variants", runs)
    return runs


def run_group(cmd: list, cwd: Path, timeout: int) -> str:
    """Run a command in its own process group and kill the whole group on a timeout (sby starts a solver as a grandchild)."""
    import signal
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.send_signal(signal.SIGINT)                    # sby stops its own solver processes when interrupted
        try:
            p.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(p.pid, signal.SIGKILL)            # whatever is left in the group
        except ProcessLookupError:
            pass
        p.communicate()
        raise
    return out


def pick_solver() -> str | None:
    for exe, name in (("yices-smt2", "yices"), ("boolector", "boolector"), ("z3", "z3")):
        if shutil.which(exe):
            return name
    return None


def has_slang() -> bool:
    try:
        p = subprocess.run(["yosys", "-p", "help read_slang"], capture_output=True, text=True, timeout=120)
        return "read_slang" in p.stdout and "No such command" not in p.stdout + p.stderr
    except Exception:
        return False


def suite_formal(a) -> list:
    """SymbiYosys on formal/cu_formal.sv. Needs sby, yosys with the slang frontend (the plain frontend cannot read lyra.sv) and one
    SMT solver; the first of yices, boolector, z3 that is installed is used. The solver line of cu.sby is replaced in a temporary
    copy, the original file is not changed and the work folders go to a temporary directory."""
    tasks = ["bmc", "bmc_noasw", "cover", "prove_noasw"]
    sby, solver = shutil.which("sby"), pick_solver()
    missing = [n for n, ok in (("sby (SymbiYosys)", sby), ("an SMT solver (yices, boolector or z3)", solver),
                               ("yosys with the slang frontend", shutil.which("yosys") and has_slang())) if not ok]
    checks = []
    if missing:
        checks = [{"name": f"sby {t}", "status": "SKIPPED", "detail": "missing: " + ", ".join(missing) +
                   " (the OSS CAD Suite has all of them)", "seconds": 0} for t in tasks]
    else:
        fdir = REPO / "formal"
        work = Path(tempfile.mkdtemp(prefix="lyra_sby_"))
        tmp_sby = fdir / "_cu_auto.sby"
        text = (fdir / "cu.sby").read_text()
        tmp_sby.write_text(re.sub(r"(?m)^smtbmc\s*$", f"smtbmc {solver}", text))
        try:
            for t in tasks:
                t0 = time.time()
                try:
                    log = run_group([sby, "-f", "-d", str(work / t), tmp_sby.name, t], fdir, a.formal_timeout)
                    m = re.search(r"DONE \((PASS|FAIL|UNKNOWN|ERROR)", log)
                    status = m[1] if m else "ERROR"
                    detail = f"solver {solver}, " + "; ".join(l.split("] ", 1)[-1][:160] for l in log.splitlines()
                                                              if re.search(r"Assert failed|reached cover|unreached|ERROR|summary: engine_0 \(", l))[:600]
                    if t == "cover":
                        n_reached = len(set(re.findall(r"(?i)reached cover statement[^\n]*?(_witness_\.check_\d+)", log)))
                        if status == "PASS" and n_reached < 6:
                            status = "FAIL"
                        detail = f"solver {solver}, {n_reached} of 6 cover points reached"
                except subprocess.TimeoutExpired:
                    status, detail = "TIMEOUT", f"no result after {a.formal_timeout} s (raise --formal-timeout)"
                except Exception as ex:
                    status, detail = "ERROR", str(ex)[:200]
                checks.append({"name": f"sby {t}", "status": status, "detail": detail, "seconds": round(time.time() - t0, 1)})
                print(f"  [{status}] sby {t}: {detail[:140]} ({checks[-1]['seconds']} s)", flush=True)
        finally:
            tmp_sby.unlink(missing_ok=True)
            shutil.rmtree(work, ignore_errors=True)
    if missing:
        for c in checks:
            print(f"  [{c['status']}] {c['name']}: {c['detail'][:140]}")
    save(a.out, "formal", [], {"checks": checks})
    return checks


def extra_rows(R: dict) -> list:
    """(suite, what, result text, ok) for every extended suite that has results."""
    rows = []
    for s in EXTRA_ORDER:
        if s not in R:
            continue
        r = R[s]
        if "checks" in r:
            c = Counter(x["status"] for x in r["checks"])
            text = ", ".join(f"{k} {v}" for k, v in sorted(c.items()))
            if s == "unit":
                text += f" ({r['checks'][0]['detail']})"
            ok = set(c) <= {"PASS"}
        else:
            p, f, k = tally(r["runs"])
            text = f"{p} passed, {f} failed" + (f", {k} skipped" if k else "")
            ok = f == 0
        rows.append((s, EXTRA_WHAT[s], text, ok))
    return rows


def write_extra_summary(out: Path, timings: dict) -> str:
    R = load_results(out)
    L = ["# Extended verification summary\n"]
    m = meta()
    L.append(f"Commit `{m['commit']}`{' (uncommitted changes in src/)' if m['dirty'] else ''}, {m['date']}, Verilator `{m['verilator']}`.\n")
    L.append("| Check | What | Result | Time (min) | |")
    L.append("|---|---|---|---|---|")
    for s, what, text, ok in extra_rows(R):
        L.append(f"| {s} | {what} | {text} | {timings.get(s, 0) / 60:.1f} | {'ok' if ok else '**LOOK**'} |")
    for s in EXTRA_ORDER:
        if s not in R:
            continue
        r = R[s]
        problems = []
        if "checks" in r:
            problems = [f"- {x['name']}: {x['status']}: {x['detail'][:300]}" for x in r["checks"] if x["status"] not in ("PASS",)]
        else:
            for run in r["runs"]:
                if run["error"]:
                    problems.append(f"- {run['label'] or run['module']} layout {run['grid']}: ERROR {run['error'][:200]}")
                for t in run["tests"]:
                    if t["status"] == "fail":
                        problems.append(f"- {run['label'] or run['module']} layout {run['grid']}, `{t['name']}`: "
                                        f"{(t['detail'].splitlines() or [''])[0][:240]}")
        if problems:
            L.append(f"\n## {s}: not clean\n")
            L += problems[:40]
    mon = R.get("monitors")
    if mon:
        L.append("\n## Monitor counts\n")
        L.append("| Layout | Run | Clocks watched | Instructions executed | Clocks with run low | Violations |")
        L.append("|---|---|---|---|---|---|")
        for run in mon["runs"]:
            for part, d in run.get("detail", {}).items():
                c = d["counts"]
                L.append(f"| {run['grid']} | {part} | {c.get('cycles', 0)} | {c.get('exec_cycles', 0)} | {c.get('run_low_cycles', 0)} | {d['violations']} |")
    text = "\n".join(L) + "\n"
    (out / "extra_summary.md").write_text(text)
    return text


def suite_extra(a) -> list:
    timings, failed = {}, []
    for s in EXTRA_ORDER:
        print(f"\n=== extra: {s} ===", flush=True)
        t0 = time.time()
        try:
            SUITES[s](a)
        except Exception as ex:                         # a crash in one check must not stop the others
            print(f"  [ERROR] {s} crashed: {type(ex).__name__}: {ex}", flush=True)
            save(a.out, s, [], {"checks": [{"name": s, "status": "ERROR", "detail": f"{type(ex).__name__}: {str(ex)[:300]}", "seconds": 0}]})
        timings[s] = time.time() - t0
        print(f"  ({timings[s] / 60:.1f} min)", flush=True)
    text = write_extra_summary(a.out, timings)
    print("\n" + text)
    print(f"summary written to {a.out / 'extra_summary.md'}")
    return failed


# ================================================================ report
def load_results(out: Path) -> dict:
    return {f.stem: json.loads(f.read_text()) for f in sorted(out.glob("*.json")) if not f.stem.endswith("_detail")}


def tally(runs: list) -> tuple[int, int, int]:
    return (sum(r["passed"] for r in runs), sum(r["failed"] for r in runs), sum(r["skipped"] for r in runs))


def write_report(out: Path, report: Path) -> None:
    R = load_results(out)
    if not R:
        print(f"no results in {out}: run a suite first")
        return
    m = next(iter(R.values()))["meta"]
    L = []
    w = L.append
    w("# Lyra verification results\n")
    w("Generated by `src/tb/verify.py report`. The numbers below are copied from the raw results in `results/verification/`; "
      "nothing here is typed by hand except the fixed notes at the end.\n")
    w(f"- Commit `{m['commit']}`{' (uncommitted changes in src/)' if m['dirty'] else ''}, {m['date']}")
    w(f"- Verilator `{m['verilator']}`, cocotb {m['cocotb']}, Python {m['python']}")
    w("- DUT: `lyra_top`, 2x2 PEs, `N_SLOTS=2`, program memory as a flop array (`-DLYRA_MEM_FLOPS`), no SRAM macro model")
    w("- PE layouts, PE 3 first, 1 = MAC: 1111 all MAC, 0000 all ALU, 0110 and 1010 mixed\n")

    w("## Summary\n")
    w("| Suite | What it checks | Result | Layouts |")
    w("|---|---|---|---|")
    what = {"regress": "directed tests + random run, RTL vs reference model, every cycle",
            "ops": "every ALU op, MAC shift and neighbour link vs plain Python arithmetic",
            "kernels": "math-checked kernel vectors replayed on the RTL",
            "random": "long random sweep vs the reference model, several seeds"}
    for s in ("regress", "ops", "kernels", "random"):
        if s in R:
            p, f, k = tally(R[s]["runs"])
            lay = ", ".join(sorted({r["grid"] for r in R[s]["runs"]}))
            w(f"| {s} | {what[s]} | {p} passed, {f} failed{f', {k} skipped' if k else ''} | {lay} |")
        else:
            w(f"| {s} | {what[s]} | not run | |")
    if "mutation" in R:
        rows = R["mutation"]["mutants"]
        k = sum(r["result"] == "KILLED" for r in rows)
        w(f"| mutation | one-line bugs injected into the RTL | {k} of {len(rows)} caught | see below |")
    else:
        w("| mutation | one-line bugs injected into the RTL | not run | |")
    if "coverage" in R:
        parts = [f"{r['grid']}: {r['total']['percent']}%" for r in R["coverage"]["summary"] if r["total"]]
        w(f"| coverage | Verilator line + toggle coverage | {', '.join(parts) or 'no data'} | |")
    w("")

    for s in ("regress", "ops", "kernels"):
        if s not in R:
            continue
        w(f"## {s}\n")
        w("| Layout | Passed | Failed | Skipped | Time (s) |")
        w("|---|---|---|---|---|")
        for r in R[s]["runs"]:
            w(f"| {r['grid']} | {r['passed']} | {r['failed']}{' (ERROR: ' + r['error'] + ')' if r['error'] else ''} | {r['skipped']} | {r['seconds']} |")
        fails = [(r["grid"], t) for r in R[s]["runs"] for t in r["tests"] if t["status"] == "fail"]
        if fails:
            w("\nFailures:\n")
            for g, t in fails:
                w(f"- layout {g}, `{t['name']}`: {t['detail'].splitlines()[0] if t['detail'] else ''}")
        names = sorted({t["name"] for r in R[s]["runs"] for t in r["tests"]})
        w("\nTests: " + ", ".join(f"`{n}`" for n in names) + "\n")
        if s == "kernels":
            w("| Vector | Layout | Samples | Matches RTL |")
            w("|---|---|---|---|")
            for r in R[s]["runs"]:
                for v in r.get("detail", {}).get("vectors", []):
                    w(f"| {v['vector']} | {r['grid']} | {v['samples']} | {'yes' if v['ok'] else 'NO'} |")
            lags = {tuple(r["detail"]["lag"]) for r in R[s]["runs"] if "detail" in r and "lag" in r["detail"]}
            if lags:
                w(f"\nSample-to-output lag found: {', '.join(str(list(l)) for l in lags)} clocks.\n")
    if "random" in R:
        w("## random\n")
        w(f"Seeds {R['random']['seeds']}, {R['random']['n']} scenarios per run, each compared with the reference model every cycle.\n")
        w("| Layout | Run | Result |")
        w("|---|---|---|")
        for r in R["random"]["runs"]:
            w(f"| {r['grid']} | {r['label']} | {'PASS' if not r['failed'] else 'FAIL'} |")
        w("")
    if "mutation" in R:
        w("## mutation\n")
        w("Each row is a one-line bug put into a copy of the RTL. KILLED means a test failed, SURVIVED means all tests passed.\n")
        w("| Bug | File | Layout | Result | First test to fail |")
        w("|---|---|---|---|---|")
        for r in R["mutation"]["mutants"]:
            w(f"| {r['name']} | `{r['file']}` | {', '.join(r.get('layouts', []))} | {r['result']} | "
              f"{(r.get('killed_by') or [r.get('why', '')])[0]} |")
        w("")
    if "coverage" in R:
        w("## coverage\n")
        w("| Layout | Points hit | Points | Percent | Uncovered points by file |")
        w("|---|---|---|---|---|")
        for r in R["coverage"]["summary"]:
            t = r["total"]
            files = ", ".join(f"{k}: {v['uncovered_points']}" for k, v in r["files"].items() if v["uncovered_points"])
            w(f"| {r['grid']} | {t['hit'] if t else '-'} | {t['points'] if t else '-'} | {t['percent'] if t else '-'} | {files or r.get('note', '')} |")
        w("\nAnnotated sources are in `results/verification/coverage_annotated_<layout>/`; lines starting with `%` were never hit.\n")
    if "funcov" in R:
        w("## Stimulus coverage of the random generator\n")
        w(f"{R['funcov']['programs_generated']} programs per seed, seeds {R['funcov']['seeds']}.\n")
        w("| Item | Distinct values | Total | Never exercised |")
        w("|---|---|---|---|")
        for k, v in R["funcov"]["table"].items():
            w(f"| {k} | {v['distinct']} | {v['total']} | {', '.join(v['never_exercised']) or '-'} |")
        w("")
    rows = extra_rows(R)
    if rows:
        w("## Extended checks\n")
        w("| Check | What | Result |")
        w("|---|---|---|")
        for s_, what, text, ok in rows:
            w(f"| {s_} | {what} | {text}{'' if ok else ' (look at it)'} |")
        w("\nDetails of anything that is not clean are in `extra_summary.md` and the raw JSON files.\n")
    have = lambda k: k in R
    w("## What this does not cover\n")
    w("Fixed notes, edit as the list shrinks:\n")
    w("- The reference model (`chip.py`) and the RTL were written by the same person. The `ops` and `kernels` suites compare with "
      "independent arithmetic to reduce that risk, but only through the 8-bit `uo_out` window.")
    if have("variants"):
        w("- Other builds (`variants`) run the directed and random tests and the ops tests, not the kernel vectors, which exist only for 2x2. "
          "`SAMPLE_EDGE` is not testable with the 4-PE ISA.")
    else:
        w("- Only `N_SLOTS=2`, 2x2, 16-bit data is built. Other shapes, slot counts and the FPGA `DATA_W=32` build are not verified here.")
    if have("macro"):
        w("- The SRAM macro is simulated through its behavioural model only (read latency per that model, no timing).")
    else:
        w("- The program memory is the flop-array model. The SRAM macro and its read latency are not simulated.")
    w("- No gate-level or post-layout simulation, no timing-aware simulation." + ("" if have("formal") else " No formal proof."))
    if have("formal"):
        w("- Formal checks cover only the control unit, with bounded depth except where the result says it was proved by induction.")
    w("- Behaviour after unusual pin sequences beyond those in the directed, random and boundary tests is not covered.")
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(L) + "\n")
    print(f"report written to {report}")


# ================================================================ main
def check_env() -> None:
    print(json.dumps(meta(), indent=2))
    for tool in ("verilator", "verilator_coverage", "git"):
        print(f"{tool}: {shutil.which(tool) or 'NOT FOUND'}")
    try:
        import cocotb_tools.runner  # noqa: F401
        print("cocotb runner: ok")
    except Exception as e:
        print(f"cocotb runner: MISSING ({e}); pip install 'cocotb>=2.1,<2.2'")


SUITES = {"regress": suite_regress, "ops": suite_ops, "kernels": suite_kernels, "random": suite_random,
          "mutation": suite_mutation, "coverage": suite_coverage, "funcov": suite_funcov,
          "unit": suite_unit, "lint": suite_lint, "boundary": suite_boundary, "alusweep": suite_alusweep,
          "monitors": suite_monitors, "randinit": suite_randinit, "macro": suite_macro, "variants": suite_variants,
          "formal": suite_formal, "extra": suite_extra}
ORDER = ["unit", "regress", "ops", "kernels", "funcov", "coverage", "random", "mutation"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("suites", nargs="+", help="env | regress | ops | kernels | random | mutation | coverage | funcov | report | all | unit | lint | boundary | alusweep | monitors | randinit | macro | variants | formal | extra")
    ap.add_argument("--grid", action="append", help="PE layout, PE 3 first, 1 = MAC (repeatable)")
    ap.add_argument("--seeds", default=DEFAULT_SEEDS)
    ap.add_argument("--seed", type=int, help="seed for the random test inside `regress`")
    ap.add_argument("--n", type=int, help="random scenarios per run")
    ap.add_argument("--full", action="store_true", help="ops: every constant (much longer)")
    ap.add_argument("--only", help="mutation: only mutants whose name contains this text")
    ap.add_argument("--quick", action="store_true", help="all: skip random and mutation; extra: smaller sets")
    ap.add_argument("--variants", help="variants: comma-separated names to run (default all), e.g. n4,r1c3")
    ap.add_argument("--formal-timeout", type=int, default=1800, help="formal: seconds per sby task")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    a = ap.parse_args()
    a.grid_given = bool(a.grid)
    a.grid = a.grid or LAYOUTS
    todo = []
    for s in a.suites:
        todo += (ORDER if s == "all" else [s])
    if "all" in a.suites and a.quick:
        todo = [s for s in todo if s not in ("random", "mutation")]
    if "all" in a.suites:
        todo.append("report")
    rc = 0
    for s in todo:
        print(f"\n=== {s} ===", flush=True)
        if s == "env":
            check_env()
        elif s == "report":
            write_report(a.out, a.report)
        elif s in SUITES:
            res = SUITES[s](a)
            if s in ("regress", "ops", "kernels", "random", "boundary", "alusweep", "monitors", "randinit", "macro", "variants") \
                    and any(r["failed"] for r in res):
                rc = 1
            if s in ("unit", "lint", "formal") and any(c["status"] in ("FAIL", "ERROR", "TIMEOUT") for c in res):
                rc = 1
            if s == "mutation" and any(r["result"] in ("SURVIVED", "ERROR", "SKIPPED") for r in res):
                print("  note: SURVIVED / ERROR / SKIPPED mutants need a look, see the table")
        else:
            ap.error(f"unknown suite {s}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
