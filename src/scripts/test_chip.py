# verification of the golden model with small programs whose answers can be checked by hand
# run with:  python -m unittest discover -s src/scripts -v     (or: pytest src/scripts)

import dataclasses
import json
import random
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from isa import (AluConfig, AluOp, Cluster, End, LdCtx, MacConfig, Out, Params, PEConfig, Reserved, Sel, Switch,  # noqa: E402
                 Wait, assemble, cfg_width, decode, encode, encode_cfg, expand, program_cycles, sw_bytes)
from chip import (AluPERef, ArrayModelRef, Chip, MacPERef, Pins, cycles_to_done, load_pins, narrow_out)  # noqa: E402
from kernels import (  # noqa: E402
    U_PATH, default_kernels, delay_line, edge_probe, fir, first_difference,
    pass_, running_max, running_min, sel_toward, weighted_sum,
)
from runner import check, run_kernel, write_vector  # noqa: E402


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
        m.load_cfg({(0, 0): pass_(Sel.E), (0, 1): pass_(Sel.W)})   # PASS is ADD with B = ZERO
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
        # MUL is just a MAC PE with C = ZERO
        return run_single(MacConfig(Sel.SAMPLE, Sel.CONST, Sel.ZERO, const=const, shift=shift), [x], p)[0]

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
        cfg = MacConfig(Sel.SAMPLE, Sel.CONST, Sel.SELF, const=1, shift=7)
        # c = 0 first step, then self. Each product floor(-3/128) = -1 is shifted BEFORE the add
        self.assertEqual(run_single(cfg, [-3, -3, -3]), [-1, -2, -3])

    def test_accumulator_saturates_both_ways(self):
        up = check(weighted_sum(127, shift=0), [127] * 4).outputs
        self.assertEqual(up, [16129, 32258, 32767, 32767])
        down = check(weighted_sum(-128, shift=0), [127] * 4).outputs
        self.assertEqual(down, [-16256, -32512, -32768, -32768])

    def test_sub_saturates(self):
        cfg = AluConfig(AluOp.SUB, Sel.ZERO, Sel.SAMPLE)
        self.assertEqual(run_single(cfg, [127]), [-127])
        cfg = AluConfig(AluOp.SUB, Sel.SELF, Sel.SAMPLE)
        self.assertEqual(run_single(cfg, [127] * 300)[-1], -32768)  # keeps subtracting, clamps


class EightByEightMultiplier(unittest.TestCase):
    """A and B narrow to in_w bits with saturation before the multiply; C stays full width."""

    def narrowing_pair(self, const, samples):
        # PE(0,0) accumulates the samples into a wide (16-bit) value; PE(0,1) multiplies it by const
        m = ArrayModelRef(Params())
        m.load_cfg({
            (0, 0): AluConfig(AluOp.ADD, Sel.SELF, Sel.SAMPLE),
            (0, 1): MacConfig(Sel.W, Sel.CONST, Sel.ZERO, const=const, shift=7),
        })
        return [step[(0, 1)] for step in m.run(samples)]

    def test_wide_positive_operand_saturates_to_127(self):
        # accumulator reads 0, 127, 254, 381 -> A is 0, 127, 127, 127 (a wrap would give 254 -> -2)
        self.assertEqual(self.narrowing_pair(64, [127] * 4), [0, 63, 63, 63])

    def test_wide_negative_operand_saturates_to_minus_128(self):
        self.assertEqual(self.narrowing_pair(64, [-128] * 4), [0, -64, -64, -64])

    def test_same_rules_apply_to_operand_b(self):
        # wide value on B instead of A: const sits on A, the accumulator comes in through W on B
        def run_b(samples):
            m = ArrayModelRef(Params())
            m.load_cfg({
                (0, 0): AluConfig(AluOp.ADD, Sel.SELF, Sel.SAMPLE),
                (0, 1): MacConfig(Sel.CONST, Sel.W, Sel.ZERO, const=64, shift=7),
            })
            return [step[(0, 1)] for step in m.run(samples)]
        self.assertEqual(run_b([127] * 4), [0, 63, 63, 63])
        self.assertEqual(run_b([-128] * 4), [0, -64, -64, -64])

    def test_c_is_not_narrowed(self):
        # PE(0,0) builds a wide accumulator (127, 254, 381, ...); PE(0,1) passes it through C unchanged.
        # If C were narrowed to 8 bits the 254 and 381 would come out as 127.
        m = ArrayModelRef(Params())
        m.load_cfg({
            (0, 0): AluConfig(AluOp.ADD, Sel.SELF, Sel.SAMPLE),
            (0, 1): MacConfig(Sel.ZERO, Sel.ZERO, Sel.W),
        })
        outs = [step[(0, 1)] for step in m.run([127] * 4)]
        self.assertEqual(outs, [0, 127, 254, 381])


