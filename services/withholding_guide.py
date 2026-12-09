"""Illustrative compensation-tax calculations, not payroll deductions."""

from decimal import Decimal

from services.government_contributions import money


ANNUAL_BRACKETS = (
    (Decimal("8000000"), Decimal("2202500"), Decimal("0.35")),
    (Decimal("2000000"), Decimal("402500"), Decimal("0.30")),
    (Decimal("800000"), Decimal("102500"), Decimal("0.25")),
    (Decimal("400000"), Decimal("22500"), Decimal("0.20")),
    (Decimal("250000"), Decimal("0"), Decimal("0.15")),
)
MONTHLY_BRACKETS = (
    (Decimal("666667"), Decimal("183541.80"), Decimal("0.35")),
    (Decimal("166667"), Decimal("33541.80"), Decimal("0.30")),
    (Decimal("66667"), Decimal("8541.80"), Decimal("0.25")),
    (Decimal("33333"), Decimal("1875"), Decimal("0.20")),
    (Decimal("20833"), Decimal("0"), Decimal("0.15")),
)


def illustrative_tax(income, annual=False):
    income = max(money(income), Decimal("0"))
    for floor, base, rate in ANNUAL_BRACKETS if annual else MONTHLY_BRACKETS:
        if income >= floor:
            return money(base + (income - floor) * rate)
    return money(0)


def summarize_records(records, annual=False):
    gross = sum((money(record.gross_income) for record in records), Decimal("0"))
    contributions = sum(
        (money(record.sss) + money(record.philhealth) + money(record.pagibig)
         for record in records),
        Decimal("0"),
    )
    withheld = sum((money(record.withholding_tax) for record in records), Decimal("0"))
    basis = max(gross - contributions, Decimal("0"))
    return {
        "gross": gross,
        "contributions": contributions,
        "withheld": withheld,
        "illustrative_basis": basis,
        "illustrative_tax": illustrative_tax(basis, annual=annual),
    }
