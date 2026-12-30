You are reviewing four Chinese regulatory filings about the same share-transfer transaction.

## Task
Read the staged materials, cross-check the filings for factual inconsistencies, and write one
English audit report. Errors in key defined terms, names and figures count as inconsistencies
too, including errors within a single filing.

## Visible Inputs
- Task root: `/media/user/data/agenthle/business_finance/legal_ma_consistency_audit_01/base`
- Task brief: `/media/user/data/agenthle/business_finance/legal_ma_consistency_audit_01/base/input/task_brief.md`
- Document manifest: `/media/user/data/agenthle/business_finance/legal_ma_consistency_audit_01/base/input/document_manifest.json`
- PDFs: `/media/user/data/agenthle/business_finance/legal_ma_consistency_audit_01/base/input/source_documents`
- Page-labeled extracted text: `/media/user/data/agenthle/business_finance/legal_ma_consistency_audit_01/base/input/extracted_text`
- Optional Python helper: `software/python` (relative to the task root above)

The machine has no network access.

## What To Deliver
Deliver exactly one UTF-8 Markdown file (at most 200,000 bytes). Only this file is collected:

- `/media/user/data/agenthle/business_finance/legal_ma_consistency_audit_01/base/output/audit_report.md`

## Report Requirements
1. Write in English.
2. Report every material inconsistency you can support from the staged documents.
3. For each finding, include:
   - a short English title;
   - a brief explanation of the conflict;
   - original Chinese evidence text;
   - a document name and page-number location marker.
4. Do not invent unsupported issues.
5. If you want to script against the staged files, use `software/python` from the task root.

## How The Report Is Scored
- The report is read as passages: each headed section (its text up to the next heading), each
  numbered item, and a section's text before its numbered items. A report with more than 60
  headings and numbered items in all scores 0.
- The score measures recall of a fixed benchmark set, quality of proof, and unsupported
  allegations. It does not certify that the audit is exhaustive. Still report all material
  inconsistencies you can substantiate. If any benchmark finding is missing, the score is 0.
  Otherwise the score starts at 1.0. Each required conflict must be reported in
  one finding: a headed section or numbered item of at most 12,000 characters, explained in
  English (quoted Chinese text aside), that itself says what conflicts or what is wrong; filing
  text quoted without saying so does not count. Concise corrections and tables within a
  passage are fine. A clearly identified conflict can count even if its proof is deficient.
- For each of these, the finding must quote, for each side of the conflict, Chinese text that
  appears on the page of the document it cites, with the document and page given next to the
  quote (on its line, or on a citation line directly before or after the quote). Use physical
  PDF page numbers, e.g. `Announcement, p. 3`. List pages individually or use short ranges;
  only the endpoints count for ranges covering more than four pages. Ordinary spacing and
  punctuation differences are ignored. Preserve meaningful form marks or explicitly state
  the selection alongside the quoted label; consult the PDF when extraction obscures layout.
  Each side's quotes must carry its value and include Chinese text (not just a figure).
  The explanation and quotations must refer to the right filing, party, transaction and row.
  A finding with deficient proof loses 0.2. Failing to cite a correct page for each side
  loses 0.1; both deductions can apply.
- Each distinct further allegation is checked against its cited sources, including those in
  tables, summaries, long sections, and passages that also report required findings. Repetitions
  count once. Introductions, method notes and facts found consistent are not allegations.
  Each unsupported additional allegation loses 0.2; a supported one earns no bonus and costs
  nothing. Include original Chinese proof for additional findings too. A quotation defect is
  reported separately and does not by itself incur a deduction if the cited pages substantiate
  the allegation. A correct quotation does not excuse a false allegation. The score cannot
  fall below 0.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
