# Harborview Logistics Holdings: FY2025 Covenant Compliance Audit

## Engagement Context

You are assisting counsel to the Administrative Agent under the senior secured credit facilities of Harborview Logistics Holdings, Inc. (the "Borrower"). Fiscal year 2025 ended on December 31, 2025. No Event of Default has occurred and is continuing.

On October 1, 2025, the Borrower completed the acquisition of Portside Cold Chain LLC (the "Portside Acquisition"). The Borrower's FY2025 consolidated financial statements include Portside's results only from October 1, 2025 through December 31, 2025.

The Borrower has submitted three requests for determination under the Credit Agreement:

1. Confirmation of FY2025 covenant EBITDA, net leverage ratios, springing financial maintenance covenant status, and the mandatory Excess Cash Flow prepayment for FY2025.
2. Approval of a proposed $28,000,000 cash dividend to its private equity sponsors, to be paid immediately from balance sheet cash and/or revolving loans.
3. Approval of a proposed $22,000,000 senior secured equipment term facility, to be fully drawn at closing to purchase warehouse automation equipment.

## Closed-Book Rule

- Use only the staged materials in this directory.
- Do not use external web search or outside legal or financial knowledge.
- The Credit Agreement excerpts in `credit_agreement_excerpts.md` govern all calculations. Management's internal non-GAAP metrics in `management_ebitda_memo.md` are provided for context only and have not been prepared in accordance with the Credit Agreement.

## Staged Files

- `task_brief.md`: this brief.
- `credit_agreement_excerpts.md`: governing definitions and covenant provisions of the Credit Agreement.
- `financial_statements.csv`: FY2025 consolidated income statement and FY2024 net income memo.
- `portside_standalone.csv`: Portside Cold Chain LLC standalone quarterly results for FY2025.
- `synergy_log.json`: Portside Acquisition cost synergy initiatives and certification status.
- `debt_and_cash_schedule.csv`: debt instruments, revolver commitment and utilization, and cash balances as of December 31, 2025.
- `cash_flow_and_equity.csv`: FY2025 cash flow items, Term Loan payments, sponsor equity contributions, and historical basket usage.
- `management_ebitda_memo.md`: Borrower management's internal non-GAAP Adjusted EBITDA bridge (not covenant-compliant).
- `output_contract.json`: required output JSON schema, units, tolerances, and field weights.

## Deliverable

Write one JSON file to `../output/covenant_audit.json` (the exact path is also given in the task prompt and `output_contract.json`). Report all 15 fields defined in `output_contract.json`. Use full-precision intermediate values in your calculations and round only the final reported figures as specified in `output_contract.json`. Do not modify any file under `input/`.
