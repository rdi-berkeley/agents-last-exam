Task Type:
- Full pipeline (retrieve + parse + structure output), with file verification.

Goal:
- Retrieve every report listed in /media/user/data/agenthle/business_finance/ar_full_300/base/input/file_list.txt from the local announcement archive /media/user/data/agenthle/business_finance/ar_full_300/base/input/announcements/.
- Extract core technical personnel data.
- Output one consolidated Excel file.

Input Files:
1) /media/user/data/agenthle/business_finance/ar_full_300/base/input/file_list.txt
   - UTF-8 text file, one PDF filename per line.
   - `<证券代码>_<股票简称>_<YYYY>年年报.pdf` is the issuer's annual report for fiscal year YYYY; `<证券代码>_<股票简称>_招股说明书.pdf` is its IPO prospectus.
2) /media/user/data/agenthle/business_finance/ar_full_300/base/input/announcements/
   - A snapshot of East Money's (东方财富) announcement listings for these issuers, taken on 2026-11-19 and limited to the announcements about their annual reports for fiscal years 2019–2024 and about their IPO prospectuses: every edition, with the summaries, English versions, correction notices, review drafts and notices published alongside.
   - `index.csv` (UTF-8): one row per announcement with 证券代码, 证券简称 (the issuer's short name in the listing today), 公告日期 (publication date), 公告标题, 公告类型 (East Money's category, which is not always accurate) and 文件 (the PDF, relative to `announcements/`).
   - `pdf/`: the PDFs.

Which file each file_list entry is (the archive as of 2025-07-31):
- `..._YYYY年年报.pdf`: the complete Chinese text of the issuer's annual report for fiscal year YYYY, not a summary (摘要), an English or abridged (简版) edition, or a correction or supplement notice. Of the editions published on or before 2025-07-31 (the original and any re-issued 修订版, 更正版, 更新版, 更正后 and so on), take the one with the latest 公告日期 (if several share that date, the one listed first in index.csv, which lists the later upload first); editions published after 2025-07-31 do not count.
- `..._招股说明书.pdf`: the final IPO prospectus (首次公开发行股票并在科创板上市招股说明书), not the preliminary prospectus (招股意向书), a review draft (申报稿, 上会稿, 注册稿), a draft for another board, or a notice. If the issuer published several editions of it on or before 2025-07-31 (an original and a 更正版, for example), take the one with the latest 公告日期, and of several published that day the one listed first in index.csv, as for annual reports.

Software Provided:
- Python 3.12 (`python3`) with PyMuPDF, pdfplumber, pdfminer.six, pypdf, pandas, openpyxl and XlsxWriter; poppler-utils (`pdftotext`, `pdftoppm`); Tesseract OCR with Simplified Chinese (`tesseract`, `pytesseract`) for pages whose text layer is unusable.
- There is no network access.

Output Files:
1) /media/user/data/agenthle/business_finance/ar_full_300/base/output/downloads/
   - Copy each selected PDF here under its name in file_list.txt (300 files). Copy the files: symbolic links are not collected.
2) /media/user/data/agenthle/business_finance/ar_full_300/base/output/final_dataset.xlsx
   - One machine-readable sheet. Start with the column headers; empty lines and a single title in one cell above the header are also fine. Below it, use one row per person, with a nonblank identifier. Empty spacer rows are ignored.
   - Save values or formulas with their correct results stored in the workbook. The evaluator reads the saved values without recalculating formulas. If your spreadsheet writer cannot store the results, write the computed values instead.
   - Exactly these columns (exact names, any order, no others and no index column):
     识别码, 证券代码, 股票简称, 姓名, 性别, 年龄, 国籍, 最高学历, 简历,
     2019薪酬, 2020薪酬, 2021薪酬, 2022薪酬, 2023薪酬, 2024薪酬,
     2019持股, 2020持股, 2021持股, 2022持股, 2023持股, 2024持股.

Roster:
- Include every person formally designated as core technical personnel (核心技术人员) in the issuer's prospectus or any listed annual report who held that role at any time from 2019 on, including people who joined or left during 2019–2024. Look for designations in personnel lists, sections, tables of roles or disclosures of changes. A person mentioned as core only in passing (e.g. in a pledge heading or award narrative), or only for a period before 2019, is optional. Exclude everyone else, including non-core officers and directors.
- Take every value from the files selected above.

Data Rules:
- `识别码` (Identifier) format:
  - Build as: `股票简称 + 姓名` (no separator), with `股票简称` as it appears in file_list.txt.
  - Use `股票简称` for the company part (do NOT use `证券代码`).
  - Example: if company is `某公司` and person is `张三`, then `识别码` is `某公司张三`.
