"""Offline grading regressions; no QE or BerkeleyGW process is started."""

import itertools
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import score_silicon_gw as scorer
import silicon_gates as gates


ORIGIN = (0.0, 0.0, 0.0)
POINTS = {ORIGIN: {}, (0.0, 0.0, 0.25): {}}
FINE = {(index / 20, 0, index / 20): {(1, 4): (), (1, 5): ()} for index in range(11)}
INTERP = {"matched_coarse_bands": [1, 1], "matched_scheme": "default"}


def inputs():
    pw = ("&control\n calculation='bands', prefix='si', outdir='./tmp'\n/\n"
          "&system\n nat=2, ibrav=2, celldm(1)=10.26, ecutwfc=25, nbnd=40\n/\n"
          "ATOMIC_SPECIES\nSi 28 Si.UPF\nATOMIC_POSITIONS crystal\nSi 0 0 0\nSi .25 .25 .25\nK_POINTS ")
    converter = ("&input_pw2bgw\n prefix='si', outdir='tmp/', wfng_flag=.true., "
                 "wfng_kgrid=.true., wfng_nk1=4, wfng_nk2=4, wfng_nk3=4, wfng_dk3=0\n/")
    return {
        "qe/scf.in": pw.replace("'bands'", "'scf'") + "automatic\n4 4 4 1 1 1",
        "qe/bands.in": pw + "crystal\n2\n0 0 0 1\n0 0 .25 1",
        "qe/q.in": pw + "crystal\n2\n0 0 .001 1\n0 0 .251 1",
        "qe/path.in": pw + "crystal_b\n2\n0 0 0 10\n.5 0 .5 1",
        "converter/grid.in": converter,
        "converter/q.in": converter.replace("dk3=0", "dk3=4d-3"),
        "converter/fine.in": converter.replace("kgrid=.true.", "kgrid=.false."),
        "epsilon.inp": "epsilon_cutoff 1D1\nbegin qpoints\n0 0 1d-3 1 1\n0 0 1d0 4D0 0\nend",
        "sigma.inp": "begin kpoints\n0d0 0D0 0 1d0\n0 0 1d0 4D0\nend",
        "inteqp.inp": "\n".join(f"number_{kind}_bands_{mesh} 1" for kind in ("val", "cond")
                                for mesh in ("coarse", "fine")),
    }


def variants(decks):
    pair, = gates.recompute_settings(decks, POINTS, g0w0=True)
    return gates.band_variants(pair, gates.wfn_pairs(decks, 25), pair["qgrid"], ORIGIN, [])


