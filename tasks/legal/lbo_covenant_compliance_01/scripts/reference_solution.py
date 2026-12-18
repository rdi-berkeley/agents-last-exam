"""Host-side reference model for legal/lbo_covenant_compliance_01.

Computes the ground-truth covenant audit from the staged public deal files using
Decimal arithmetic. This module is never staged into the agent sandbox.
"""

from __future__ import annotations

import csv
import json
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, getcontext
from pathlib import Path
from typing import Any

getcontext().prec = 40

ASSETS_INPUT_DIR = Path(__file__).resolve().parents[1] / "assets" / "input"

RESTRUCTURING_CAP = Decimal("0.15")
SYNERGY_CAP = Decimal("0.10")
QUALIFIED_CASH_CAP = Decimal(30000000)
MAINTENANCE_MAX_SSNLR = Decimal("4.00")
REVOLVER_TEST_TRIGGER = Decimal("0.35")
LC_UTILIZATION_EXCLUSION = Decimal(10000000)
ECF_HIGH_THRESHOLD = Decimal("3.50")
ECF_LOW_THRESHOLD = Decimal("2.75")
ECF_HIGH_SWEEP_PCT = Decimal("50.0")
ECF_LOW_SWEEP_PCT = Decimal("25.0")
BUILDER_STARTER = Decimal(15000000)
BUILDER_CNI_SHARE = Decimal("0.50")
BUILDER_MAX_TNLR = Decimal("3.50")
GENERAL_RP_BASKET = Decimal(12000000)
GENERAL_DEBT_BASKET = Decimal(12000000)
RATIO_DEBT_MAX_SSNLR = Decimal("2.90")
PROPOSED_DIVIDEND = Decimal(28000000)
PROPOSED_EQUIPMENT_DEBT = Decimal(22000000)
PORTSIDE_CLOSING_DATE = date(2025, 10, 1)