- `股票简称`: as it appears in file_list.txt, not index.csv's 证券简称, which is the issuer's short name today and differs for some issuers.
- `证券代码`: the six-digit code; `姓名`: as printed in the documents; `性别`: 男 or 女.
- A person whom the documents give both a foreign and a Chinese name may be named, in `姓名` and likewise in `识别码`, by either name alone, either name with the other in brackets, or both run together: for `JOHN SMITH` and `张三`, any of `JOHN SMITH`, `张三`, `JOHN SMITH（张三）`, `张三（JOHN SMITH）`, `JOHN SMITH张三` and `张三JOHN SMITH`. It is still one row per person.
- `年龄` means the person's age in 2024: 2024 minus the year of birth the documents state (born in 1980 → 44).
- `国籍`: the country only, e.g. 中国, 美国, 新加坡.
- `最高学历` code mapping:
  - 1 = PhD (博士)
  - 2 = Master (硕士, including MBA and EMBA; 研究生学历 without a doctorate)
  - 3 = Bachelor (本科)
  - 4 = Associate (大专)
  - 5 = Other / Undisclosed
  - Code the highest level the documents state, whether as 学历 or as a degree (学位): 本科学历 with a 硕士学位 is 2; a postdoctoral post (博士后) implies a doctorate, so 1; a doctorate still in progress (博士在读) is not one.
- Output format requirement for `最高学历`:
  - Use numeric code values only (1/2/3/4/5).
  - `1` and `1.0` are treated as the same numeric value.
  - Text labels like `博士` / `硕士` are not accepted in this column.
- `简历`: the person's biography entry as one of the selected files prints it, copied whole: in the prospectus, the paragraph or paragraphs that introduce the person among the directors, supervisors, senior management and core technical personnel; in an annual report, the person's entry in the 主要工作经历 table. Any one file's entry is accepted.
- `YYYY薪酬`: the person's total pre-tax remuneration from the company for fiscal year YYYY (报告期内从公司获得的税前报酬总额), in 万元, from the YYYY annual report; for a year before the issuer's first listed annual report, the prospectus's figure for that year.
- `YYYY持股`: the 年末持股数 (shares held at the end of YYYY) that the YYYY annual report's table of holdings and pay of directors, supervisors, senior management and core technical personnel (董事、监事、高级管理人员和核心技术人员持股变动及报酬情况) prints for the person, as printed (some issuers include indirect holdings in that column), in shares (股); where the YYYY report does not list the person, the YYYY+1 report's 年初持股数.
- Convert units where a table uses others (元 → 万元, 万股 → 股).
- Try to fill each required field from evidence as completely as possible.
- Use NaN or an empty cell only when the value cannot be reliably found (use code 5 for undisclosed education). A disclosed zero is a value, not a blank. Do not substitute zero for an unavailable figure.
- For numeric output values, keep at least 3 decimal places (0.001 precision) when applicable.

Scoring:
- Two halves of 50 points each. Every error costs 5 points, so ten errors in a half leave that half at 0.
- Files: each file_list entry that is missing from `downloads/` or is not byte for byte the file the rule above selects is one error.
- Workbook: hidden cell samples cover the required people, issuers and reporting years, including disclosed zeros and unavailable values. Each mismatched or absent sampled cell counts once. Each sheet beyond the first, each missing or extra column and each required person without a row also counts as one error. Missing rows or columns do not earn credit for their sampled cells.
- Match people by `识别码` using the roster rules above. Each nonempty row with a missing or unrecognized identifier costs one error. A repeat of an earlier identifier or another accepted form of the same person costs one duplicate error instead; only the first row is used. A single row for an optional person incurs no inclusion penalty. Coverage and error counts are reported separately and do not change the two scoring floors.
- Text is compared after Unicode NFKC normalization and with all whitespace removed, so line breaks and spaces inside a value do not matter; `识别码` and `姓名` also ignore letter case and accept every form of a two-name person's name listed above, and `国籍` also accepts the country followed by 籍 or 国籍 (中国籍, 中国国籍). Numbers must lie within 0.01 of the reference; `证券代码` compares as a number.
- `简历` must equal a whole entry after that normalization and after removing a leading list number (such as 1、, （1） or ①) and then a leading name (in any of those forms, with 先生 or 女士 and the punctuation mark after it). Page headers, footers and page numbers that fall inside an entry are not part of it.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