class DensePathTests(unittest.TestCase):
    def setUp(self):
        self.keys = [(round(gates.GAMMA_X_BOHR * index / 152, 6), 0., 0.) for index in range(153)]
        self.keys += [(0.2, 0.2, index / 1000) for index in range(193)]
        self.rows = [(band, key, float(band), band + 0.5) for key in self.keys for band in range(1, 9)]
        self.calls = []
        self.enterContext(patch.object(subprocess, "run", side_effect=self.fake_pw))

    def fake_pw(self, argv, *, cwd, stdout, env, timeout, **kwargs):
        self.assertEqual(argv[:4], [str(gates.QE_ROOT / 'bin/mpirun'), '-np', '4', str(gates.QE_ROOT / 'bin/pw.x')])
        for variable in ('OMP_NUM_THREADS', 'OMP_THREAD_LIMIT', 'OPENBLAS_NUM_THREADS',
                         'OPENBLAS_DEFAULT_NUM_THREADS', 'MKL_NUM_THREADS'):
            self.assertEqual(env[variable], '1')
        name = Path(argv[-1]).stem
        points = []
        if name != 'scf':
            card = (cwd / argv[-1]).read_text().split('K_POINTS ')[1].splitlines()
            points = [line.rsplit(' ', 1)[0] for line in card[2:] if line.strip()]
            self.assertEqual(len(points), int(card[1]))
            eigenvalues = ' '.join(str(band / gates.HARTREE_EV) for band in range(1, 11))
            states = ''.join(f'<ks_energies><k_point>{point}</k_point><eigenvalues>{eigenvalues}</eigenvalues>'
                             '</ks_energies>' for point in points)
            schema = cwd / 'tmp/si.save/data-file-schema.xml'
            schema.parent.mkdir(parents=True, exist_ok=True)
            schema.write_text(f'<root><output><band_structure>{states}</band_structure></output></root>')
        flags = ['-nk', '4'] if name in ('bands', 'fine') and len(points) >= 4 else []
        self.assertEqual(argv[4:], flags + ['-in', name + '.in'])
        self.calls.append((name, len(points), timeout))
        stdout.write('JOB DONE')
        return subprocess.CompletedProcess(argv, 0)

    def test_reference_and_first_tight_path(self):
        report = {}
        settings = [(35., gates.VERIFIER_SCF_CARD)]
        metrics = gates.band_metrics(self.rows)
        self.assertEqual(gates.dft_gate(self.rows, metrics, Path('.'), report, settings), settings[0])
        self.assertEqual(report['gamma_x_points'], 153)
        self.assertEqual(report['lda_reference']['rows_compared'], 2768)
        self.assertEqual(self.calls, [('scf', 0, 900), ('bands', 346, 1800), ('scf', 0, 900), ('bands', 116, 1160)])
        self.assertEqual(report['lda_agent']['matched']['rows_compared'], 116 * 8)
        for index, delta, tolerance in ((344, .151, '0.15'), (345, .031, '0.03')):
            changed = self.rows.copy()
            changed[index * 8 + 7] = (8, self.keys[index], 8 + delta, 8.5)
            with self.assertRaisesRegex(gates.Fail, f'band 8.*tolerance {tolerance}'):
                gates.dft_gate(changed, metrics, Path('.'), {}, settings)

    def test_launch_caps_and_reference_timeout(self):
        for count, expected in ((1, 900), (150, 1500), (400, 1800)):
            gates.verifier_lda(gates.np.zeros((count, 3)), 8, Path('.'))
            self.assertEqual(self.calls[-1], ('bands', count, expected))
        with patch.object(gates.time, 'monotonic', side_effect=[0, 0, 290, 290]):
            gates.verifier_lda(gates.np.array(self.keys), 8, Path('.'), later_deadline=420)
        self.assertEqual(self.calls[-2:], [('scf', 0, 300), ('bands', 346, 130)])
        with patch.object(gates, 'time_left', side_effect=[91, 37]):
            gates.verifier_lda(gates.np.array(self.keys), 8, Path('.'))
        self.assertEqual(self.calls[-2:], [('scf', 0, 91), ('bands', 346, 37)])
        with patch.object(gates, 'time_left', side_effect=[10, 0]):
            with self.assertRaisesRegex(RuntimeError, 'bands.in.*no DFT comparison'):
                gates.dft_gate(self.rows, gates.band_metrics(self.rows), Path('.'), {})
        self.assertEqual(self.calls[-1], ('scf', 0, 10))

    def test_interpolation_path_and_complete_comparison(self):
        signal = {'file': 'eqp1.dat', 'kpoints': {key: {(1, 4): (4, 4.5), (1, 5): (5, 5.5)} for key in POINTS}}
        candidate = (1, 1, ())
        def fake_tool(argv, **kwargs):
            if Path(argv[0]).name != 'inteqp.cplx.x':
                return self.fake_pw(argv, **kwargs)
            table = ''.join(f'1 {band} {key[0]} {key[1]} {key[2]} {emf} {eqp}\n'
                            for band, key, emf, eqp in self.rows if band in (4, 5))
            (kwargs['cwd'] / 'bandstructure.dat').write_text(table)
            return subprocess.CompletedProcess(argv, 0)

        report = {}
        with patch.object(subprocess, 'run', side_effect=fake_tool), patch.object(gates, '_pw2bgw'):
            gates.qp_interpolation_gate([signal], self.rows, inputs(), Path('.'), report)
        self.assertEqual(self.calls, [('scf', 0, 900), ('coarse', 2, 900), ('fine', 346, 1800)])
        self.assertEqual(report['qp_interpolation']['candidates'][0]['rows_compared'], 692)
        corrections = {key: {4: .5, 5: .5} for key in self.keys}
        with patch.object(gates, 'verifier_qp_interpolation', return_value={candidate: corrections}):
            corrections[self.keys[-1]][5] += .031
            with self.assertRaisesRegex(gates.Fail, 'tolerance 0.03'):
                gates.qp_interpolation_gate([signal], self.rows, inputs(), Path('.'), {})
            del corrections[self.keys[-1]][5]
            with self.assertRaisesRegex(gates.Fail, 'covers all 692'):
                gates.qp_interpolation_gate([signal], self.rows, inputs(), Path('.'), {})