class MacSubsumesOtherOps(unittest.TestCase):
    """With no opcode the MAC PE still covers MUL, PASS and ADD through its selects."""

    def test_mul(self):
        cfg = MacConfig(Sel.SAMPLE, Sel.CONST, Sel.ZERO, const=3, shift=0)
        self.assertEqual(run_single(cfg, [5, -4]), [15, -12])

    def test_pass_through_c(self):
        cfg = MacConfig(Sel.ZERO, Sel.ZERO, Sel.SAMPLE)
        self.assertEqual(run_single(cfg, [5, -4, 100]), [5, -4, 100])

    def test_add_with_const_one(self):
        # A*1 + C with shift 0 is a plain add: here a running sum of the samples
        cfg = MacConfig(Sel.SAMPLE, Sel.CONST, Sel.SELF, const=1, shift=0)
        self.assertEqual(run_single(cfg, [1, 2, 3, 4]), [1, 3, 6, 10])

    def test_pe_class_follows_config_type(self):
        m = ArrayModelRef(Params())
        m.load_cfg({(0, 0): AluConfig(), (0, 1): MacConfig()})
        self.assertIsInstance(m.pe_array[(0, 0)], AluPERef)
        self.assertIsInstance(m.pe_array[(0, 1)], MacPERef)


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

    def test_running_max_min_start_from_reset_zero(self):
        self.assertEqual(check(running_max(), [-5, -3, -9]).outputs, [0, 0, 0])   # quirk of reset value 0
        self.assertEqual(check(running_max(), [-5, 4, 2, 9, 1]).outputs, [0, 4, 4, 9, 9])
        self.assertEqual(check(running_min(), [5, 3, 9]).outputs, [0, 0, 0])
        self.assertEqual(check(running_min(), [5, -4, -2, -9, 1]).outputs, [0, -4, -4, -9, -9])

    def test_edges_and_absent_pes_read_zero(self):
        xs = [1, -2, 3, 100]
        for sel in (Sel.N, Sel.E, Sel.S, Sel.W):
            self.assertEqual(check(edge_probe(sel), xs).outputs, xs, sel)


class SraMask(unittest.TestCase):
    def sra_of(self, a, b, p=Params()):
        cfg = AluConfig(AluOp.SRA, Sel.CONST, Sel.SAMPLE, const=a)   # a from const, b from the sample
        return run_single(cfg, [b], p)[0]

    def test_in_range_shifts(self):
        self.assertEqual(self.sra_of(-128, 3), -16)
        self.assertEqual(self.sra_of(127, 7), 0)
        self.assertEqual(self.sra_of(-128, 7), -1)

    def test_shift_uses_low_four_bits_at_16(self):
        self.assertEqual(self.sra_of(-128, -1), -1)    # -1 & 15 = 15 -> a >> 15 = -1 (a < 0)
        self.assertEqual(self.sra_of(100, -1), 0)      # 100 >> 15 = 0
        self.assertEqual(self.sra_of(64, 16), 64)      # 16 & 15 = 0 -> no shift
        self.assertEqual(self.sra_of(64, 17), 32)      # 17 & 15 = 1
        self.assertEqual(self.sra_of(64, -127), 32)    # -127 & 15 = 1

    def test_shift_uses_low_five_bits_at_32(self):
        self.assertEqual(self.sra_of(64, 16, Params(data_w=32)), 0)    # 16 is a real shift on the FPGA build
        self.assertEqual(self.sra_of(64, 32, Params(data_w=32)), 64)   # 32 & 31 = 0


class OutputNarrowing(unittest.TestCase):
    def test_boundaries(self):
        p = Params()
        for v, want in [(0, 0), (127, 127), (128, 127), (255, 127), (-128, -128), (-129, -128),
                        (32767, 127), (-32768, -128)]:
            self.assertEqual(narrow_out(v, p), want, v)

    def test_pins_and_full_value_both_reported(self):
        res = check(weighted_sum(127, shift=0), [127] * 4)            # 16129, 32258, 32767, 32767
        self.assertEqual(res.outputs, [16129, 32258, 32767, 32767])
        self.assertEqual(res.pins, [127, 127, 127, 127])

    def test_negative_pin_is_unsigned_in_vector(self):
        with tempfile.TemporaryDirectory() as d:
            write_vector(weighted_sum(-128, shift=0), [127] * 3, Path(d) / "v.json")
            vec = json.loads((Path(d) / "v.json").read_text())
        self.assertEqual(vec["expected_uo_out"], [0x80, 0x80, 0x80])  # -128 as the uo_out byte

    def test_minus_one_times_minus_one_pin(self):
        # register holds +128 (fits 16 bits) but the pins show 127
        k = weighted_sum(-128, shift=7)
        res = check(k, [-128])
        self.assertEqual((res.outputs, res.pins), ([128], [127]))


