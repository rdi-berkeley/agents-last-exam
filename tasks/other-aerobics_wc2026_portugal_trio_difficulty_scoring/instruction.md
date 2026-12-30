You are working on Ubuntu.

## Your Task
Inspect the routine video and the FIG Aerobic Gymnastics Code of Points, then
produce a difficulty-element spreadsheet for the routine.

## Visible Inputs
- Video: `/media/user/data/agenthle/other/aerobics_wc2026_portugal_trio_difficulty_scoring/variant_1/input/trio.mov`
- Rulebook PDF: `/media/user/data/agenthle/other/aerobics_wc2026_portugal_trio_difficulty_scoring/variant_1/input/FIG Aerobic Gymnastics Code of Points (2025-2028).pdf`

The machine has no network. VLC, LibreOffice Calc, ffmpeg and ffprobe, ImageMagick, poppler-utils,
and Python 3.12 with openpyxl, pandas, NumPy, Pillow, OpenCV and PyMuPDF are installed.

## Output
Write one spreadsheet to `/media/user/data/agenthle/other/aerobics_wc2026_portugal_trio_difficulty_scoring/variant_1/output/difficulty_element_log.xlsx`.

Reserve the workbook's first worksheet for the element table only. Put any notes or totals on
another sheet or in cell comments. Every nonempty row below the header on the first sheet
counts as an element, even after a blank row. Row 1 must name exactly these four columns,
in any order:
- `element_name`
- `FIG_code`
- `credited_value`
- `meets_minimum_standard`

Use one row per detected difficulty element, in chronological order. Apply the technical
requirements and trio rules to all three athletes. Distinguish a reduction in difficulty
credit from a fault in execution alone.
- `element_name`: the English name in the Code of Points or a recognizable short name
  retaining the distinctive movement term. The code specifies the exact variant; the name
  need not repeat every modifier, but must agree with the code. A code alone, a row number
  or a generic label is not a name.
- `FIG_code`: the element's code in the Code of Points. For a downgrade, identify either
  the attempted element or the credited variant, keeping the name consistent with the code.
  For no credit, identify the attempted element; do not omit it.
- `credited_value`: the element's own value after any applicable downgrade, or 0 if it is
  not credited. A connection bonus is neither a row of its own nor added to any element's value.
- `meets_minimum_standard`: `Y` if the element meets its minimum requirements and is credited,
  `N` if it does not, in which case its `credited_value` is 0.

Save literal values or formulas with up-to-date results stored in the XLSX. The workbook is
read without recalculation. For example, `openpyxl.load_workbook(path, data_only=True)`
shows the saved results; openpyxl does not calculate formulas when writing them. Use numeric
cells for credits (plain decimal-point text such as `0.80` is also accepted). Display
formatting is fine, but do not store units or decimal commas in text values. Report the
exact value in tenths, not a more precise estimate rounded only for display.

The expected plain sum before reductions is `7.0` to `7.2` inclusive, without bonuses or
division. A justified downgrade or withheld credit can bring the sum below this range.
Use it as a cross-check; do not increase other credits to compensate. Success requires a
complete, correct, ordered log; matching the sum alone is not enough.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
