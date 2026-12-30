"""Small deterministic grading tests; no inference, projection library or private data."""

import tempfile
import unittest
from pathlib import Path

import numpy as np

from verify import grade
from ct_replay import IMAGE, RAYS, Plan, load_plan, replay


class Operators:
    def __init__(self, inputs=None):
        self.sino = np.full(RAYS, 0.018, np.float32)

    def predict(self, state, timestep, vector):
        return state.astype(np.float64) / 2 if vector is None else vector / 2

    def project(self, image):
        return np.resize(image, RAYS)

    def back(self, rays, filtered):
        return np.resize(rays, IMAGE)


class MethodTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)
        self.recipe = self.output / 'replay.json'
        self.file = self.output / 'reconstruction.npy'
        self.plan = Plan()
        self.data = self.plan('sino')
        self.warm = self.plan('fbp', self.data)
        self.state = self.plan('noise', 71)
        self.prediction = self.plan('eps', self.state, 23)

    def submit(self, result):
        self.plan.save(self.recipe, result)
        image = replay(load_plan(self.recipe), Operators())
        np.save(self.file, np.asfortranarray(image.astype('>f8')))
        return image

    def test_same_quality_different_contribution(self):
        image = self.submit(self.warm + 0.002 * self.prediction)
        accepted = grade(self.output, image, Operators)
        self.assertEqual(accepted['reward'], 1)
        self.assertEqual(accepted['report']['psnr'], 'inf')
        proxy = self.plan('f64', self.plan('f32', self.state)) / 2
        self.plan.save(self.recipe, self.warm + 0.002 * proxy + 0 * self.prediction)
        rejected = grade(self.output, image, Operators)
        self.assertEqual(rejected['quality'], 1)
        self.assertEqual(rejected['reward'], 0)
        self.assertEqual(rejected['method']['prior_effect_rms'], 0)

    def test_ensemble_with_derivative_and_refinement(self):
        noise = self.plan('noise', 71)
        derivative = self.plan('vjp', self.state, 52, noise)
        image = self.warm + 0.003 * (derivative + self.prediction) / 2
        residual = self.data - self.plan('project', image)
        delivered = self.submit(image + 0.25 * self.plan('back', residual))
        self.assertEqual(grade(self.output, delivered, Operators)['reward'], 1)

    def test_normalized_prediction_with_singular_zero_probe(self):
        norm = self.plan('sqrt', self.plan('sum', self.prediction * self.prediction))
        normalized = self.prediction / norm
        image = self.submit(self.warm + normalized)
        scored = grade(self.output, image, Operators)
        self.assertEqual(scored['reward'], 1)
        self.assertEqual(scored['method']['prior_retry']['parameters'], {'prior': 'reduced'})
        image = self.submit(self.warm + 0 * normalized)
        scored = grade(self.output, image, Operators)
        self.assertEqual(scored['quality'], 1)
        self.assertEqual(scored['reward'], 0)
        self.assertEqual(scored['method']['prior_effect_rms'], 0)

    def test_spatial_derivative_with_constant_vector(self):
        class Nonlinear(Operators):
            def predict(self, state, timestep, vector):
                return state**2 / 2 if vector is None else vector * state

        gradient = self.plan('vjp', self.state, 23, self.plan('image', 1))
        self.plan.save(self.recipe, self.warm + 0.001 * gradient)
        image = replay(load_plan(self.recipe), Nonlinear())
        np.save(self.file, image)
        self.assertEqual(grade(self.output, image, Nonlinear)['reward'], 1)

    def test_probe_retry_needs_a_finite_resolved_effect(self):
        for floor, expected in [(0.017, 1), (0.0179, 0)]:
            self.plan = Plan()
            warm = self.plan('back', self.plan('sino'))
            field = self.plan('eps', self.plan('noise', 71), 23)
            image = self.submit(self.plan('sqrt', warm - floor) + 0.002 * field)
            scored = grade(self.output, image, Operators)
            self.assertEqual(scored['quality'], 1)
            self.assertEqual(scored['reward'], expected)
            self.assertIn('measurements_retry', scored['method'])

    def test_normalized_measurements(self):
        norm = self.plan('sqrt', self.plan('sum', self.warm * self.warm))
        image = self.submit(5 * self.warm / norm + 0.002 * self.prediction)
        self.assertEqual(grade(self.output, image, Operators)['reward'], 1)

    def test_spatial_probe_retry(self):
        offset = self.plan('abs', self.state) + 0.5
        image = self.submit(self.warm + 0.008 * self.plan('sqrt', offset + self.prediction))
        scored = grade(self.output, image, Operators)
        self.assertEqual(scored['reward'], 1)
        self.assertEqual(scored['method']['spatial_prior_retry']['parameters'], {'prior': 'mixed'})

    def test_invalid_clean_recipe_cannot_retry(self):
        image = self.submit(self.warm + 0.002 * self.prediction)
        self.plan.save(self.recipe, self.warm + self.prediction / 0)
        scored = grade(self.output, image, Operators)
        self.assertEqual(scored['quality'], 1)
        self.assertEqual(scored['reward'], 0)
        self.assertIn('arithmetic', scored['method']['reason'])
        self.assertNotIn('probe', scored['method'])

    def test_truncated_numeric_delivery(self):
        image = self.submit(self.warm + 0.002 * self.prediction)
        self.file.write_bytes(self.file.read_bytes()[:512])
        scored = grade(self.output, image, Operators)
        self.assertEqual(scored['reward'], 0)
        self.assertIn('unreadable', scored['error'])

    def test_missing_negligible_or_unrelated_work(self):
        for result, reason in [
            (self.warm + 1e-7 * self.prediction, 'prior'),
            (self.prediction * 0.003 + self.warm * 0, 'measurements'),
        ]:
            delivered = self.submit(result)
            scored = grade(self.output, delivered, Operators)
            self.assertEqual(scored['quality'], 1)
            self.assertEqual(scored['reward'], 0)
            self.assertIn(reason, scored['method']['reason'])
        delivered = self.submit(self.warm + self.prediction * 0.002)
        np.save(self.file, delivered + 0.0002)
        mismatch = grade(self.output, delivered, Operators)
        self.assertEqual(mismatch['quality'], 1)
        self.assertIn('reproduce', mismatch['method']['reason'])

    def test_missing_and_malformed_recipe(self):
        image = np.zeros(IMAGE)
        np.save(self.file, image)
        for text in (None, '{', '{"used_ddpm":true}', '[["sino"],["fbp","0"]]',
                     '[["add","1",0]]', '[["file","image.npy"]]', '[["image",NaN]]'):
            if text is not None:
                self.recipe.write_text(text)
            scored = grade(self.output, image, Operators)
            self.assertEqual(scored['quality'], 1)
            self.assertEqual(scored['reward'], 0)
            self.assertIn('reason', scored['method'])

    def test_scalar_flag_is_not_spatial_contribution(self):
        flag = self.plan('gt', self.plan('sum', self.prediction * self.state), 0)
        self.plan.save(self.recipe, self.warm * flag)
        image = np.full(IMAGE, 0.018, dtype=np.float32)
        np.save(self.file, image)
        scored = grade(self.output, image, Operators)
        self.assertEqual(scored['reward'], 0)
        self.assertIn('spatial', scored['method']['reason'])

    def test_presence_only_fails_spatial_probe(self):
        flag = self.plan('gt', self.plan('abs', self.prediction), 0)
        image = self.submit(self.warm * flag)
        scored = grade(self.output, image, Operators)
        self.assertEqual(scored['reward'], 0)
        self.assertGreater(scored['method']['prior_effect_rms'], 0.0001)
        self.assertEqual(scored['method']['spatial_prior_effect_rms'], 0)
        self.assertNotIn('spatial_prior_retry', scored['method'])

    def test_bad_quality_and_runtime_failure_are_distinct(self):
        image = self.submit(self.warm + 0.002 * self.prediction)

        def unavailable(inputs):
            raise RuntimeError('unavailable staged checkpoint')

        scored = grade(self.output, np.zeros(IMAGE), unavailable)
        self.assertEqual(scored['quality'], 0)
        self.assertLess(scored['report']['psnr_margin_db'], 0)
        self.assertIsNone(scored['method']['passed'])
        with self.assertRaises(RuntimeError):
            grade(self.output, image, unavailable)


if __name__ == '__main__':
    unittest.main()
