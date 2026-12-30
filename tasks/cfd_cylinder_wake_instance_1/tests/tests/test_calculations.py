import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cwb_eval.calculations import calculate, numeric_literal
from cwb_eval.dictionaries import CORE_INPUTS, copy_inputs, inputs_are_safe, tokens
from cwb_eval.s1 import foamdict


EXPRESSIONS = {
    '0.001': .001,
    '1.0/1000.0': .001,
    '(2e-3 + 1e-3)/3.0': .001,
    'Foam::sqrt(1e-6)': .001,
    'std::pow(10.0, -3.0)': .001,
    'std::min(0.001, 0.002)': .001,
    '(2147483648/2147483648.0)*0.001': .001,
    '(-2147483648 * 2)/(-4294967296.0)*0.001': .001,
    'Foam::min(1, 2.0)/1000': .001,
    'sqr(0.1)/10.0': .001,
    '1/1000': 0,
    '-7/3': -2,
    '-7%3': -1,
    '2*constant::mathematical::pi': 2 * 3.141592653589793,
    '(2 > 1) ? 0.001 : 0.0005': .001,
    '2 < 1 ? 0.0005 : 0.001': .001,
    'false ? 0.5 : true ? 0.001 : 0.002': .001,
    'true ? false ? 0.5 : 0.001 : 0.002': .001,
    '(false ? 1 : 2) == 2 ? 0.001 : 0.002': .001,
    'std::min(true ? 0.001 : 0.002, 0.003)': .001,
    '(true ? 1 : 2.0)/1000': .001,
    '(false ? 2.0 : 1)/1000': .001,
    '(true ? 1 : 2147483648) * 2147483648 / 2147483648.0 / 1000': .001,
    '(true ? true : false)/1000': 0,
    '(true ? true : 0.0)/1000': .001,
    'true ? 0.001 : 1/0': .001,
    'false ? sqrt(-1.0) : 0.001': .001,
    'false && 1/0': False,
    'true || 1/0': True,
    'false || 2': True,
    '!0': True,
    '!2': False,
    '!!-2': True,
    '1 + 2 < 4 == true && 3 != 4 || false': True,
    '3 > 2 > 1': False,
    '3 > 2 == 1': True,
    '0 == 2 < 1': True,
    '1 < 2 == 3 < 4': True,
    '2 <= 2 && 3 >= 2 && 1 != 2': True,
    'true and not false or false': True,
    '1 and 2': True,
    '2 not_eq 3': True,
    '(true + true)/2': 1,
    '+true': 1,
    '-true': -1,
    '3 & 1 == 1': 1,
    '1 | 2 ^ 3 & 4': 3,
    '(1 << 3) >> 2': 2,
    '1 << 31': -2147483648,
    '-1 >> 1': -1,
    '~0': -1,
    '010': 8,
    'mag(true ? vector(3,4,0) : vector(0,0,0))': 5,
    'abs(true)/2': 0,
    '(true ? 1 : std::pow(2,3))/1000': .001,
    'std::min(true ? 1 : 2.0, 3.0)/1000': .001,
    'std::sqrt(1)': 1,
    'true': True,
    'false': False,
    'std::min(true, false)': False,
    'floor(1)/1000': .001,
    'ceil(1)/1000': .001,
    '1.0/1000L': .001,
    '1.0/1000U': .001,
    '1.0/0x3e8': .001,
    '1.0/01750': .001,
    '1.0/0b1111101000': .001,
    "1.0/1'000": .001,
    '1.0/1000ULL': .001,
    '1.0/0X3E8l': .001,
    '1.0/01750uL': .001,
    '4294967295U + 1': 0,
    '0xffffffff + 1': 0,
    '0xffffffffffffffff + 1': 0,
    '-1U': 4294967295,
    '~0U': 4294967295,
    '1U << 31': 2147483648,
    '2U << 31': 0,
    '0x80000000 >> 31': 1,
    '-1 < 1U': False,
    '-1L < 1U': True,
    '-1LL < 1UL': False,
    '4294967295U + 1L': 4294967296,
    '(true ? -1 : 1U) > 0': True,
    '(true ? -1L : 1U) > 0': False,
    '(true ? -1LL : 1UL) > 0': True,
    '(-1 / 2U)': 2147483647,
    '(-1 % 2U)': 1,
    '4294967295U * 4294967295U': 1,
    'std::min(2U, 1U)': 1,
    'std::min(1L, 2L)/2': 0,
    'std::min(1LL, 2LL)/2.0': .5,
    'int(0xffffffffU)': -1,
    'label(2147483648)': -2147483648,
    'int(-2147483648.5)': -2147483648,
    '(1L << 63) < 0': True,
    '(1UL << 63) > 0': True,
    '1UL << 63 >> 63': 1,
    'double((~0ULL)/18446744073709551615ULL)': 1,
    'double(0xffffffffffffffffULL - 18446744073709551615ULL)': 0,
    'abs(1U)': 1,
    'abs(4294967295U)': 1,
    'abs(18446744073709551615UL)': 1,
    'abs(4294966296LL)': 1000,
    '1.0/abs(4294966296U)': .001,
    'abs(-0.5)': 0,
    'std::abs(-0.5)': .5,
    'min(1L, 2)': 1,
    'min(1UL, 2U)': 1,
    'min(true, false)': 0,
}
DANGEROUS = (
    'system("id")', 'std::system(0)', 'getenv("HOME")', 'fopen("/etc/passwd","r")',
    'std::ifstream("/etc/passwd")', 'socket(2,1,0)', '([](){return 0.001;})()',
    '__import__("os").system("id")', 'open("secret").read()',
    '$<scalar>{/private/answer!value}', '$otherFile!value', '${HOME}',
    '1; system(0)', '0.001 << 0', '1e309', 'pow(10.0, 10000.0)', 'sqrt(-1)',
    '1/0', 'True', '++1', '--1', '1_000', '0.00_1', '1**2', '1//2',
    'min(1,2,3)', 'calc_pi', 'calc_reference_0',
    'std::vector(1,2,3)', 'std::scalar(0.001)', 'Foam::double(0.001)',
    'std::min(1, 0.001)', 'std::max(0.001, 0)',
    '2147483647+1', '2147483647*2', 'label(2147483648.0)', 'std::min(1, 2147483648)',
    '9223372036854775807+1', 'sqr(65536)',
    'true ? 0.001 : system(0)', 'false && socket(2,1,0)',
    'true || fopen(0,0)', 'false ? getenv(0) : 0.001',
    'true ? 0.001 : std::min(1, 2.0)', 'true ? 1 : vector(0,0,0)',
    'vector(0,0,0) ? 1 : 0', 'vector(0,0,0) && true',
    'true ? 1 : (1.0 % 2)', 'true ? 1 : unknown',
    'true ? 1/0 : 0.001', 'true && 1/0', 'false || sqrt(-1)',
    '1 if True else 2', 'true ? 1', 'true ? : 1',
    '1 ? 2 : 3 : 4', '1 < < 2', '1 <= = 2',
    'true ? 1e309 : 0', '1 << 32', '1 >> -1', '1 = 1',
    'false ? sqrt(-1) : 0.001', 'true ? 0.001 : Foam::sin(1)',
    '2 << 31', '-1 << 1',
    'std::min(1L, 1LL)', 'std::min(1UL, 1ULL)', 'std::min(1, 1U)',
    'std::min(1LL, 1UL)', 'std::abs(1U)', 'std::abs(1UL)',
    '1uU', '1000lL', '1000Ll', '1LLL', '0x', '0b102', '09', '0xg',
    "1''000", "'1000", "1000'", "0x'3e8", '1000_suffix',
    '18446744073709551616ULL', '0x10000000000000000',
    '9223372036854775807L+1', '1U << 32', '1UL << 64',
    '(-9223372036854775807LL-1)/-1', '1U/0U',
    'true ? 0.001 : std::min(1UL, 1ULL)', 'true ? 0.001 : system(1000U)',
    '1000LL', '1000ULL', 'sqr(2)', 'sqr(2L)', 'sqr(2U)', 'sqr(2ULL)',
    'min(1U, 2)', 'max(-1, 2U)', 'min(1L, 2U)', 'min(1LL, 2LL)',
    '1.0/min(1000ULL, 2000ULL)', 'Foam::abs(1U)', 'abs(2147483648U)',
    'true ? 0.001 : sqr(2U)', 'min(true, 1U)', 'min(1U, 2.0)',
)