class ConfigEncoding(unittest.TestCase):
    def test_widths_match_the_rtl(self):
        self.assertEqual((cfg_width(False, Params()), cfg_width(True, Params())), (17, 20))

    def test_alu_pe_uses_17_bits(self):
        cfg = AluConfig(AluOp.MAX, Sel.SAMPLE, Sel.SELF)
        self.assertEqual(encode_cfg(cfg, Params()), (7 << 14) | (5 << 11) | (7 << 8))

    def test_bad_configs_rejected(self):
        with self.assertRaises(ValueError):
            ArrayModelRef(Params()).load_cfg({(0, 0): MacConfig(shift=8)})
        with self.assertRaises(ValueError):
            ArrayModelRef(Params()).load_cfg({(0, 0): MacConfig(const=128)})
        with self.assertRaises(ValueError):
            ArrayModelRef(Params()).load_cfg({(2, 0): MacConfig()})


class SampleEdgeOnly(unittest.TestCase):
    def test_interior_pe_reads_zero_sample(self):
        p = Params(rows=3, cols=3, sample_edge_only=True)
        m = ArrayModelRef(p)
        m.load_cfg({(1, 1): pass_(Sel.SAMPLE), (0, 0): pass_(Sel.SAMPLE)})
        s = m.step(9)
        self.assertEqual((s[(1, 1)], s[(0, 0)]), (0, 9))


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

    def test_unknown_alu_op_raises(self):
        with self.assertRaises(ValueError):
            AluPERef(AluConfig(op=None), Params()).compute(0)

    def test_vector_export_roundtrip(self):
        k = fir([64, 32, -16, 8])
        xs = rand_q17(random.Random(2), 12)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "fir4.json"
            write_vector(k, xs, path)
            vec = json.loads(path.read_text())
            write_vector(first_difference(), xs, Path(d) / "diff.json")
            alu_vec = json.loads((Path(d) / "diff.json").read_text())
        self.assertEqual(vec["samples"], xs)
        self.assertEqual(vec["expected_out"], k.reference(xs))
        self.assertEqual(vec["expected_cycles"], len(xs))
        self.assertEqual(len(vec["expected_trace"]), len(xs))
        self.assertEqual(vec["config"]["0,0"]["kind"], "mac")
        self.assertEqual(alu_vec["config"]["0,1"], {"kind": "alu", "op": "SUB", "sel_a": "SAMPLE",
                                                    "sel_b": "W", "const": 0})


