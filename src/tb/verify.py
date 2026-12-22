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

Options: --grid 1111 (repeatable, default: 1111 0000 0110 1010), --seeds 101,202,.. --n 2000 (random), --full (ops: every
constant), --only "text" (mutation: names containing text), --out DIR (raw results), --report FILE.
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent
REPO = SRC.parent
RTL = SRC / "rtl"
SCRIPTS = SRC / "scripts"
TOP = "lyra_top"
LAYOUTS = ["1111", "0000", "0110", "1010"]          # PE 3 first, 1 = MAC: all MAC, all ALU, two mixed layouts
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


def build(grid: str, tag: str = "", coverage: bool = False):
    """Build lyra_top for one PE layout (cached). Returns (runner, build_dir): the runner object must be reused for the
    tests, because the build state lives on it."""
    from cocotb_tools.runner import get_runner
    key = (grid, tag, coverage)
    d = HERE / f"sim_build_{grid}{tag}"
    if key not in BUILT:
        runner = get_runner("verilator")
        runner.build(
            sources=[RTL / "lyra.sv", *sorted((RTL / "core").glob("*.sv")), RTL / "top.sv"],
            hdl_toplevel=TOP,
            defines={"LYRA_MEM_FLOPS": 1},
            parameters={"GRID_MAC": int(grid, 2)},
            build_args=["-Wno-fatal", "-Wno-TIMESCALEMOD"] + (["--coverage"] if coverage else []),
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
               coverage: bool = False, label: str = "") -> dict:
    """Build (once per layout) and run one cocotb test module. Never raises: a failure to build or run is a record too."""
    rec = {"module": module, "grid": grid, "label": label, "env": {k: str(v) for k, v in (env or {}).items()},
           "tests": [], "error": None}
    t0 = time.time()
    try:
        runner, d = build(grid, tag, coverage)
        suffix = re.sub(r"[^A-Za-z0-9]+", "_", label)
        test_dir = d / f"run_{module}{'_' + testcase if testcase else ''}{suffix}"
        shutil.rmtree(test_dir, ignore_errors=True)
        test_dir.mkdir(parents=True)
        e = {"PYTHONPATH": os.pathsep.join([str(HERE), str(SCRIPTS), os.environ.get("PYTHONPATH", "")]),
             "LYRA_GRID_MAC": grid, **rec["env"]}
        xml = runner.test(hdl_toplevel=TOP, test_module=module, testcase=testcase, extra_env=e,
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
        rec = run_module(g, "test_kernels", {"LYRA_KERNEL_REPORT": rep})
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
    ("alu MIN uses >",             "core/alu.sv",     "(a < b) ? a : b",                           "(a > b) ? a : b",                           ["0000"]),
    ("alu SRA is logical",         "core/alu.sv",     "a >>> b[SRA_W-1:0]",                        "a >> b[SRA_W-1:0]",                         ["0000"]),
    ("alu saturation swapped",     "core/alu.sv",     "sum[DATA_W] ? DATA_MIN : DATA_MAX",         "sum[DATA_W] ? DATA_MAX : DATA_MIN",         ["0000"]),
    ("alu W operand reads E",      "core/alu.sv",     "SRC_W: a = w_in;",                          "SRC_W: a = e_in;",                          ["0000"]),
    ("mac shift is logical",       "core/mac.sv",     "prod >>> cfg.shift_v",                      "prod >> cfg.shift_v",                       ["1111"]),
    ("mac operand clamp off by one", "core/mac.sv",   "else if (a[DATA_W-1] && !(&a[DATA_W-2 : IN_W-1]))", "else if (a[DATA_W-1] && !(&a[DATA_W-3 : IN_W-1]))", ["1111"]),
    ("mac acc saturation swapped", "core/mac.sv",     "sum[DATA_W] ? DATA_MIN : DATA_MAX",         "sum[DATA_W] ? DATA_MAX : DATA_MIN",         ["1111"]),
    ("cluster N link mirrored",    "core/cluster.sv", "assign n_wire = pe_out[r-1][c];",           "assign n_wire = pe_out[r-1][C-1-c];",       ["1111"]),
    ("cu wait one cycle short",    "core/cu.sv",      "(wait_buf <= WAIT_W'(1))",                  "(wait_buf <= WAIT_W'(0))",                  ["1111"]),
    ("cu wait 1 is a nop",         "core/cu.sv",      "(wait_val != '0);",                         "(wait_val > WAIT_W'(1));",                  ["1111"]),
    ("cu reserved opcode: no done", "core/cu.sv",     "if ((exec && opcode == OPC_END) || exec_rsvd) done_q", "if ((exec && opcode == OPC_END)) done_q", ["1111"]),
    ("cu no flag on active-slot write", "core/cu.sv", "exec_rsvd || ovf || active_slot_write)",    "exec_rsvd || ovf)",                         ["1111"]),
    ("cu no flag on buffer overflow", "core/cu.sv",   "exec_rsvd || ovf || active_slot_write)",    "exec_rsvd || active_slot_write)",           ["1111"]),
    ("cu ignores run pin",         "core/cu.sv",      "assign pc_en     = run && !done_q",         "assign pc_en     = !done_q",                ["1111"]),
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
    w("## What this does not cover\n")
    w("Fixed notes, edit as the list shrinks:\n")
    w("- The reference model (`chip.py`) and the RTL were written by the same person. The `ops` and `kernels` suites compare with "
      "independent arithmetic to reduce that risk, but only through the 8-bit `uo_out` window.")
    w("- Only `N_SLOTS=2` is built. Other slot counts are not verified.")
    w("- The program memory is the flop-array model. The SRAM macro and its read latency are not simulated.")
    w("- No gate-level or post-layout simulation, no formal proof, no timing-aware simulation.")
    w("- The FPGA `DATA_W=32` build is not verified here.")
    w("- Behaviour after unusual pin sequences beyond those in the directed and random tests is not covered.")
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
          "mutation": suite_mutation, "coverage": suite_coverage, "funcov": suite_funcov}
ORDER = ["regress", "ops", "kernels", "funcov", "coverage", "random", "mutation"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("suites", nargs="+", help="env | regress | ops | kernels | random | mutation | coverage | funcov | report | all")
    ap.add_argument("--grid", action="append", help="PE layout, PE 3 first, 1 = MAC (repeatable)")
    ap.add_argument("--seeds", default=DEFAULT_SEEDS)
    ap.add_argument("--seed", type=int, help="seed for the random test inside `regress`")
    ap.add_argument("--n", type=int, help="random scenarios per run")
    ap.add_argument("--full", action="store_true", help="ops: every constant (much longer)")
    ap.add_argument("--only", help="mutation: only mutants whose name contains this text")
    ap.add_argument("--quick", action="store_true", help="all: skip random and mutation")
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
            if s in ("regress", "ops", "kernels", "random") and any(r["failed"] for r in res):
                rc = 1
            if s == "mutation" and any(r["result"] in ("SURVIVED", "ERROR", "SKIPPED") for r in res):
                print("  note: SURVIVED / ERROR / SKIPPED mutants need a look, see the table")
        else:
            ap.error(f"unknown suite {s}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
