# verification of the golden model with small programs whose answers can be checked by hand
# run with:  python -m unittest discover -s src/tests -v     (or: pytest src/tests)

import dataclasses
import json
import random
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "golden"))

from golden.kernels import (  # noqa: E402
    U_PATH, default_kernels, delay_line, edge_probe, fir, first_difference,
    running_max, running_min, sel_toward, weighted_sum,
)
from lyra_model import (  # noqa: E402
    AluPERef, ArrayModelRef, Op, Params, PEConfig, Sel,
)
from golden.runner import check, run_kernel, write_vector  # noqa: E402


def rand_q17(rng: random.Random, n: int):
    return [rng.randint(-128, 127) for _ in range(n)]


def run_single(cfg: PEConfig, samples, p: Params = Params()):
    """Run one lone PE at (0,0) and return its register after each step."""
    m = ArrayModelRef(p)
    m.load_cfg({(0, 0): cfg})
    return [step[(0, 0)] for step in m.run(samples)]


class HandTraces(unittest.TestCase):
    def test_fir_impulse_matches_hand_trace(self):
        # the table worked out by hand: h = 1,2,3,4 and an impulse; the coefficients walk down the chain
        k = fir([1, 2, 3, 4], shift=0)
        res = check(k, [1, 0, 0, 0, 0])
        self.assertEqual(res.outputs, [1, 2, 3, 4, 0])
        rows = [(4, 3, 2, 1), (0, 4, 3, 2), (0, 0, 4, 3), (0, 0, 0, 4), (0, 0, 0, 0)]
        for t, (step, row) in enumerate(zip(res.trace, rows)):
            self.assertEqual(tuple(step[loc] for loc in U_PATH), row, f"cycle {t}")

    def test_two_phase_commit_swaps(self):
        # two PEs reading each other must swap values; a sequential update would copy one into both
        m = ArrayModelRef(Params())
        m.load_cfg({(0, 0): PEConfig(Op.PASS, Sel.E), (0, 1): PEConfig(Op.PASS, Sel.W)})
        m.pe_array[(0, 0)].state.acc = 3        # debug poke, tests only
        m.pe_array[(0, 1)].state.acc = 5
        s = m.step(0)
        self.assertEqual((s[(0, 0)], s[(0, 1)]), (5, 3))

    def test_one_hop_is_one_cycle(self):
        res = check(delay_line(), [64, 0, 0, 0, 0, 0])
        self.assertEqual(res.outputs, [0, 0, 0, 64, 0, 0])       # 4 PEs -> appears 3 cycles later

    def test_first_difference(self):
        self.assertEqual(check(first_difference(), [5, 7, 4]).outputs, [5, 2, -3])


class Arithmetic(unittest.TestCase):
    def mul(self, x, const, shift=7, p=Params()):
        return run_single(PEConfig(Op.MUL, Sel.SAMPLE, Sel.CONST, const=const, shift=shift), [x], p)[0]

    def test_q17_half_times_half(self):
        self.assertEqual(self.mul(64, 64), 32)                    # 0.5 * 0.5 = 0.25

    def test_floor_not_round(self):
        self.assertEqual(self.mul(-3, 1), -1)                     # floor(-3/128) = -1, not 0
        self.assertEqual(self.mul(3, 1), 0)
        self.assertEqual(self.mul(-128, 1), -1)
        self.assertEqual(self.mul(127, 1), 0)

    def test_minus_one_times_minus_one(self):
        # with a 16-bit data path the 1.0 result fits (128), with an 8-bit one it saturates to 127
        self.assertEqual(self.mul(-128, -128), 128)
        self.assertEqual(self.mul(-128, -128, p=Params(data_w=8)), 127)

    def test_product_shifted_before_adding_c(self):
        cfg = PEConfig(Op.MULADD, Sel.SAMPLE, Sel.CONST, Sel.SELF, const=1, shift=7)
        # c = 0 first step, then self. Each product floor(-3/128) = -1 is shifted BEFORE the add
        self.assertEqual(run_single(cfg, [-3, -3, -3]), [-1, -2, -3])

    def test_accumulator_saturates_both_ways(self):
        up = check(weighted_sum(127, shift=0), [127] * 4).outputs
        self.assertEqual(up, [16129, 32258, 32767, 32767])
        down = check(weighted_sum(-128, shift=0), [127] * 4).outputs
        self.assertEqual(down, [-16256, -32512, -32768, -32768])

    def test_sub_saturates(self):
        cfg = PEConfig(Op.SUB, Sel.ZERO, Sel.SAMPLE)
        self.assertEqual(run_single(cfg, [127]), [-127])
        cfg = PEConfig(Op.SUB, Sel.SELF, Sel.SAMPLE)
        self.assertEqual(run_single(cfg, [127] * 300)[-1], -32768)  # keeps subtracting, clamps