def write_case(root, control):
    root.mkdir(parents=True, exist_ok=True)
    for relative in CORE_INPUTS:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('FoamFile { version 2.0; format ascii; class dictionary; object input; }\nvalue 0;\n')
    (root / 'system/controlDict').write_text(control)
    return root


class CalculationTests(unittest.TestCase):
    def test_integer_suffix_and_radix_class(self):
        suffixes = ('', 'u', 'U', 'l', 'L', 'll', 'LL', 'ul', 'uL', 'Ul', 'UL',
                    'lu', 'lU', 'Lu', 'LU', 'ull', 'uLL', 'Ull', 'ULL',
                    'llu', 'llU', 'LLu', 'LLU')
        for digits in ('1000', '0x3e8', '0X3E8', '01750', '0b1111101000',
                       "1'000", "0x3'e8", "01'750", "0b11'1110'1000"):
            for suffix in suffixes:
                with self.subTest(digits=digits, suffix=suffix):
                    self.assertEqual(calculate(f'1.0/{digits}{suffix}'), '0.001')

    def test_literal_types_preserve_rank_and_signedness(self):
        for spelling, kind in (
            ('1', ('int', 32, 1)), ('1U', ('uint', 32, 1)),
            ('1L', ('int', 64, 2)), ('1LL', ('int', 64, 3)),
            ('1UL', ('uint', 64, 2)), ('1ULL', ('uint', 64, 3)),
            ('2147483648', ('int', 64, 2)), ('0x80000000', ('uint', 32, 1)),
            ('0x100000000', ('int', 64, 2)), ('0x8000000000000000', ('uint', 64, 2)),
            ('4294967296U', ('uint', 64, 2)), ('0x8000000000000000LL', ('uint', 64, 3)),
        ):
            with self.subTest(spelling=spelling):
                self.assertEqual(numeric_literal(spelling).kind, kind)

    def test_integer_literals_keep_dictionary_context_and_source_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = write_case(root / 'original', 'step 0.002;\n#include "step.inc"\n')
            original = 'deltaT #calc "$step / (true ? 2UL : 0x2)";\n'
            (case / 'system/step.inc').write_text(original)
            self.assertTrue(copy_inputs(case, root / 'copy'))
            self.assertEqual((root / 'copy/system/step.inc').read_text(), 'deltaT 0.001;\n')
            self.assertEqual((case / 'system/step.inc').read_text(), original)

    def test_conditional_common_type_survives_calls_and_nesting(self):
        for expression, expected in (
            ('abs(true)/2', '0'),
            ('std::min(true ? 1 : 2.0, 3.0)/1000', '0.001'),
            ('(false ? 0 : (true ? 1 : 2.0))/1000', '0.001'),
            ('(true ? 1 : std::pow(2, 3))/1000', '0.001'),
            ('vector(3,4,0) == vector(3,4,0) ? 0.001 : 0.002', '0.001'),
        ):
            with self.subTest(expression=expression):
                self.assertEqual(calculate(expression), expected)

    def test_conditionals_resolve_local_typed_references_and_includes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = write_case(root / 'original', 'flag 2; step 0.002;\n#include "step.inc"\n')
            (case / 'system/step.inc').write_text('deltaT #calc "$<label>flag >= 2 && $step > 0 ? $step / 2.0 : 0.0005";')
            self.assertTrue(copy_inputs(case, root / 'copy'))
            self.assertEqual((root / 'copy/system/step.inc').read_text(), 'deltaT 0.001;')

    def test_conditional_reader_propagates_environment_failures(self):
        with tempfile.TemporaryDirectory() as directory:
            case = write_case(Path(directory), 'deltaT #calc "(2 > 1) ? 0.001 : 0.0005";')
            for failure in (FileNotFoundError('foamDictionary missing'),
                            subprocess.TimeoutExpired('foamDictionary', 60)):
                with self.subTest(failure=str(failure)), patch('cwb_eval.s1.foam.foam_env', return_value={}), \
                        patch('cwb_eval.s1.subprocess.run', side_effect=failure):
                    with self.assertRaises(type(failure)):
                        foamdict(case, 'system/controlDict', 'deltaT')
            result = subprocess.CompletedProcess([], 127, '', 'error while loading shared libraries')
            with patch('cwb_eval.s1.foam.foam_env', return_value={}), \
                    patch('cwb_eval.s1.subprocess.run', return_value=result):
                with self.assertRaises(RuntimeError):
                    foamdict(case, 'system/controlDict', 'deltaT')

    def test_scalar_native_arithmetic_semantics(self):
        for expression, expected in EXPRESSIONS.items():
            with self.subTest(expression=expression):
                if type(expected) is bool:
                    self.assertEqual(calculate(expression), str(expected).lower())
                else:
                    self.assertAlmostEqual(float(calculate(expression)), expected, places=15)

    def test_scoped_typed_and_chained_numeric_references(self):
        prefix = tokens('base 0.002; alias $base; params { divisor 2; } local { base 0.004;')
        for expression, expected in (
            ('$base/2.0', None),
            ('$base / 4.0', .001),
            ('($!base)/2.0', .001),
            ('$../base * 0.5', .001),
            ('$alias / $params/divisor', .001),
            ('$<label>params/divisor / 3', 0),
            ('$<scalar>{params/divisor} / 2.0', 1),
        ):
            with self.subTest(expression=expression):
                if expected is None:
                    with self.assertRaises((ValueError, SyntaxError)):
                        calculate(expression, prefix)
                else:
                    self.assertAlmostEqual(float(calculate(expression, prefix)), expected)
        prefix = tokens('velocity (3 4 0);')
        self.assertEqual(calculate('mag($<vector>velocity)', prefix), '5')
        self.assertEqual(calculate('0.5*$<vector>velocity', prefix), '(1.5 2 0)')
        self.assertEqual(calculate('vector(1, 2, 3) + vector(4, 5, 6)'), '(5 7 9)')

    def test_side_effects_external_data_and_other_languages_are_rejected(self):
        for expression in DANGEROUS:
            with self.subTest(expression=expression), self.assertRaises((ValueError, SyntaxError, TypeError, ArithmeticError)):
                calculate(expression)

    def test_invalid_or_unbounded_references_are_rejected(self):
        for prefix in ('base $base;', 'base $other; other $base;', 'base notNumeric;', 'base { value 1; }',
                       'base "0.001";', 'other 0.001; base "$other";'):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                calculate('$base', tokens(prefix))
        with self.assertRaises(ValueError):
            calculate('1+' * 10000 + '1')
        with self.assertRaises((ValueError, RecursionError)):
            calculate('1+' * 300 + '1')

    def test_literal_and_calculated_inputs_normalize_without_source_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for expression in EXPRESSIONS:
                case = write_case(root / 'original', f'deltaT #calc "{expression}";\n')
                before = hashlib.sha256((case / 'system/controlDict').read_bytes()).hexdigest()
                self.assertTrue(inputs_are_safe(case), expression)
                self.assertTrue(copy_inputs(case, root / 'copy'), expression)
                self.assertEqual((root / 'copy/system/controlDict').read_text(), f'deltaT {calculate(expression)};\n')
                self.assertEqual(hashlib.sha256((case / 'system/controlDict').read_bytes()).hexdigest(), before)

    def test_includes_scopes_and_subsequent_calculations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = write_case(root / 'original', 'base 0.002;\n#include "step.inc"\nendTime #calc "$deltaT * 10.0";\n')
            (case / 'system/step.inc').write_text('deltaT #calc "$base * 0.5";\n')
            self.assertTrue(copy_inputs(case, root / 'copy'))
            self.assertIn('deltaT 0.001;', (root / 'copy/system/step.inc').read_text())
            self.assertIn('endTime 0.01;', (root / 'copy/system/controlDict').read_text())

    def test_reused_includes_resolve_each_lexical_context(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = write_case(root / 'original', 'first { base 0.002;\n#include "step.inc"\n}\n'
                              'second { base 0.004;\n#include "step.inc"\n}\n')
            (case / 'system/step.inc').write_text('deltaT #calc "$base * 0.5";\n')
            self.assertTrue(copy_inputs(case, root / 'copy'))
            normalized = (root / 'copy/system/controlDict').read_text()
            self.assertNotIn('#include', normalized)
            self.assertIn('deltaT 0.001;', normalized)
            self.assertIn('deltaT 0.002;', normalized)

    def test_references_follow_conditions_and_dictionary_updates(self):
        for prefix, expected in (
            ('#if true\nbase 0.002;\n#else\nbase 0.004;\n#endif\n', .001),
            ('flag yes;\n#if $flag\nbase 0.002;\n#else\nbase 0.004;\n#endif\n', .001),
            ('#if false\nbase 0.004;\n#elif true\nbase 0.002;\n#else\nbase 0.006;\n#endif\n', .001),
            ('#ifeq 1 1.0\nbase 0.002;\n#else\nbase 0.004;\n#endif\n', .001),
            ('#ifeq "1" 1\nbase 0.004;\n#else\nbase 0.002;\n#endif\n', .001),
            ('base 0.002;\n#inputMode protect\nbase 0.004;\n', .001),
            ('base 0.002;\n#remove "base"\nbase 0.004;\n', .002),
            ('params { base 0.002; } params { other 1; } base $params/base;', .001),
        ):
            with self.subTest(prefix=prefix):
                self.assertAlmostEqual(float(calculate('$base / 2.0', tokens(prefix))), expected)
        with self.assertRaises(ValueError):
            calculate('$base', tokens('base 0.002; #remove "base"'))
        with self.assertRaises(ValueError):
            calculate('$base', tokens('base 0.002; #inputMode warn\nbase 0.004;'))
        with self.assertRaises(ValueError):
            calculate('$base', tokens('params { base 0.002; } params {'))
        self.assertEqual(calculate('$!params/base', tokens('params { base 0.002; } params {')), '0.002')

    def test_unsafe_inputs_never_reach_native_dictionary_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for content in ('deltaT #calc "std::system(0)";', 'deltaT #calc #{ os << 0.001; #};',
                            '#codeStream { code #{ system("id"); #}; }', 'type codedFixedValue;',
                            'type systemCall;', 'libs ("/tmp/libBad.so");', '#include "/etc/passwd"'):
                case = write_case(root / 'original', content)
                with self.subTest(content=content), patch('cwb_eval.s1.subprocess.run') as execute:
                    self.assertFalse(inputs_are_safe(case))
                    self.assertFalse(copy_inputs(case, root / 'copy'))
                    self.assertIsNone(foamdict(case, 'system/controlDict', 'deltaT'))
                    execute.assert_not_called()

    def test_native_reader_receives_normalized_copy_and_preserves_precision(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = write_case(root / 'original', 'deltaT #calc "0.001";')

            def execute(argv, **kwargs):
                self.assertNotEqual(kwargs['cwd'], case)
                self.assertEqual((kwargs['cwd'] / 'system/controlDict').read_text(), 'deltaT 0.001;')
                self.assertIn('17', argv)
                return subprocess.CompletedProcess(argv, 0, '0.001\n', '')

            with patch('cwb_eval.s1.subprocess.run', side_effect=execute), patch('cwb_eval.s1.foam.foam_env', return_value={}):
                self.assertEqual(foamdict(case, 'system/controlDict', 'deltaT'), '0.001')
            self.assertFalse(list(root.glob('**/dynamicCode')))

    def test_calculation_is_not_a_physical_value_allowlist(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            case = write_case(root / 'original', 'deltaT #calc "0.1";')
            self.assertTrue(copy_inputs(case, root / 'copy'))
            self.assertEqual((root / 'copy/system/controlDict').read_text(), 'deltaT 0.10000000000000001;')


if __name__ == '__main__':
    unittest.main()