class ScaledArrays(unittest.TestCase):
    """The scaled arrays: 2x2 clusters used as a configuration address, the CLUSTER instruction, a streamed SWITCH, a bigger memory."""
    SHAPES = [(2, 4, 2, 8), (4, 2, 2, 8), (2, 6, 2, 8), (4, 4, 4, 9)]

    @staticmethod
    def params(r, c, n, aw):
        return Params(rows=r, cols=c, n_slots=n, mem_aw=aw)

    @staticmethod
    def const(pe, k):
        return AluConfig(AluOp.ADD, Sel.CONST, Sel.ZERO, k)

    @staticmethod
    def play(p, image, extra=60, mac=None):
        chip = Chip(p, mac or [False] * p.n_pe)
        return chip.run([Pins(0)] * 3 + load_pins(image) + [Pins(0)] * extra)

    def test_address_roundtrip(self):
        for r, c, n, aw in self.SHAPES:
            p = self.params(r, c, n, aw)
            seen = set()
            for pe in range(p.n_pe):
                cl, k = p.to_addr(pe)
                self.assertTrue(0 <= cl < p.n_cl and 0 <= k < 4)
                self.assertEqual(p.from_addr(cl, k), pe)
                seen.add((cl, k))
            self.assertEqual(len(seen), p.n_pe)

    def test_clusters_are_2x2_blocks(self):
        p = self.params(4, 4, 2, 8)                       # PE (row, col) = row * 4 + col; cluster 1 is the top-right block
        self.assertEqual({p.to_addr(r * 4 + c)[0] for r in (0, 1) for c in (2, 3)}, {1})
        self.assertEqual({p.to_addr(r * 4 + c)[0] for r in (2, 3) for c in (0, 1)}, {2})
        self.assertEqual([p.to_addr(r * 4 + c)[1] for r in (0, 1) for c in (0, 1)], [0, 1, 2, 3])

    def test_single_cluster_is_unchanged(self):
        for r, c in ((2, 2), (1, 3), (4, 1), (1, 1)):
            p = Params(rows=r, cols=c)
            self.assertFalse(p.multi_cl)
            self.assertEqual([p.to_addr(i) for i in range(p.n_pe)], [(0, i) for i in range(p.n_pe)])
        prog = [LdCtx(1, 3, self.const(3, 5)), Switch([1, 0, 1, 0]), Out(2), End()]
        self.assertEqual(expand(prog, Params(n_slots=2)), prog)

    def test_odd_tilings_are_rejected(self):
        for r, c in ((3, 4), (2, 3), (1, 5), (5, 2)):
            with self.assertRaises(ValueError):
                assemble([End()], Params(rows=r, cols=c))

    def test_assembler_inserts_cluster_only_on_change(self):
        p = self.params(2, 4, 2, 8)
        prog = [LdCtx(1, 0, self.const(0, 1)), LdCtx(1, 1, self.const(1, 2)),      # PEs 0 and 1: cluster 0
                LdCtx(1, 2, self.const(2, 3)),                                       # PE 2: cluster 1
                Out(2), Out(3), Out(0), End()]                                       # PE 3: cluster 1, PE 0: cluster 0 again
        ex = expand(prog, p)
        self.assertEqual([i.n for i in ex if isinstance(i, Cluster)], [1, 0])
        self.assertEqual(decode(assemble(prog, p), p, [False] * 8), ex)

    def test_streamed_switch(self):
        self.assertEqual(sw_bytes(Params()), 1)
        self.assertEqual(sw_bytes(self.params(2, 4, 2, 8)), 2)
        self.assertEqual(sw_bytes(self.params(4, 4, 4, 9)), 5)
        p = self.params(4, 4, 4, 9)
        vec = [(i * 3 + 1) % 4 for i in range(16)]
        img = encode(Switch(vec), p)
        self.assertEqual(len(img), 5)
        back = decode(bytes(img) + bytes(encode(End(), p)), p, [False] * 16)
        self.assertEqual(back[0], Switch(vec))

    def test_cluster_instruction_rules(self):
        with self.assertRaises(ValueError):
            encode(Cluster(1), Params())                  # a single-cluster build has no CLUSTER
        with self.assertRaises(ValueError):
            encode(Reserved(5), self.params(2, 4, 2, 8))    # opcode 5 is CLUSTER there
        self.assertEqual(len(encode(Reserved(5), Params())), 1)   # and stays reserved on the tapeout build

    def test_memory_size(self):
        p = self.params(4, 4, 4, 9)
        prog = [LdCtx(s, pe, self.const(pe, 1)) for s in range(4) for pe in range(16)] + [End()]
        self.assertGreater(len(assemble(prog, p)), 256)    # 256 PEs-slots x 4 bytes + CLUSTER bytes: needs the 512-byte memory
        with self.assertRaises(ValueError):
            assemble(prog, self.params(4, 4, 4, 8))

    def test_bad_cluster_raises_flag_and_blocks_ldctx_out(self):
        p = self.params(2, 4, 2, 8)
        raw = b"".join(bytes(encode(i, p)) for i in [
            Cluster(2), LdCtx(1, 0, self.const(0, 77)), Out(1), Switch([1] * 8), Wait(3), End()])
        outs = self.play(p, raw)
        self.assertEqual(outs[-1].flag, 1)
        self.assertEqual(outs[-1].done, 1)
        self.assertNotIn(77, [o.uo_out for o in outs])

    def test_flag_clean_with_valid_clusters(self):
        p = self.params(4, 4, 4, 9)
        prog = [LdCtx(1, pe, self.const(pe, pe + 1)) for pe in range(16)] + [Switch([1] * 16), Out(15), Wait(4), End()]
        outs = self.play(p, assemble(prog, p), extra=cycles_to_done(program_cycles(prog, p)) + 10)
        self.assertEqual(outs[-1].flag, 0)
        self.assertEqual(outs[-1].uo_out, 16)

    def test_cluster_register_resets_on_load(self):
        p = self.params(2, 4, 2, 8)
        a = assemble([Cluster(1), LdCtx(1, 2, self.const(2, 3)), End()], p)
        b = assemble([LdCtx(1, 0, self.const(0, 9)), Switch([1] * 8), Out(0), End()], p)
        self.assertEqual([i for i in expand([LdCtx(1, 0, self.const(0, 9))], p) if isinstance(i, Cluster)], [])
        chip = Chip(p, [False] * 8)
        outs = chip.run([Pins(0)] * 3 + load_pins(a) + [Pins(0)] * 30 + load_pins(b) + [Pins(0)] * 40)
        self.assertEqual(outs[-1].uo_out, 9)
        self.assertEqual(outs[-1].flag, 0)


if __name__ == "__main__":
    unittest.main()