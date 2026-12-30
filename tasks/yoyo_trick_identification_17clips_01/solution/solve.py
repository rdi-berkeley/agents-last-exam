from pathlib import Path

from openpyxl import Workbook, load_workbook


def make_workbook(reference_path, output_path):
    reference = load_workbook(reference_path, read_only=True, data_only=False)
    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = 'tricks'
    for values in reference['tricks'].iter_rows(values_only=True):
        worksheet.append(values)
    reference.close()
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    workbook.save(output_path)


if __name__ == '__main__':
    make_workbook('assets/answer_key.xlsx', '/home/user/output/trick_log.xlsx')