class Kernels(unittest.TestCase):
    def test_every_default_kernel_passes(self):
        for name, k in default_kernels().items():
            for seed in range(5):
                rng = random.Random(seed)
                check(k, rand_q17(rng, 24))

    def test_fir_random_coefficients(self):
        for seed in range(20):
            rng = random.Random(seed)
            check(fir(rand_q17(rng, 4)), rand_q17(rng, 40))

    def test_fir_floor_bias_is_bounded(self):
        # each product loses less than 1 LSB to the floor, so fixed <= exact < fixed + taps
        for seed in range(20):
            rng = random.Random(100 + seed)
            h, xs = rand_q17(rng, 4), rand_q17(rng, 40)
            outs = check(fir(h), xs).outputs
            for n, y in enumerate(outs):
                exact = sum(Fraction(h[j] * xs[n - j], 128) for j in range(4) if n - j >= 0)
                self.assertTrue(0 <= exact - y < 4, f"seed {seed} n {n}: exact {exact} fixed {y}")

    def test_fir_same_on_every_path_orientation(self):
        # all 8 ways to walk the 2x2 ring (4 starts x 2 directions); uses N, E, S and W reads
        rng = random.Random(7)
        h, xs = rand_q17(rng, 4), rand_q17(rng, 40)
        expected = None
        used = set()
        for start in range(4):
            for d in (1, -1):
                path = [U_PATH[(start + d * i) % 4] for i in range(4)]
                used |= {sel_toward(path[i], path[i - 1]) for i in range(1, 4)}
                outs = check(fir(h, path), xs).outputs
                expected = expected or outs
                self.assertEqual(outs, expected, f"path {path}")
        self.assertEqual(used, {Sel.N, Sel.E, Sel.S, Sel.W})

    def test_mac_equals_muladd_with_self(self):
        # Op.MAC is redundant with MULADD + C=SELF; they must behave identically
        rng = random.Random(3)
        xs = rand_q17(rng, 30)
        a = run_kernel(weighted_sum(77), xs)
        b = run_kernel(weighted_sum(77, use_muladd=True), xs)
        self.assertEqual(a.trace, b.trace)

    def test_running_max_min_start_from_reset_zero(self):
        self.assertEqual(check(running_max(), [-5, -3, -9]).outputs, [0, 0, 0])   # quirk of reset value 0
        self.assertEqual(check(running_max(), [-5, 4, 2, 9, 1]).outputs, [0, 4, 4, 9, 9])
        self.assertEqual(check(running_min(), [5, 3, 9]).outputs, [0, 0, 0])
        self.assertEqual(check(running_min(), [5, -4, -2, -9, 1]).outputs, [0, -4, -4, -9, -9])

    def test_edges_and_absent_pes_read_zero(self):
        xs = [1, -2, 3, 100]
        for sel in (Sel.N, Sel.E, Sel.S, Sel.W):
            self.assertEqual(check(edge_probe(sel), xs).outputs, xs, sel)


class ModelContract(unittest.TestCase):
    def test_cycle_count_depends_only_on_run_length(self):
        k = fir([64, 32, -16, 8])
        counts = {run_kernel(k, rand_q17(random.Random(s), 25)).cycles for s in range(30)}
        self.assertEqual(counts, {25})

    def test_repeat_runs_are_identical(self):
        k = fir([64, 32, -16, 8])
        xs = rand_q17(random.Random(5), 30)
        first = run_kernel(k, xs)
        for _ in range(20):
            again = run_kernel(k, xs)
            self.assertEqual((again.trace, again.cycles), (first.trace, first.cycles))

    def test_reset_restores_start_state(self):
        k = fir([64, 32, -16, 8])
        xs = rand_q17(random.Random(9), 20)
        m = ArrayModelRef(k.p)
        m.load_cfg(k.cfgs)
        first = m.run(xs)
        m.reset()
        self.assertEqual(m.cycle, 0)
        self.assertEqual(m.run(xs), first)

    def test_checker_catches_a_wrong_reference(self):
        # negative control: a tester that can't fail proves nothing
        k = fir([64, 32, -16, 8])
        bad = dataclasses.replace(k, reference=lambda xs: [y + 1 for y in k.reference(xs)])
        with self.assertRaises(AssertionError):
            check(bad, rand_q17(random.Random(1), 10))

    def test_checker_catches_a_wrong_config(self):
        k = fir([64, 32, -16, 8])
        broken = {loc: dataclasses.replace(c) for loc, c in k.cfgs.items()}
        broken[(0, 1)].sel_c = Sel.ZERO                      # break one link of the chain
        bad = dataclasses.replace(k, cfgs=broken)
        with self.assertRaises(AssertionError):
            check(bad, rand_q17(random.Random(1), 10))

    def test_out_of_range_inputs_are_rejected(self):
        k = fir([64, 32, -16, 8])
        with self.assertRaises(ValueError):
            run_kernel(k, [200])                              # does not fit in 8 signed bits
        with self.assertRaises(ValueError):
            run_kernel(fir([300, 0, 0, 0]), [1])              # const too wide
        with self.assertRaises(ValueError):
            run_kernel(fir([1, 0, 0, 0], shift=8), [1])       # shift does not fit in shift_w bits

    def test_op_on_wrong_pe_type_raises(self):
        with self.assertRaises(ValueError):
            AluPERef(PEConfig(Op.MUL), Params()).compute(0)

    def test_vector_export_roundtrip(self):
        k = fir([64, 32, -16, 8])
        xs = rand_q17(random.Random(2), 12)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "fir4.json"
            write_vector(k, xs, path)
            vec = json.loads(path.read_text())
        self.assertEqual(vec["samples"], xs)
        self.assertEqual(vec["expected_out"], k.reference(xs))
        self.assertEqual(vec["expected_cycles"], len(xs))
        self.assertEqual(len(vec["expected_trace"]), len(xs))


if __name__ == "__main__":
    unittest.main()
