"""Pure GF-02B.1 contracts; no OHIP payload mapping or I/O.

Amounts are explicit signed observations, not inferred payments/taxes/balances.
Completeness is an assertion by a future validated adapter, never by row count.
ISO codes are a local allowlist; no precision/rounding or FX rules are assumed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from enum import Enum


# ISO 4217 monetary/fund codes. XXX (no currency) and XTS (testing) excluded.
CURRENCY_CODES = frozenset("""
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND
BOB BOV BRL BSD BTN BWP BYN BZD CAD CDF CHE CHF CHW CLF CLP CNY COP COU
CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP
GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES
KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD
MMK MNT MOP MRU MUR MVR MWK MXN MXV MYR MZN NAD NGN NIO NOK NPR NZD OMR
PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD
SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS
UAH UGX USD USN UYI UYU UYW UZS VED VES VND VUV WST XAF XAG XAU XBA XBB
XBC XBD XCD XCG XDR XOF XPD XPF XPT XSU XUA YER ZAR ZMW ZWG
""".split())


class AccessState(Enum):
    ALLOWED = "allowed"
    DENIED = "denied"
    UNKNOWN = "unknown"


class Confidentiality(Enum):
    VISIBLE = "visible"
    CONFIDENTIAL = "confidential"
    UNKNOWN = "unknown"


class Completeness(Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    UNKNOWN = "unknown"


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def _text(value: object) -> None:
    _require(isinstance(value, str) and bool(value.strip()) and value == value.strip(),
             "Expected nonempty text without surrounding whitespace.")


def _enum(value: object, kind: type[Enum]) -> None:
    _require(isinstance(value, kind), "Explicit state required.")


def _tuple(value: object, kind: type) -> None:
    _require(isinstance(value, tuple) and all(isinstance(x, kind) for x in value),
             "Expected immutable typed collection.")


@dataclass(frozen=True, repr=False)
class AccessContext:
    """Resolved caller permission, not an authentication or authorization provider."""
    subject_id: str
    hotel_id: str
    state: AccessState

    def __post_init__(self):
        _text(self.subject_id)
        _text(self.hotel_id)
        _enum(self.state, AccessState)

    def permits(self, hotel_id: str) -> bool:
        return self.state is AccessState.ALLOWED and self.hotel_id == hotel_id and hotel_id in {"SANDYL", "GCPHOTEL"}


@dataclass(frozen=True, repr=False)
class ReservationSearchCriteria:
    confirmation: str | None = None
    name: str | None = None
    room: str | None = None

    def __post_init__(self):
        values = (self.confirmation, self.name, self.room)
        _require(sum(v is not None for v in values) == 1, "Exactly one search criterion required.")
        for value in values:
            if value is not None:
                _text(value)


@dataclass(frozen=True, repr=False)
class ReservationRef:
    hotel_id: str
    reservation_id: str
    confirmation: str | None = None

    def __post_init__(self):
        _text(self.hotel_id)
        _text(self.reservation_id)
        if self.confirmation is not None:
            _text(self.confirmation)


@dataclass(frozen=True, repr=False)
class ReservationSummary:
    reference: ReservationRef
    guest_name: str | None = None
    room: str | None = None
    arrival: date | None = None
    departure: date | None = None

    def __post_init__(self):
        _require(isinstance(self.reference, ReservationRef), "Reservation reference required.")
        for value in (self.guest_name, self.room):
            if value is not None:
                _text(value)
        for value in (self.arrival, self.departure):
            _require(value is None or type(value) is date, "Expected date.")
        if self.arrival is not None and self.departure is not None:
            _require(self.arrival <= self.departure, "Invalid stay dates.")


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self):
        _require(isinstance(self.amount, Decimal) and self.amount.is_finite(), "Finite Decimal required.")
        _require(isinstance(self.currency, str) and self.currency in CURRENCY_CODES,
                 "Explicit supported ISO 4217 currency required.")


def sum_money(values: tuple[Money, ...], currency: str) -> Money:
    """Exact observed sum; does not claim to be an opening or closing balance."""
    _tuple(values, Money)
    Money(Decimal(0), currency)
    _require(all(v.currency == currency for v in values), "Mixed currencies cannot be summed.")
    # Enough significant digits even with widely separated exponents; isolated
    # from the caller's decimal precision, rounding mode and inexact traps.
    if not values:
        return Money(Decimal(0), currency)
    low = min(v.amount.as_tuple().exponent for v in values)
    high = max(v.amount.adjusted() for v in values)
    with localcontext() as ctx:
        ctx.prec = max(1, high - low + len(str(len(values))) + 2)
        return Money(sum((v.amount for v in values), Decimal(0)), currency)


@dataclass(frozen=True, repr=False)
class Posting:
    """Signed amount supplied explicitly by caller; no inferred debit/credit semantics."""
    window_id: str
    amount: Money
    posting_id: str | None = None
    folio_id: str | None = None
    description: str | None = None

    def __post_init__(self):
        _text(self.window_id)
        _require(isinstance(self.amount, Money), "Money required.")
        for value in (self.posting_id, self.folio_id, self.description):
            if value is not None:
                _text(value)


@dataclass(frozen=True, repr=False)
class PageInfo:
    """Opaque continuation evidence only; does not implement remote pagination."""
    completeness: Completeness
    has_more: bool | None = None
    continuation: str | None = None

    def __post_init__(self):
        _enum(self.completeness, Completeness)
        _require(self.has_more is None or type(self.has_more) is bool, "Invalid has_more.")
        if self.continuation is not None:
            _text(self.continuation)
        if self.completeness is Completeness.COMPLETE:
            _require(self.has_more is False and self.continuation is None,
                     "Complete pages require explicit end evidence.")


@dataclass(frozen=True, repr=False)
class FolioWindow:
    window_id: str
    access: AccessState
    confidentiality: Confidentiality
    page: PageInfo
    postings: tuple[Posting, ...] = ()
    ohip_balances: tuple[Money, ...] = ()

    def __post_init__(self):
        _text(self.window_id)
        _enum(self.access, AccessState)
        _enum(self.confidentiality, Confidentiality)
        _require(isinstance(self.page, PageInfo), "PageInfo required.")
        _tuple(self.postings, Posting)
        _tuple(self.ohip_balances, Money)
        _require(len({m.currency for m in self.ohip_balances}) == len(self.ohip_balances),
                 "Ambiguous duplicate balance currency.")
        _require(all(p.window_id == self.window_id for p in self.postings), "Posting window mismatch.")
        _require(self.is_visible or not (self.postings or self.ohip_balances),
                 "Restricted windows cannot contain financial content.")
        if self.page.completeness is Completeness.COMPLETE:
            _require(self.is_visible, "Restricted window cannot be complete.")
            _require(bool(self.ohip_balances), "Complete window requires reported balance.")
            _require({p.amount.currency for p in self.postings} <= {m.currency for m in self.ohip_balances},
                     "Complete window has postings without a reported currency balance.")
            _require(all(m.amount == 0 or any(p.amount.currency == m.currency for p in self.postings)
                         for m in self.ohip_balances),
                     "Nonzero balance without details in its currency is incomplete.")

    @property
    def is_visible(self) -> bool:
        return self.access is AccessState.ALLOWED and self.confidentiality is Confidentiality.VISIBLE

    def observed_posting_totals(self) -> tuple[Money, ...]:
        """Per currency, per window; deliberately separate from OHIP balances.

        Empty details produce no calculated amount (absence is not zero).
        A partial window returns only the sum of observed postings.
        """
        return tuple(sum_money(tuple(p.amount for p in self.postings if p.amount.currency == code), code)
                     for code in sorted({p.amount.currency for p in self.postings}))


@dataclass(frozen=True, repr=False)
class FolioSnapshot:
    context: AccessContext
    reservation: ReservationRef
    page: PageInfo
    windows: tuple[FolioWindow, ...] = field(default_factory=tuple)

    def __post_init__(self):
        _require(isinstance(self.context, AccessContext), "AccessContext required.")
        _require(isinstance(self.reservation, ReservationRef), "Reservation reference required.")
        _require(isinstance(self.page, PageInfo), "PageInfo required.")
        _tuple(self.windows, FolioWindow)
        _require(len({w.window_id for w in self.windows}) == len(self.windows), "Duplicate window identity.")
        permitted = self.context.permits(self.reservation.hotel_id)
        _require(permitted or not self.windows, "Access does not permit snapshot content.")
        if self.page.completeness is Completeness.COMPLETE:
            _require(permitted and all(w.page.completeness is Completeness.COMPLETE for w in self.windows),
                     "Snapshot has unresolved access or incomplete windows.")