class RevisionTests(unittest.TestCase):
    def test_native_numbers_and_coverage(self):
        decks = inputs()
        self.assertEqual(gates._deck_kpoints(decks["sigma.inp"]), list(POINTS))
        self.assertEqual(gates._deck_qgrid(decks["epsilon.inp"]), 4)
        for divisor in ("0", "5", "nan", "bad"):
            changed = dict(decks, **{"sigma.inp": decks["sigma.inp"].replace("4D0", divisor)})
            self.assertFalse(gates.recompute_settings(changed, POINTS, g0w0=True))

    def test_default_independent_of_layout_and_other_calculations(self):
        decks = inputs()
        larger = decks["qe/bands.in"].replace("nbnd=40", "nbnd=72")
        for field, replacement in (("'si'", "'other'"), ("./tmp", "other"), (".25", ".2"),
                                   ("ecutwfc=25", "ecutwfc=50")):
            decks["converter/test.in"] = larger.replace(field, replacement)
            for layout in (decks, {key.replace('qe/', 'converter/pw_'): body for key, body in decks.items()}):
                entry, = variants(layout)
                self.assertEqual(entry["default_candidates"], {"epsilon": [39], "sigma": [39]})
        decks["converter/test.in"] = larger
        self.assertEqual([gates._value(pair["sigma"], "number_bands") for pair in variants(decks)[:2]], [39, 71])
        del decks["converter/grid.in"]
        self.assertFalse(variants(decks))

    def test_checks_only_and_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(scorer.score(root, root)[0], 0)
            (root / "checks_only").mkdir()
            (root / "checks_only" / "sigma.inp").write_text("test")
            (root / "sigma.inp").write_text("production")
            self.assertEqual(gates.decks(root), {"sigma.inp": "production"})

    def test_production_coverage_and_cutoffs(self):
        decks = inputs()
        coords = [' '.join(str(value / 4) for value in point) + ' 1' for point in itertools.product(range(4), repeat=3)]
        decks['qe/bands.in'] = decks['qe/bands.in'].split('K_POINTS')[0] + 'K_POINTS crystal\n64\n' + '\n'.join(coords)
        regular = [' '.join(map(str, point)) + ' 4 0' for point in itertools.product(range(4), repeat=3) if any(point)]
        decks['epsilon.inp'] = 'epsilon_cutoff 10\nbegin qpoints\n0 0 .001 1 1\n' + '\n'.join(regular) + '\nend'
        matched = dict(variants(decks)[0], grid=4, shift=ORIGIN)
        setting = gates.scf_settings(decks)[0]
        self.assertTrue(gates.production_handoff(decks, setting, matched, 4, INTERP, FINE)["complete"])
        for name, role in (("qe/scf.in", "scf"), ("qe/bands.in", "sigma_inner"),
                           ("qe/q.in", "epsilon_wfnq"), ("converter/grid.in", "inteqp_coarse"),
                           ("qe/path.in", "inteqp_fine"), ("inteqp.inp", "inteqp")):
            missing = dict(decks)
            del missing[name]
            self.assertIn(role, gates.production_handoff(missing, setting, matched, 4, INTERP, FINE)["missing"])
        for name, wrong, role in (
            ('qe/path.in', decks['qe/path.in'].replace('0 0 0 10', '0 0 0 9'), 'inteqp_fine'),
            ('epsilon.inp', inputs()['epsilon.inp'], 'epsilon'),
            ('epsilon.inp', decks['epsilon.inp'].replace('0 0 .001', '0 .001 0'), 'epsilon_wfnq'),
            ('qe/bands.in', inputs()['qe/bands.in'], 'sigma_inner'),
            ('inteqp.inp', decks['inteqp.inp'].replace('fine 1', 'fine 2'), 'inteqp'),
        ):
            wrong_decks = dict(decks, **{name: wrong})
            self.assertIn(role, gates.production_handoff(wrong_decks, setting, matched, 4, INTERP, FINE)['missing'])
        self.assertTrue(gates.benchmark_diagnostics(matched)["eligible"])
        matched.update(epsilon=["epsilon_cutoff 4", "number_bands 16"], sigma=["number_bands 16"])
        result = gates.benchmark_diagnostics(matched)
        self.assertFalse(result["eligible"])
        self.assertEqual(len(result['problems']), 4)

    def test_benchmark_bounds_on_each_stage(self):
        pair = dict(variants(inputs())[0], grid=4)
        for dielectric, screened, epsilon, sigma, valid in (
            (10, 10, 32, 32, True), (12, 10, 37, 39, True), (10, 0, 400, 400, True),
            (10, 9, 39, 39, False), (9, 9, 39, 39, False), (10, 10, 31, 39, False), (10, 10, 39, 31, False)
        ):
            pair.update(epsilon=[f'epsilon_cutoff {dielectric}', f'number_bands {epsilon}'],
                        sigma=[f'screened_coulomb_cutoff {screened}', f'number_bands {sigma}'])
            self.assertEqual(gates.benchmark_diagnostics(pair)['eligible'], valid)

    def test_stage_credit_and_plot_deduction(self):
        for complete, plot, expected in ((True, True, 1), (True, False, .99), (False, True, .95), (False, False, .94)):
            values = dict.fromkeys(scorer.WEIGHTS, 1)
            values['production_handoff'] = float(complete)
            report = {'plot': {'valid_format': plot}}
            self.assertEqual(scorer._finish(values, report, dft=True, gw=True)[0], expected)
            self.assertEqual(report['physics_score_before_orbit_rounding'], .95)
            self.assertEqual(scorer._finish(values, report, dft=True, gw=False)[0], .35)
            self.assertEqual(scorer._finish(values, report, dft=False, gw=False)[0], 0)

    def test_fine_table_consistency(self):
        table = b'1 4 0 0 0 0 -.3 -.3\n1 5 0 0 0 .5 .8 .3\n'
        fine = {ORIGIN: {(1, 4): (0, -.3), (1, 5): (.5, .8)}}
        report = {}
        rows = gates.parse_band_table(table, 'bandstructure.dat', report)
        gates.inteqp_eqp_gate(fine, rows, inputs(), report)
        self.assertEqual(report['inconsistent_table_rows'], 0)
        self.assertEqual(report['inteqp_eqp']['extra_eqp_rows'], 0)
        gates.parse_band_table(table.replace(b'.8 .3', b'.8 .2'), 'bandstructure.dat', report)
        self.assertEqual(report['inconsistent_table_rows'], 1)
        fine[ORIGIN][1, 6] = (1, 1.2)
        gates.inteqp_eqp_gate(fine, rows, inputs(), report)
        self.assertEqual(report['inteqp_eqp']['extra_eqp_rows'], 1)
        with self.assertRaises(gates.Fail):
            gates.inteqp_eqp_gate(fine, rows[:1], inputs(), report)

    def test_dynamic_methods_and_parts(self):
        for mode in (1, 2, 3):
            decks = inputs()
            decks["sigma.inp"] = f"frequency_dependence {mode}\n" + decks["sigma.inp"]
            decks["epsilon.inp"] = f"frequency_dependence {0 if mode == 1 else mode}\n" + decks["epsilon.inp"]
            decks["sigma_test.inp"] = "frequency_dependence -1\n" + inputs()["sigma.inp"]
            self.assertEqual(len(variants(decks)), 1)
        decks = inputs()
        decks["sigma.inp"] = "screened_coulomb_cutoff 10.0\nbegin kpoints\n0 0 0 1\nend"
        decks["sigma_2.inp"] = "screened_coulomb_cutoff 1d1\nbegin kpoints\n0 0 1 4\nend"
        self.assertEqual(len(variants(decks)[0]["sigma_parts"]), 2)
        decks["sigma_2.inp"] += "\necs .5d0"
        self.assertFalse(gates.recompute_settings(decks, POINTS, g0w0=True))

    def test_invalid_method_does_not_reach_recompute(self):
        for keyword in ("frequency_dependence -1", "frequency_dependence 0", "eqp_corrections", "cvfit 0 0 0 .5 0 0"):
            decks = inputs()
            decks["sigma.inp"] += "\n" + keyword
            if keyword.endswith("-1"):
                del decks["epsilon.inp"]
            sig = {"report": {}, "kpoints": POINTS, "file": "eqp1.dat"}
            with patch.object(gates, "SigmaRecompute", side_effect=AssertionError), self.assertRaises(gates.Fail):
                gates.sigma_recompute_gate([sig], decks, Path('.'), {}, (25, ''), g0w0=True)
        reward, _ = scorer._finish(dict.fromkeys(scorer.WEIGHTS, 1), {}, dft=True, gw=False)
        self.assertEqual(reward, 0.35)

    def test_recompute_records_only_the_matching_default(self):
        decks = inputs()
        decks['qe/other.in'] = decks['qe/bands.in'].replace('nbnd=40', 'nbnd=36')
        rows = {band: {"Emf": 0., "Eqp1": .5} for band in (4, 5)}
        sig = {"report": {}, "file": "eqp1.dat", "kpoints": POINTS, "blocks": dict.fromkeys(POINTS, rows)}
        matrix = gates.crystal_map(decks)
        report = {}

        def recorded(entry, shift, points, band_range):
            correct = gates._value(entry['sigma'], 'number_bands') == 39
            return [(point, 1, rows if correct else {4: {"Emf": 0., "Eqp1": .2}}) for point in points]

        with patch.object(gates, "SigmaRecompute") as backend:
            backend.return_value.grid = [tuple(point @ matrix) for point in POINTS]
            backend.return_value.sigma.side_effect = recorded
            gates.sigma_recompute_gate([sig], decks, Path('.'), report, (25, ''), g0w0=True)
        result, = report['sigma_recompute']
        self.assertIn('problem', result['attempts'][0])
        self.assertEqual(gates.benchmark_diagnostics(result['matched'])['number_bands'], {'sigma': 39, 'epsilon': 39})

    def test_unrelated_eligible_deck_does_not_validate_cheap_log(self):
        decks = inputs()
        decks['sigma.inp'] += '\nnumber_bands 16'
        decks['sigma_test.inp'] = inputs()['sigma.inp'] + '\nnumber_bands 39'
        rows = {band: {'Emf': 0., 'Eqp1': .5} for band in (4, 5)}
        sig = {'report': {}, 'file': 'eqp1.dat', 'kpoints': POINTS, 'blocks': dict.fromkeys(POINTS, rows)}
        report = {}
        with patch.object(gates, 'SigmaRecompute') as backend:
            backend.return_value.grid = [tuple(point @ gates.crystal_map(decks)) for point in POINTS]
            backend.return_value.sigma.return_value = [(ORIGIN, 1, {4: {'Emf': 0., 'Eqp1': .2}})]
            with self.assertRaises(gates.Fail):
                gates.sigma_recompute_gate([sig], decks, Path('.'), report, (25, ''), g0w0=True)
        result, = report['sigma_recompute']
        self.assertIn('minimum 32', result['dropped'][0])
        self.assertEqual([attempt['sigma_inp'] for attempt in result['attempts']], ['sigma_test.inp'])
        self.assertNotIn('matched', result)

    def test_periodic_edges_and_direct_gap_control(self):
        for translation in ((0, 0, 0), (2, 0, -2), (1, -1, 1)):
            gamma = tuple(value * gates.GAMMA_X_BOHR for value in translation)
            for fraction in (0.70, 0.85, 0.95, 0, 1):
                minimum = (gamma[0], gamma[1] - fraction * gates.GAMMA_X_BOHR, gamma[2])
                rows = [(4, gamma, 0, 0), (5, minimum, .6, 1.2)]
                metrics = gates.band_metrics(rows)
                self.assertEqual(gates.topology_score(metrics), 1 if 0 < fraction < 1 else .5)
                self.assertEqual(metrics['gap_opening_ev'], .6)
                self.assertAlmostEqual(gates.gamma_x_position(minimum), fraction)
                self.assertEqual(gates._gamma_table_corrections(rows)[4], [0])
        self.assertFalse(gates.table_gamma((0, gates.GAMMA_X_BOHR, 0)))

    def test_correlation_sum_and_independent_qp_check(self):
        row = {"SX-X": 3., "CH": -2., "Emf": 0., "Eqp1": .5}
        other = dict(row, **{"SX-X": 3.1, "CH": -2.1})
        self.assertLess(max(gates._row_deviations({4: row}, {4: other}))[0], gates.SIGMA_RECOMPUTE_MATCH)
        for quantity in ("Eqp1", "CH"):
            changed = dict(other, **{quantity: other[quantity] + .1})
            self.assertGreater(max(gates._row_deviations({4: row}, {4: changed}))[0], gates.SIGMA_RECOMPUTE_MATCH)


if __name__ == "__main__":
    unittest.main()