def _read_csv_rows(filename: str) -> list[dict[str, str]]:
    with (ASSETS_INPUT_DIR / filename).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _money(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute_reference() -> tuple[dict[str, float | bool], dict[str, Any]]:
    """Return (rounded answer key, full-precision intermediate audit trail)."""
    income_rows = _read_csv_rows("financial_statements.csv")
    fy25 = {
        row["line_item"]: Decimal(row["amount_usd"])
        for row in income_rows
        if row["period"] == "FY2025"
    }
    cni_2024 = next(
        Decimal(row["amount_usd"])
        for row in income_rows
        if row["period"] == "FY2024" and row["line_item"] == "consolidated_net_income"
    )

    operating_income_check = (
        fy25["revenue"]
        - fy25["cost_of_services_excl_da"]
        - fy25["sga_excl_da_sbc_restructuring"]
        - fy25["stock_based_compensation"]
        - fy25["restructuring_and_integration_charges"]
        - fy25["depreciation_and_amortization"]
    )
    if operating_income_check != fy25["operating_income"]:
        raise RuntimeError("Staged FY2025 operating income does not tie to income statement lines")
    net_income_check = (
        fy25["operating_income"]
        - fy25["interest_expense"]
        + fy25["other_nonoperating_income"]
        - fy25["income_tax_expense"]
    )
    if net_income_check != fy25["consolidated_net_income"]:
        raise RuntimeError("Staged FY2025 net income does not tie to income statement lines")

    pre_restructuring_ebitda = (
        fy25["operating_income"]
        + fy25["depreciation_and_amortization"]
        + fy25["stock_based_compensation"]
    )
    actual_restructuring = fy25["restructuring_and_integration_charges"]
    if actual_restructuring <= RESTRUCTURING_CAP * (
        pre_restructuring_ebitda + actual_restructuring
    ):
        allowed_restructuring = actual_restructuring
    else:
        allowed_restructuring = (
            RESTRUCTURING_CAP * pre_restructuring_ebitda / (Decimal(1) - RESTRUCTURING_CAP)
        )
    pre_proforma_ebitda = pre_restructuring_ebitda + allowed_restructuring

    portside_pre_acquisition_ebitda = sum(
        (
            Decimal(row["operating_income_usd"]) + Decimal(row["da_usd"]) + Decimal(row["sbc_usd"])
            for row in _read_csv_rows("portside_standalone.csv")
            if row["acquisition_status"] == "pre_acquisition"
        ),
        Decimal(0),
    )
    pre_synergy_ebitda = pre_proforma_ebitda + portside_pre_acquisition_ebitda

    synergy_doc = json.loads((ASSETS_INPUT_DIR / "synergy_log.json").read_text(encoding="utf-8"))
    eligible_synergies = Decimal(0)
    for initiative in synergy_doc["initiatives"]:
        completed_raw = initiative.get("actions_completed_date")
        if not completed_raw or not initiative.get("cfo_certified"):
            continue
        completed = date.fromisoformat(completed_raw)
        anniversary = date(
            PORTSIDE_CLOSING_DATE.year + 1,
            PORTSIDE_CLOSING_DATE.month,
            PORTSIDE_CLOSING_DATE.day,
        )
        if PORTSIDE_CLOSING_DATE <= completed <= anniversary:
            eligible_synergies += Decimal(str(initiative["annualized_run_rate_usd"]))
    allowed_synergies = min(eligible_synergies, SYNERGY_CAP * pre_synergy_ebitda)
    consolidated_ebitda = pre_synergy_ebitda + allowed_synergies

    balance_rows = _read_csv_rows("debt_and_cash_schedule.csv")
    balances = {row["item"]: Decimal(row["balance_usd"]) for row in balance_rows}
    senior_secured_debt = sum(
        (
            Decimal(row["balance_usd"])
            for row in balance_rows
            if row["category"] == "debt" and row["lien_or_restriction"] == "senior_secured"
        ),
        Decimal(0),
    )
    total_debt = sum(
        (Decimal(row["balance_usd"]) for row in balance_rows if row["category"] == "debt"),
        Decimal(0),
    )
    qualified_cash = min(balances["cash_borrower_and_domestic_guarantors"], QUALIFIED_CASH_CAP)
    senior_secured_net_debt = senior_secured_debt - qualified_cash
    total_net_debt = total_debt - qualified_cash
    ssnlr = senior_secured_net_debt / consolidated_ebitda
    tnlr = total_net_debt / consolidated_ebitda

    revolver_utilization = balances["revolving_credit_facility_drawn"] + max(
        Decimal(0),
        balances["letters_of_credit_issued_undrawn"] - LC_UTILIZATION_EXCLUSION,
    )
    maintenance_tested = (
        revolver_utilization
        > REVOLVER_TEST_TRIGGER * balances["revolving_credit_facility_commitment"]
    )
    maintenance_compliant = (not maintenance_tested) or (ssnlr <= MAINTENANCE_MAX_SSNLR)

    cash_rows = _read_csv_rows("cash_flow_and_equity.csv")
    cash_items = {row["item"]: Decimal(row["amount_usd"]) for row in cash_rows}
    capex_cash_check = (
        cash_items["capital_expenditures_total"]
        - cash_items["capital_expenditures_financed_by_leases"]
    )
    if capex_cash_check != cash_items["capital_expenditures_cash_unfinanced"]:
        raise RuntimeError("Staged capital expenditure lines do not reconcile")

    excess_cash_flow = (
        consolidated_ebitda
        - cash_items["cash_interest_paid"]
        - cash_items["cash_income_taxes_paid"]
        - cash_items["capital_expenditures_cash_unfinanced"]
        - cash_items["term_loan_b_scheduled_amortization"]
    )
    if ssnlr > ECF_HIGH_THRESHOLD:
        sweep_pct = ECF_HIGH_SWEEP_PCT
    elif ssnlr > ECF_LOW_THRESHOLD:
        sweep_pct = ECF_LOW_SWEEP_PCT
    else:
        sweep_pct = Decimal("0.0")
    ecf_prepayment = max(
        Decimal(0),
        (sweep_pct / Decimal(100)) * excess_cash_flow
        - cash_items["term_loan_b_voluntary_prepayments"],
    )

    rp_equity_contributions = sum(
        (
            Decimal(row["amount_usd"])
            for row in cash_rows
            if row["item"] == "sponsor_common_equity_contribution"
            and "Section 6.08(b)(1)(C)" in row["designation_or_notes"]
            and "not available" not in row["designation_or_notes"]
        ),
        Decimal(0),
    )
    builder_gross_capacity = (
        BUILDER_STARTER
        + BUILDER_CNI_SHARE * max(Decimal(0), cni_2024 + fy25["consolidated_net_income"])
        + rp_equity_contributions
        - cash_items["prior_restricted_payments_builder_basket"]
    )
    domestic_cash = balances["cash_borrower_and_domestic_guarantors"]
    uncredited_domestic_cash = domestic_cash - qualified_cash
    tnlr_headroom = BUILDER_MAX_TNLR * consolidated_ebitda - total_net_debt
    if tnlr_headroom < 0 or builder_gross_capacity <= 0:
        builder_usable = Decimal(0)
    else:
        builder_usable = min(builder_gross_capacity, uncredited_domestic_cash + tnlr_headroom)

    general_rp_usable = max(
        Decimal(0),
        GENERAL_RP_BASKET - cash_items["prior_restricted_payments_general_basket"],
    )
    max_dividend_capacity = builder_usable + general_rp_usable

    ratio_debt_headroom = max(
        Decimal(0),
        RATIO_DEBT_MAX_SSNLR * consolidated_ebitda - senior_secured_net_debt,
    )
    general_debt_headroom = GENERAL_DEBT_BASKET
    max_new_secured_debt = ratio_debt_headroom + general_debt_headroom

    answers: dict[str, float | bool] = {
        "restructuring_addback_allowed_usd": _money(allowed_restructuring),
        "consolidated_ebitda_usd": _money(consolidated_ebitda),
        "senior_secured_net_debt_usd": _money(senior_secured_net_debt),
        "total_net_debt_usd": _money(total_net_debt),
        "senior_secured_net_leverage_x": float(
            ssnlr.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        ),
        "total_net_leverage_x": float(tnlr.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)),
        "maintenance_covenant_tested": bool(maintenance_tested),
        "maintenance_covenant_compliant": bool(maintenance_compliant),
        "excess_cash_flow_usd": _money(excess_cash_flow),
        "ecf_sweep_pct": float(sweep_pct.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        "ecf_prepayment_required_usd": _money(ecf_prepayment),
        "proposed_dividend_permitted": bool(PROPOSED_DIVIDEND <= max_dividend_capacity),
        "max_dividend_capacity_usd": _money(max_dividend_capacity),
        "proposed_equipment_debt_permitted": bool(PROPOSED_EQUIPMENT_DEBT <= max_new_secured_debt),
        "max_new_secured_debt_usd": _money(max_new_secured_debt),
    }
    details = {
        "pre_restructuring_ebitda": str(pre_restructuring_ebitda),
        "pre_proforma_ebitda": str(pre_proforma_ebitda),
        "portside_pre_acquisition_ebitda": str(portside_pre_acquisition_ebitda),
        "allowed_synergies": str(allowed_synergies),
        "consolidated_ebitda_exact": str(consolidated_ebitda),
        "qualified_cash": str(qualified_cash),
        "revolver_utilization": str(revolver_utilization),
        "builder_gross_capacity": str(builder_gross_capacity),
        "builder_usable": str(builder_usable),
        "general_rp_usable": str(general_rp_usable),
        "ratio_debt_headroom": str(ratio_debt_headroom),
    }
    return answers, details
