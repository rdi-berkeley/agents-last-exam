import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from openpyxl import Workbook

from ar_score import COLUMNS, score_workbook


class WorkbookTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'test.xlsx'
        self.row = {'识别码': 'Example李明', '姓名': '李明', '简历': 'First job. Second job.', '2023薪酬': 0}
        self.reference = {
            'roster': [{'stock': 'Example', 'forms': ['李明', 'MING LI', 'LI MING']}],
            'optional_roster': [{'stock': 'Example', 'forms': ['陈宁', 'NING CHEN']}],
            'negatives': [],
            'samples': [{'column': col, 'row_id': 'Example李明', 'value': value}
                        for col, value in {**self.row, '2019持股': None}.items()],
        }
        biography = next(sample for sample in self.reference['samples'] if sample['column'] == '简历')
        biography.update(person_name='李明', versions=['Firstjob.Secondjob.', 'Firstjob.Currentjob.'])

    def write(self, *records, title=None, columns=COLUMNS):
        book = Workbook()
        sheet = book.active
        if title:
            sheet.append([title])
            sheet.merge_cells('A1:U1')
            sheet.append([])
        sheet.append(columns)
        for record in records:
            sheet.append([record.get(col) for col in columns])
        book.save(self.path)
        book.close()

    def check(self, **expected):
        result = score_workbook(self.path, self.reference)
        self.assertEqual({key: result[key] for key in expected}, expected)

    def test_precision_and_spacers(self):
        self.write(self.row, {}, {'识别码': 'ExampleNING CHEN'}, title='Personnel', columns=COLUMNS[::-1])
        self.check(data_score=50, rows=2, optional_present=1, roster_present=1)
        self.write(self.row, {}, {'识别码': 'ExampleOther'}, {'姓名': 'Officer'},
                   {'识别码': 'Example陈宁'}, {'识别码': 'ExampleNING CHEN'})
        self.check(data_score=35, extra_rows=2, unkeyed_rows=1, duplicate_rows=1)

    def test_title_matching_a_column_label(self):
        self.write(self.row, title='简历', columns=COLUMNS[::-1])
        self.check(data_score=50, structural_error_count=0)
        self.write(self.row, title='简历', columns=COLUMNS + ['姓名'])
        self.check(data_score=45, structural_error_count=1)
        self.write(self.row, columns=['识别码'])
        self.check(roster_present=1, structural_error_count=20)

    def test_documented_orders_and_whole_entries(self):
        variant = {**self.row, '识别码': 'ExampleLI MING', '姓名': 'LI MING（李明）',
                   '简历': '①李明（LI MING）先生：First job. Current job.'}
        self.write(variant)
        self.check(data_score=50)
        self.write(variant, {**self.row, '识别码': 'ExampleMING LI'})
        self.check(data_score=45, duplicate_rows=1)
        self.write({**variant, '姓名': 'LI MIN', '简历': 'First job.'})
        self.check(data_score=40, samples_wrong=2)

    def test_zero_unavailable_and_absent(self):
        self.write({**self.row, '2019持股': 'NaN'})
        self.check(data_score=50)
        self.write({**self.row, '2023薪酬': None, '2019持股': 0})
        self.check(samples_wrong=2, disclosed_samples_filled=1)
        self.write(self.row, title='简历', columns=[col for col in COLUMNS if col != '2019持股'])
        self.check(structural_error_count=1, samples_wrong=1)
        self.write({})
        self.check(roster_present=0, samples_wrong=5)

    def set_cache(self, old, new):
        original = self.path.replace(self.path.with_name('original.xlsx'))
        with ZipFile(original) as source, ZipFile(self.path, 'w') as target:
            for part in source.namelist():
                contents = source.read(part)
                if part == 'xl/worksheets/sheet1.xml':
                    self.assertIn(old, contents)
                    contents = contents.replace(old, new)
                target.writestr(part, contents)

    def test_saved_results(self):
        self.write({**self.row, '2023薪酬': '=1-1'})
        self.check(data_score=45, uncached_formulas=1)
        self.set_cache(b'</f><v></v>', b'</f><v>0</v>')
        self.check(data_score=50, uncached_formulas=0)
        self.write({**self.row, '2019持股': '=1+1'})
        self.check(data_score=45, uncached_formulas=1)
        self.write({**self.row, '2019持股': '=""'})
        self.set_cache(b'<c r="P2"><f>', b'<c r="P2" t="str"><f>')
        self.check(data_score=50, uncached_formulas=0)


if __name__ == '__main__':
    unittest.main()
