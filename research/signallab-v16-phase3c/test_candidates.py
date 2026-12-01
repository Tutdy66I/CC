"""Deterministic Phase 3C physics, stability and leakage fixtures."""
import math
import unittest

from ablation import add_source, branch, history, keys, plan_and_hash, seed
from receiver_candidate import blend, dft_weight, regular_coefficient, regular_equalize
from waveform import ACTIVE, Layout, PilotObservation, Truth, simulate, transmit
from receiver import dft_ls, ACTIVE_INDEX


class CandidateCheck(unittest.TestCase):
    def test_zero_noise_matched_and_mismatched(self):
        layout = Layout(8)
        positions = layout.pilots
        bits = (0,) * layout.bits
        for delay, wanted in ((7,1),(13,0)):
            from waveform import pool_pilots
            obs, _, _ = simulate(layout,bits,((0,1+0j),(delay,0.4j)),0)
            p = pool_pilots(obs)
            h = dft_ls(p)
            wk, ratio = dft_weight(p, tuple(h[ACTIVE_INDEX[k]] for k in positions), 2, .03, 1e-20)
            self.assertEqual(wk,wanted)
            self.assertIsNone(ratio)
            other = (0j,) * len(h)
            self.assertIs(blend(h,other,wk),h if wanted else other)

    def test_pilot_residual_monotonicity_and_bounds(self):
        for noise in (5e-324,1e-8,0.01,1,1e200):
            p = PilotObservation(tuple(range(12)),(1+0j,)*12,noise)
            good = dft_weight(p,p.values,2,.03,1e-20)[0]
            poor = dft_weight(p,(0j,)*12,2,.03,1e-20)[0]
            self.assertTrue(0 <= poor <= good <= 1)
        with self.assertRaises(ValueError):
            blend((1j,), (0j,), float("nan"))
        with self.assertRaises(ValueError):
            dft_weight(PilotObservation(tuple(range(12)),(float("nan"),)*12,0.1),(1j,)*12,2,.03,1e-20)

    def test_gain_bound_and_finite_inputs(self):
        for cap in (8,16):
            opt = complex(0,0.5/cap)
            self.assertAlmostEqual(abs(regular_coefficient(opt,0,cap)),cap)
            for gain in (5e-324,1e-16,1e-4,1,1e300):
                y,g,r=regular_equalize(1+2j,complex(gain,gain),0,cap)
                self.assertIsNone(r)
                self.assertLessEqual(g,cap*(1+1e-12))
                self.assertTrue(math.isfinite(abs(y)))
        self.assertEqual(regular_equalize(2,0j,0,8)[-1],"zero-csi")
        self.assertEqual(regular_equalize(2,complex(math.inf,0),0,8)[-1],"nonfinite-csi")
        self.assertEqual(regular_equalize(float("nan"),1j,0,8)[-1],"nonfinite-observation")
        with self.assertRaises(ValueError):
            regular_coefficient(1j,float("nan"),8)

    def test_invariant_qpsk_decisions_and_shared_denominator(self):
        layout=Layout(8)
        bits=tuple(i%2 for i in range(layout.bits))
        obs,truth,_=simulate(layout,bits,((0,1+0.2j),),0)
        _,tx,_=transmit(layout,bits)
        h=truth.csi
        base=branch(layout,obs,truth,tx,(h,0,()))
        reg=branch(layout,obs,truth,tx,(h,0,()),8)
        self.assertEqual((reg["errors"],reg["unknown"],reg["planned_bits"]),
                         (base["errors"],base["unknown"],base["planned_bits"]))
        self.assertEqual(reg["nmse_sse"],base["nmse_sse"])
        changed=Truth(tuple(1-b for b in bits),(1j,)*len(h))
        mutated=branch(layout,obs,changed,tx,(h,0,()),8)
        self.assertEqual(mutated["errors"]+reg["errors"],layout.bits)
        self.assertEqual(mutated["maximum_gain"],reg["maximum_gain"])
        empty=branch(layout,obs,truth,tx,((0j,)*len(ACTIVE),0,()),8)
        self.assertEqual(empty["unknown"],layout.bits)

    def test_scope_and_partition_collision(self):
        plan,_=plan_and_hash()
        self.assertEqual([len(list(keys(plan,d))) for d in ("calibration","evaluation")],[192,768])
        key=next(keys(plan,"calibration"))
        self.assertEqual(len({seed(plan,s,key,r) for s in ("calibration","evaluation")
                             for r in ("taps","payload","noise")}),6)
        previous=history()
        marker={k:"a"*64 for k in previous}
        add_source(previous,marker)
        with self.assertRaisesRegex(ValueError,"overlap"):
            add_source(previous,marker)


if __name__=="__main__":
    unittest.main(verbosity=2)
