"""Income-tax (TDS) estimate for salaried employees, driven by a versioned tax pack.

A tax pack is pure data for one financial year (approved before use, frozen once
approved)::

    regimes         "old" and "new": slabs (and age-based slabs), standard deduction,
                    whether professional tax / HRA exemption / which deductions apply,
                    rebate u/s 87A (with marginal relief), surcharge slabs
    deductions      Chapter VI-A style deductions (80C, 80D, 80CCD(1B), ...) and the
                    home-loan interest set-off, each with a cap; an amount can come from
                    the employee's declaration and/or salary heads (GPF, NPS, ...)
    hra_exemption   the least-of-three rule (actual HRA; rent − x% of salary; y% / z% of
                    salary for metro / other cities)
    cess_percent, rounding of total income and tax, the TDS head of the salary pack

The calculation is plain Decimal arithmetic over these values (no formulas are
evaluated). The result is an estimate for deciding monthly TDS, laid out like Part B
of Form 16; it is never applied to a salary bill automatically.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

from pydantic import BaseModel, Field, model_validator

from app.forms.schema import KEY_RE

from .engine import fmt
from .pack import Reference

ZERO = Decimal(0)
HUNDRED = Decimal(100)
REGIMES = ("old", "new")

NOTICE_EN = (
    "Estimated with the income-tax pack shown, from the salary drawn and the salary projected for the "
    "remaining months. This is not a tax assessment and the suggested TDS is not applied by itself; check "
    "the slabs, rebate and deductions against the Finance Act and the employee's proofs before deducting."
)
NOTICE_GU = (
    "દર્શાવેલ આવકવેરા નિયમ સંગ્રહ મુજબ, ચૂકવાયેલ પગાર અને બાકીના મહિનાના અંદાજિત પગાર પરથી ગણેલ અંદાજ. "
    "આ કર આકારણી નથી અને સૂચવેલ TDS આપમેળે લાગુ થતો નથી; કપાત પહેલાં સ્લેબ, રિબેટ અને કપાતો નાણાં "
    "અધિનિયમ અને કર્મચારીના પુરાવા સાથે ચકાસો."
)


class Slab(BaseModel):
    upto: Decimal | None = Field(None, gt=0)  # upper limit of the slab; None = no limit (last slab)
    rate: Decimal = Field(ge=0, le=100)  # percent


def _check_slabs(slabs: list[Slab], where: str) -> None:
    if not slabs:
        raise ValueError(f"{where}: at least one slab is needed")
    if slabs[-1].upto is not None:
        raise ValueError(f"{where}: the last slab must have no upper limit")
    uppers = [s.upto for s in slabs[:-1]]
    if any(u is None for u in uppers):
        raise ValueError(f"{where}: only the last slab may have no upper limit")
    if any(b <= a for a, b in zip(uppers, uppers[1:], strict=False)):
        raise ValueError(f"{where}: slab limits must increase")


class AgeSlabs(BaseModel):
    min_age: int = Field(ge=1, le=120)  # age at the end of the financial year
    slabs: list[Slab]

    @model_validator(mode="after")
    def _ok(self):
        _check_slabs(self.slabs, f"slabs from age {self.min_age}")
        return self


class Rebate(BaseModel):
    income_limit: Decimal = Field(ge=0)
    max_rebate: Decimal = Field(ge=0)
    # Tax on income just above the limit is limited to the income above the limit.
    marginal_relief: bool = False
    reference: str | None = Field(None, max_length=300)


class SurchargeSlab(BaseModel):
    above: Decimal = Field(gt=0)
    rate: Decimal = Field(ge=0, le=100)


class Regime(BaseModel):
    label_en: str
    label_gu: str | None = None
    slabs: list[Slab]
    age_slabs: list[AgeSlabs] = Field(default_factory=list)
    standard_deduction: Decimal = Field(ZERO, ge=0)
    professional_tax_deduction: bool = False  # u/s 16(iii)
    hra_exemption: bool = False  # u/s 10(13A)
    deductions: list[str] = Field(default_factory=list)  # keys of the pack's deductions allowed
    rebate: Rebate | None = None
    surcharge: list[SurchargeSlab] = Field(default_factory=list)
    surcharge_marginal_relief: bool = True
    reference: str | None = Field(None, max_length=300)

    @model_validator(mode="after")
    def _ok(self):
        _check_slabs(self.slabs, f"regime {self.label_en}")
        above = [s.above for s in self.surcharge]
        if any(b <= a for a, b in zip(above, above[1:], strict=False)):
            raise ValueError(f"regime {self.label_en}: surcharge thresholds must increase")
        return self

    def slabs_for(self, age: int | None) -> list[Slab]:
        chosen = self.slabs
        best = -1
        for a in self.age_slabs:
            if age is not None and age >= a.min_age > best:
                chosen, best = a.slabs, a.min_age
        return chosen


class Deduction(BaseModel):
    key: str
    section: str = Field(max_length=40)  # "80C", "24(b)", ...
    label_en: str
    label_gu: str | None = None
    cap: Decimal | None = Field(None, ge=0)  # None = no cap
    declared: bool = True  # the employee declares an amount
    salary_heads: list[str] = Field(default_factory=list)  # salary heads counted towards it (e.g. GPF)
    # "income": set off before gross total income (home-loan interest); "chapter_via": from it
    stage: str = Field("chapter_via", pattern="^(income|chapter_via)$")
    reference: str | None = Field(None, max_length=300)
    note: str | None = Field(None, max_length=1000)

    @model_validator(mode="after")
    def _key_ok(self):
        if not KEY_RE.match(self.key) or len(self.key) > 40:
            raise ValueError(f"deduction key '{self.key}' must be lower_snake_case (max 40 characters)")
        return self


class HraRule(BaseModel):
    salary_heads: list[str] = Field(default_factory=lambda: ["basic", "da"])  # "salary" for the rule
    hra_heads: list[str] = Field(default_factory=lambda: ["hra"])
    rent_excess_percent: Decimal = Field(Decimal(10), ge=0, le=100)
    metro_percent: Decimal = Field(Decimal(50), ge=0, le=100)
    non_metro_percent: Decimal = Field(Decimal(40), ge=0, le=100)
    reference: str | None = Field(None, max_length=300)


class TdsRounding(BaseModel):
    mode: str = Field("up", pattern="^(nearest|up|down)$")
    to: Decimal = Field(Decimal(1), gt=0, le=1000)


class TaxPackDefinition(BaseModel):
    description_en: str | None = None
    description_gu: str | None = None
    disclaimer_en: str | None = None
    disclaimer_gu: str | None = None
    references: list[Reference] = Field(default_factory=list)
    default_regime: str = Field("new", pattern="^(old|new)$")
    regimes: dict[str, Regime]
    deductions: list[Deduction] = Field(default_factory=list)
    hra_exemption: HraRule = Field(default_factory=HraRule)
    cess_percent: Decimal = Field(Decimal(4), ge=0, le=100)
    # earning heads of the salary pack that are salary u/s 17(1); None = every earning head
    taxable_heads: list[str] | None = None
    exempt_heads: list[str] = Field(default_factory=list)  # earning heads exempt u/s 10
    professional_tax_heads: list[str] = Field(default_factory=lambda: ["pt"])
    professional_tax_cap: Decimal | None = Field(None, ge=0)
    tds_head: str = "income_tax"  # manual deduction head of the salary pack holding TDS
    round_income_to: Decimal = Field(Decimal(10), gt=0)  # u/s 288A
    round_tax_to: Decimal = Field(Decimal(10), gt=0)  # u/s 288B
    tds_rounding: TdsRounding = Field(default_factory=TdsRounding)

    @model_validator(mode="after")
    def _consistent(self):
        missing = [r for r in REGIMES if r not in self.regimes]
        if missing or set(self.regimes) - set(REGIMES):
            raise ValueError("regimes must be exactly 'old' and 'new'")
        keys = [d.key for d in self.deductions]
        dup = {k for k in keys if keys.count(k) > 1}
        if dup:
            raise ValueError(f"duplicate deductions: {', '.join(sorted(dup))}")
        for name, r in self.regimes.items():
            unknown = set(r.deductions) - set(keys)
            if unknown:
                raise ValueError(f"regime {name}: unknown deductions {', '.join(sorted(unknown))}")
        return self

    def deduction(self, key: str) -> Deduction | None:
        return next((d for d in self.deductions if d.key == key), None)


# ------------------------------------------------------------------ helpers
def round_to(d: Decimal, to: Decimal, mode: str = "nearest") -> Decimal:
    rounding = {"nearest": ROUND_HALF_UP, "up": ROUND_CEILING, "down": ROUND_FLOOR}[mode]
    return (d / to).quantize(Decimal(1), rounding=rounding) * to


def slab_tax(slabs: list[Slab], income: Decimal) -> Decimal:
    tax, lower = ZERO, ZERO
    for s in slabs:
        if income <= lower:
            break
        upper = income if s.upto is None else min(income, s.upto)
        tax += (upper - lower) * s.rate / HUNDRED
        if s.upto is None:
            break
        lower = s.upto
    return tax


def _surcharge(regime: Regime, slabs: list[Slab], income: Decimal, tax: Decimal) -> tuple[Decimal, Decimal]:
    """(rate, amount). Marginal relief: tax + surcharge may exceed the tax + surcharge at the
    threshold by no more than the income above the threshold."""
    rate, threshold, prev_rate = ZERO, None, ZERO
    for s in regime.surcharge:
        if income > s.above:
            prev_rate, rate, threshold = rate, s.rate, s.above
    if threshold is None:
        return ZERO, ZERO
    amount = tax * rate / HUNDRED
    if regime.surcharge_marginal_relief:
        at_threshold = slab_tax(slabs, threshold) * (1 + prev_rate / HUNDRED)
        ceiling = at_threshold + (income - threshold)
        if tax + amount > ceiling:
            amount = max(ZERO, ceiling - tax)
    return rate, amount


@dataclass
class TaxInputs:
    heads: dict  # salary head -> annual amount (Decimal), drawn + projected
    earning_heads: set
    rent_paid: Decimal = ZERO
    metro: bool = False
    other_income: Decimal = ZERO
    declared: dict = field(default_factory=dict)  # deduction key -> amount (Decimal)
    age: int | None = None


@dataclass
class RegimeResult:
    regime: str
    lines: list  # Form-16 Part B style rows
    total_income: Decimal
    total_tax: Decimal
    hra: dict

    def as_dict(self) -> dict:
        return {
            "regime": self.regime,
            "lines": self.lines,
            "total_income": fmt(self.total_income),
            "total_tax": fmt(self.total_tax),
            "hra": self.hra,
        }


def _sum(heads: dict, keys) -> Decimal:
    return sum((heads.get(k) or ZERO for k in keys), ZERO)


def hra_exemption(pack: TaxPackDefinition, inp: TaxInputs) -> dict:
    rule = pack.hra_exemption
    received = _sum(inp.heads, rule.hra_heads)
    salary = _sum(inp.heads, rule.salary_heads)
    rent_less = inp.rent_paid - salary * rule.rent_excess_percent / HUNDRED
    pct = rule.metro_percent if inp.metro else rule.non_metro_percent
    of_salary = salary * pct / HUNDRED
    exempt = max(ZERO, min(received, rent_less, of_salary)) if inp.rent_paid > 0 else ZERO
    return {
        "hra_received": fmt(received),
        "salary_for_hra": fmt(salary),
        "rent_paid": fmt(inp.rent_paid),
        "rent_less_percent_of_salary": fmt(max(ZERO, rent_less)),
        "percent_of_salary": fmt(of_salary),
        "percent": fmt(pct),
        "exempt": fmt(exempt),
        "_exempt": exempt,
    }


def compute_regime(pack: TaxPackDefinition, regime_key: str, inp: TaxInputs) -> RegimeResult:
    r = pack.regimes[regime_key]
    lines: list[dict] = []

    def line(key, en, gu, amount, section=None, **extra):
        lines.append({"key": key, "label_en": en, "label_gu": gu, "section": section, "amount": fmt(amount), **extra})
        return amount

    taxable = set(pack.taxable_heads) if pack.taxable_heads is not None else set(inp.earning_heads)
    gross = line("gross_salary", "Gross salary", "કુલ પગાર", _sum(inp.heads, taxable & inp.earning_heads), "17(1)")
    hra = hra_exemption(pack, inp)
    hra_value = hra.pop("_exempt")
    hra_exempt = hra_value if r.hra_exemption else ZERO
    line("hra_exemption", "Less: house rent allowance exempt", "બાદ: ઘરભાડા ભથ્થાની મુક્તિ", hra_exempt, "10(13A)")
    other_exempt = line(
        "exempt_allowances",
        "Less: other exempt allowances",
        "બાદ: અન્ય કરમુક્ત ભથ્થાં",
        _sum(inp.heads, set(pack.exempt_heads) & taxable),
        "10",
    )
    after_ex = line(
        "salary_after_exemptions",
        "Salary after exemptions",
        "મુક્તિ બાદ પગાર",
        max(ZERO, gross - hra_exempt - other_exempt),
    )
    sd = line(
        "standard_deduction",
        "Less: standard deduction",
        "બાદ: સ્ટાન્ડર્ડ કપાત",
        min(r.standard_deduction, after_ex),
        "16(ia)",
    )
    pt = ZERO
    if r.professional_tax_deduction:
        pt = _sum(inp.heads, pack.professional_tax_heads)
        if pack.professional_tax_cap is not None:
            pt = min(pt, pack.professional_tax_cap)
    pt = line("professional_tax", "Less: professional tax", "બાદ: વ્યવસાય વેરો", pt, "16(iii)")
    salary_income = line(
        "income_from_salary",
        'Income chargeable under the head "Salaries"',
        "પગારની આવક",
        max(ZERO, after_ex - sd - pt),
    )

    allowed = [pack.deduction(k) for k in r.deductions]
    ded_rows = []
    for d in allowed:
        claimed = _sum(inp.heads, d.salary_heads) + (inp.declared.get(d.key, ZERO) if d.declared else ZERO)
        amount = min(claimed, d.cap) if d.cap is not None else claimed
        ded_rows.append((d, claimed, amount))

    set_off = sum((a for d, _, a in ded_rows if d.stage == "income"), ZERO)
    for d, claimed, amount in ded_rows:
        if d.stage == "income":
            line(
                f"ded_{d.key}",
                f"Less: {d.label_en}",
                f"બાદ: {d.label_gu or d.label_en}",
                amount,
                d.section,
                claimed=fmt(claimed),
                cap=fmt(d.cap),
            )
    line("other_income", "Add: other income declared", "ઉમેરો: અન્ય આવક", inp.other_income)
    gti = line(
        "gross_total_income",
        "Gross total income",
        "કુલ આવક",
        max(ZERO, salary_income + inp.other_income - set_off),
    )
    via = ZERO
    for d, claimed, amount in ded_rows:
        if d.stage == "chapter_via":
            via += line(
                f"ded_{d.key}",
                d.label_en,
                d.label_gu or d.label_en,
                amount,
                d.section,
                claimed=fmt(claimed),
                cap=fmt(d.cap),
            )
    via = line(
        "total_deductions", "Total deductions under Chapter VI-A", "પ્રકરણ VI-A હેઠળ કુલ કપાત", min(via, gti), "VI-A"
    )
    total_income = line(
        "total_income",
        "Total taxable income (rounded)",
        "કુલ કરપાત્ર આવક (રાઉન્ડ)",
        round_to(gti - via, pack.round_income_to),
        "288A",
    )
    slabs = r.slabs_for(inp.age)
    tax = line("tax_on_income", "Tax on total income", "કુલ આવક પર વેરો", slab_tax(slabs, total_income))
    rebate = ZERO
    if r.rebate is not None:
        if total_income <= r.rebate.income_limit:
            rebate = min(tax, r.rebate.max_rebate)
        elif r.rebate.marginal_relief and tax > total_income - r.rebate.income_limit:
            rebate = tax - (total_income - r.rebate.income_limit)
    rebate = line("rebate_87a", "Less: rebate", "બાદ: રિબેટ", rebate, "87A")
    after_rebate = line("tax_after_rebate", "Tax after rebate", "રિબેટ બાદ વેરો", tax - rebate)
    rate, sur = _surcharge(r, slabs, total_income, after_rebate)
    sur = line("surcharge", "Add: surcharge", "ઉમેરો: સરચાર્જ", sur, rate=fmt(rate))
    cess = line(
        "cess",
        "Add: health and education cess",
        "ઉમેરો: આરોગ્ય અને શિક્ષણ ઉપકર",
        (after_rebate + sur) * pack.cess_percent / HUNDRED,
        rate=fmt(pack.cess_percent),
    )
    total_tax = line(
        "total_tax",
        "Tax payable for the year (rounded)",
        "વર્ષનો ભરવાપાત્ર વેરો (રાઉન્ડ)",
        round_to(after_rebate + sur + cess, pack.round_tax_to),
        "288B",
    )
    return RegimeResult(regime_key, lines, total_income, total_tax, hra if r.hra_exemption else {})


def suggest_monthly_tds(pack: TaxPackDefinition, annual_tax: Decimal, deducted: Decimal, months_left: int) -> dict:
    balance = max(ZERO, annual_tax - deducted)
    if months_left <= 0:
        return {"balance": fmt(balance), "months_left": 0, "monthly": None}
    monthly = round_to(balance / months_left, pack.tds_rounding.to, pack.tds_rounding.mode)
    return {"balance": fmt(balance), "months_left": months_left, "monthly": fmt(monthly)}
