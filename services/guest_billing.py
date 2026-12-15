"""Bounded billing retrieval over the existing FolioReader. No persistence.

COMPLETE means a reconciled current-window snapshot for the stated date range,
never equivalence to an issued invoice. Original and ledger currencies stay separate.
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import Enum
from urllib.parse import quote

from services.guest_folios_models import Money, ReservationRef, ReservationSummary, sum_money
from services.guest_folios_ohip import FolioError, internal_id, money, identifier, validate_target


class Integrity(str, Enum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    INCONSISTENT = "INCONSISTENT"
    UNAVAILABLE = "UNAVAILABLE"


REASONS = {
    "offset": "OPERA returned a different offset. Pagination stopped; ask support to review the API response.",
    "pagination": "Pagination metadata is missing, inconsistent or cannot safely advance.",
    "count": "The reported row count does not agree with the returned transactions; its counting unit needs confirmation.",
    "duplicate": "Repeated transaction identifiers were returned. No records were silently removed.",
    "scope": "A transaction belongs to a different billing window.",
    "currency": "Ledger currency is missing, invalid or conflicting. Original posting currencies are shown separately; no conversion is applied.",
    "amount": "A transaction amount or identifier is invalid. The affected record cannot be normalized.",
    "sides": "Some debit or credit amounts are not supplied. Missing amounts are not treated as zero.",
    "balance": "OPERA did not supply a comparable window balance.",
    "reconciliation": "Calculated debits less credits do not match the OPERA window balance.",
    "summary": "OPERA returned summary/grouped data rather than individual transactions.",
    "details": "OPERA did not return a transaction collection for this window.",
    "restricted": "This billing window is confidential; its transactions are withheld.",
    "budget": "The bounded retrieval limit was reached. Retained transactions remain partial.",
    "changed": "OPERA balance or pagination totals changed between pages. Reload before exporting.",
    "transport": "OHIP retrieval failed. Check connectivity or permissions and start a new search.",
    "range": "A verified date range of at most 30 days is required for a complete billing statement.",
    "warnings": "OPERA returned warnings. Support must review them before export.",
    "dates": "Transaction dates are missing or outside the requested period.",
}
INCONSISTENCIES = {"offset", "count", "duplicate", "scope", "currency", "amount", "reconciliation", "changed", "dates"}
PAGE_SIZE = 20
MAX_PAGES = 25
MAX_TRANSACTIONS = 4000


def scalar(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise FolioError("Unexpected billing field type.")
    return str(value)


def parse_date(value):
    try:
        return date.fromisoformat(value[:10]) if isinstance(value, str) else None
    except ValueError:
        return None


def exact_total(values):
    values = tuple(v for v in values if v is not None)
    if not values:
        return None
    currencies = {v.currency for v in values}
    if len(currencies) != 1:
        return None
    return sum_money(values, next(iter(currencies)))


def observed_money(value):
    parsed = money(value)
    return Money(*parsed) if parsed else None


def observed_posted_money(value, hotel_id):
    """Sandy Lane's explicit same-unit rule; never convert or mutate source.

    Ledger sides retain their existing contract. The caller retains the raw
    posted code in source_ids and the complete observation in captured pages.
    """
    if hotel_id == "SANDYL" and isinstance(value, dict) and value.get("currencyCode") == "BDS":
        value = {**value, "currencyCode": "BBD"}
    return observed_money(value)


@dataclass(frozen=True, repr=False)
class BillingTransaction:
    hotel_id: str
    reservation_id: str
    window: int
    transaction_id: str
    business_date: str | None
    posting_date: str | None
    posting_time: str | None
    code: str | None
    description: str | None
    transaction_type: str | None
    debit: Money | None
    credit: Money | None
    posted: Money | None
    signed_amount: Decimal | None
    tax: Money | None = None  # No tax amount is defined in summaryPostingType.
    reference: str | None = None
    folio_id: str | None = None
    source_ids: tuple = ()
    amount_states: tuple = ()
    different_original_reservation: bool | None = None
    explicit_window: bool = False

    @property
    def charge_amount(self):
        """OPERA debitAmount, with its own currency and original sign.

        Alias existing persisted evidence; absent/null never becomes zero.
        """
        return self.debit

    @property
    def credit_amount(self):
        """OPERA creditAmount; negative credits remain in Credits."""
        return self.credit


@dataclass(repr=False)
class BillingWindow:
    number: int
    transactions: list[BillingTransaction] = field(default_factory=list)
    balance: Money | None = None
    reported_totals: dict = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    status: Integrity = Integrity.PARTIAL
    source: str = "getFolio"
    next_offset: int | None = None
    terminal: bool = False
    expected_count: int | None = None
    returned_offset: int | None = None
    requested_offset: int = 0
    pages: int = 1
    confidential: bool = False
    empty: bool = False
    period: tuple[date, date] | None = None

    def issue(self, code):
        if code not in self.issues:
            self.issues.append(code)

    @property
    def debits(self):
        return exact_total(t.debit for t in self.transactions)

    @property
    def credits(self):
        return exact_total(t.credit for t in self.transactions)

    @property
    def net(self):
        debit, credit = self.debits, self.credits
        if self.empty and not self.transactions and self.balance and self.balance.amount == 0:
            return Money(Decimal(0), self.balance.currency)
        if debit is None or credit is None or debit.currency != credit.currency:
            return None
        return sum_money((debit, Money(credit.amount.copy_negate(), credit.currency)), debit.currency)

    def validate(self):
        # Recompute financial evidence after merging pages; retrieval issues persist.
        self.issues = [i for i in self.issues if i not in ("sides", "balance", "reconciliation", "range")]
        if self.confidential:
            self.transactions.clear()
            self.issue("restricted")
            self.status = Integrity.UNAVAILABLE
            return self
        if self.period is None:
            self.issue("range")
        elif any(parse_date(t.business_date) is None or not self.period[0] <= parse_date(t.business_date) <= self.period[1]
                 for t in self.transactions):
            self.issue("dates")
        ids = [t.transaction_id for t in self.transactions]
        if len(ids) != len(set(ids)):
            self.issue("duplicate")
        codes = {m.currency for t in self.transactions for m in (t.debit, t.credit) if m}
        if self.balance:
            codes.add(self.balance.currency)
        if len(codes) > 1:
            self.issue("currency")
        if any(t.debit is None or t.credit is None for t in self.transactions):
            self.issue("sides")
        if self.balance is None:
            self.issue("balance")
        elif self.empty and not self.transactions and self.balance.amount != 0:
            self.issue("reconciliation")
        if not self.transactions and not self.empty:
            self.issue("details")
        if self.terminal and self.expected_count is not None and self.expected_count != self.requested_offset + len(self.transactions):
            self.issue("count")
        if self.terminal and self.requested_offset == 0 and "sides" not in self.issues and self.balance and self.net:
            if self.net != self.balance:
                self.issue("reconciliation")
        if any(i in INCONSISTENCIES for i in self.issues):
            self.status = Integrity.INCONSISTENT
        elif not self.transactions and "transport" in self.issues:
            self.status = Integrity.UNAVAILABLE
        elif self.issues or not self.terminal:
            self.status = Integrity.PARTIAL
        else:
            self.status = Integrity.COMPLETE
        return self


@dataclass(repr=False)
class BillingSnapshot:
    reservation: ReservationSummary
    windows: list[BillingWindow] = field(default_factory=list)
    error: str | None = None


def normalize_transaction(posting, folio, rid, window, *, hotel_id="SANDYL"):
    if not isinstance(posting, dict):
        raise FolioError("Invalid transaction.")
    tid = scalar(posting.get("transactionNo"))
    if not tid or not tid.strip():
        raise FolioError("Missing transaction identity.")
    if posting.get("folioWindowNo", window) != window:
        raise FolioError("Transaction window mismatch.")
    signed = posting.get("transactionAmount")
    if signed is not None:
        if isinstance(signed, bool) or not isinstance(signed, (str, int, Decimal)):
            raise FolioError("Invalid signed amount.")
        signed = Decimal(str(signed))
        if not signed.is_finite():
            raise FolioError("Invalid signed amount.")
    time = posting.get("postingTime")
    time = scalar(time.get("time")) if isinstance(time, dict) else None
    ids = []
    for item in posting.get("financialTransactionIdList", []):
        if not isinstance(item, dict):
            raise FolioError("Invalid source identity.")
        ids.append((scalar(item.get("type")), scalar(item.get("id"))))
    for key in ("referenceTransactionNo", "receiptNo", "reversePaymentTransactionNo"):
        if posting.get(key) is not None:
            ids.append((key, scalar(posting[key])))
    for key in ("internalFolioWindowID", "folioSeqNo", "invoiceNo"):
        if folio.get(key) is not None:
            ids.append((key, scalar(folio[key])))
    posted = observed_posted_money(posting.get("postedAmount"), hotel_id)
    if (hotel_id == "SANDYL" and isinstance(posting.get("postedAmount"), dict)
            and posting["postedAmount"].get("currencyCode") == "BDS"):
        ids.extend((("postedAmount.currencyCode", "BDS"),
                    ("postedAmount.currencyRule", "SANDYL:BDS->BBD/v1")))
    original = posting.get("originalReservationInformation")
    original_id = original.get("originalReservationId") if isinstance(original, dict) else None
    transferred = str(original_id) != rid if isinstance(original_id, (str, int)) and str(original_id) else None
    states = []
    for key in ("debitAmount", "creditAmount", "postedAmount"):
        if key not in posting:
            state = "omitted"
        elif posting[key] is None:
            state = "null"
        else:
            observation = posted if key == "postedAmount" else observed_money(posting[key])
            state = "zero" if observation.amount == 0 else "nonzero"
        states.append((key, state))
    return BillingTransaction(
        hotel_id, rid, window, tid, scalar(posting.get("transactionDate")),
        scalar(posting.get("postingDate")), time, scalar(posting.get("transactionCode")),
        scalar(posting.get("transactionDescription")), scalar(posting.get("transactionType")),
        observed_money(posting.get("debitAmount")), observed_money(posting.get("creditAmount")),
        posted, signed,
        reference=scalar(posting.get("reference")), folio_id=scalar(folio.get("folioNoWithPrefix", folio.get("folioNo"))),
        source_ids=tuple(ids), amount_states=tuple(states), different_original_reservation=transferred,
        explicit_window="folioWindowNo" in posting)


def parse_windows(payload, rid, *, offset=0, selected=None, alternative=False, period=None):
    if not isinstance(payload, dict):
        raise FolioError("Invalid billing response.",
                        subcategory="invalid_response_contract")
    info = payload.get("reservationFolioInformation")
    if alternative:
        # A schema-permitted omission supplies neither reservation identity nor
        # financial evidence. Never interpret it as an empty ledger or retry
        # through another endpoint implicitly.
        if "reservationFolioInformation" not in payload:
            raise FolioError("Missing transaction reservation information; completeness not established.",
                            subcategory="missing_reservation_folio_information")
        if not isinstance(info, list):
            raise FolioError("Invalid transaction reservation information.",
                            subcategory="invalid_type")
        if not info:
            raise FolioError("Empty transaction reservation information; completeness not established.",
                            subcategory="empty_list")
        if len(info) != 1:
            raise FolioError("Ambiguous transaction response.",
                            subcategory="multiple_elements")
        info = info[0]
    reservation = info.get("reservationInfo") if isinstance(info, dict) else None
    if not isinstance(reservation, dict) or reservation.get("hotelId") != "SANDYL" or internal_id(reservation) != rid:
        raise FolioError("Billing response identity mismatch.",
                        subcategory="reservation_identity_mismatch")
    sources = info.get("folioWindows")
    if not isinstance(sources, list) or len(sources) > 64:
        raise FolioError("Invalid billing windows.",
                        subcategory="invalid_window_inventory")
    result, seen = [], set()
    for source in sources:
        number = source.get("folioWindowNo") if isinstance(source, dict) else None
        if type(number) is not int or number < 1 or number in seen:
            raise FolioError("Invalid or duplicate billing window.",
                            subcategory="window_identity_mismatch")
        seen.add(number)
        # Servers can return metadata for other windows even with a filter.
        # Only the selected window's transactions can enter this result.
        if selected is not None and number != selected:
            continue
        w = BillingWindow(number, source="getGuestsTransactions" if alternative else "getFolio", period=period,
                          requested_offset=offset)
        result.append(w)
        if source.get("confidential", False) is not False:
            w.confidential = True
            w.validate()
            continue
        if payload.get("warnings") or info.get("warnings") or source.get("warnings"):
            w.issue("warnings")
        w.empty = source.get("emptyWindow") is True
        try:
            w.balance = observed_money(source.get("balance"))
            w.reported_totals = {k: observed_money(source[k]) for k in ("revenue", "payment", "debitRevenue", "debitPayment") if source.get(k) is not None}
        except (ValueError, FolioError):
            w.issue("currency")
        folios = source.get("folios", [] if w.empty else None)
        if not isinstance(folios, list):
            w.issue("details")
            folios = []
        for folio in folios:
            postings = folio.get("postings") if isinstance(folio, dict) else None
            if not isinstance(postings, list):
                w.issue("details")
                continue
            for posting in postings:
                if len(w.transactions) >= MAX_TRANSACTIONS:
                    w.issue("budget")
                    break
                try:
                    if isinstance(posting, dict) and posting.get("folioWindowNo", number) != number:
                        w.issue("scope")
                        continue
                    transaction = normalize_transaction(posting, folio, rid, number)
                    w.transactions.append(transaction)
                    if posting.get("groupByCount", 1) != 1:
                        w.issue("summary")
                except (FolioError, ValueError, TypeError, ArithmeticError):
                    w.issue("amount")
        if source.get("billingSummary") is not False and source.get("billingSummary") is not None:
            w.issue("summary")
        if w.empty and w.transactions and not alternative:
            w.issue("count")
        numeric = ("offset", "limit", "count", "totalResults", "totalPages")
        if any(k in source and (type(source[k]) is not int or not 0 <= source[k] <= 1_000_000) for k in numeric):
            w.issue("pagination")
            w.validate()
            continue
        w.returned_offset = source.get("offset")
        w.expected_count = source.get("totalResults")
        if source.get("offset", offset) != offset:
            w.issue("offset")
        if "count" in source and source["count"] != len(w.transactions):
            w.issue("count")
        if not alternative and (len(w.transactions) > PAGE_SIZE or source.get("limit", PAGE_SIZE) != PAGE_SIZE):
            w.issue("pagination")
        if "totalPages" in source and w.expected_count is not None and not alternative:
            if source["totalPages"] != (w.expected_count + PAGE_SIZE - 1) // PAGE_SIZE:
                w.issue("pagination")
        more = source.get("hasMore", False)  # folioWindowType: absent means all rows fetched.
        if type(more) is not bool:
            w.issue("pagination")
        else:
            w.terminal = not more
            if more and not alternative:
                if source.get("limit") == PAGE_SIZE and len(w.transactions) == PAGE_SIZE and "offset" in source:
                    w.next_offset = offset + PAGE_SIZE
                else:
                    w.issue("pagination")
            elif more:
                # getGuestsTransactions has no documented limit/offset inputs.
                w.issue("pagination")
        if w.expected_count is not None:
            if w.expected_count < offset + len(w.transactions) or w.terminal and w.expected_count != offset + len(w.transactions):
                w.issue("count")
        if w.issues:
            w.next_offset = None
        w.validate()
    if selected is not None and len(result) != 1:
        raise FolioError("Selected billing window was not returned.",
                        subcategory="window_identity_mismatch")
    return result


class BillingService:
    def __init__(self, reader):
        self.reader = reader

    def resolve(self, confirmation):
        rows = self.reader.search(confirmation=confirmation)
        if len(rows) != 1:
            raise FolioError("No unique reservation matched this confirmation.")
        row = rows[0]
        stay = row.get("roomStay", {})
        if not isinstance(stay, dict):
            stay = {}
        return ReservationSummary(ReservationRef("SANDYL", internal_id(row), confirmation),
            room=scalar(stay.get("roomId")), arrival=parse_date(stay.get("arrivalDate")),
            departure=parse_date(stay.get("departureDate")))

    def page(self, rid, *, selected=None, offset=0, period=None, alternative=False):
        identifier(rid)
        if selected is not None and (type(selected) is not int or selected < 1):
            raise FolioError("Invalid window.")
        if period is not None and (len(period) != 2 or not all(type(d) is date for d in period)
                                   or not 0 <= (period[1] - period[0]).days < 30):
            raise FolioError("Choose a date range of at most 30 days.")
        validate_target(self.reader.client.config, self.reader.access)
        if alternative:
            params = [("reservationList", rid), ("includeGenerates", "true"),
                ("includeTransactionsWithFolioNo", "true"), ("includeTransactionsWithARInvoiceNo", "true"),
                ("includeTransactionsWithManualPostingOnly", "false"), ("billingSummary", "false")]
            if selected is not None:
                params.append(("windowNo", selected))
            if period:
                params += [("startDate", period[0].isoformat()), ("endDate", period[1].isoformat())]
            path = "/csh/v1/hotels/SANDYL/transactions"
        else:
            if type(offset) is not int or offset < 0:
                raise FolioError("Invalid offset.")
            params = [("fetchInstructions", v) for v in ("Reservation", "Windowbalances", "Postings")]
            params += [("summaryOnly", "false"), ("guestPayOnly", "false"), ("includeFolioHistory", "false"),
                ("reservationBalanceOnly", "false"), ("limit", PAGE_SIZE), ("offset", offset)]
            if selected is not None:
                params.append(("folioWindowNo", selected))
            if period:
                params += [("start", period[0].isoformat()), ("end", period[1].isoformat())]
            path = "/csh/v1/hotels/SANDYL/reservations/" + quote(rid, safe="") + "/folios"
        from services.folio_acquisition_journal import journal_failure
        operation = "getGuestsTransactions" if alternative else "getFolio"
        try:
            payload = self.reader.get(path, params)
        except Exception as error:
            journal_failure("read", operation, error, getattr(error, "status_code", None))
            raise
        try:
            return parse_windows(payload, rid, offset=offset,
                                 selected=selected, alternative=alternative, period=period)
        except Exception as error:
            if isinstance(error, FolioError):
                error.capture_endpoint = "transactions" if alternative else "reservation_folios"
            # The reader exposes decoded payload only; do not invent HTTP 200.
            journal_failure("parse", operation, error)
            raise

    def load(self, reservation):
        # Initial inventory is intentionally partial until the user chooses a range.
        snapshot = BillingSnapshot(reservation)
        try:
            snapshot.windows = self.page(reservation.reference.reservation_id)
        except Exception:
            snapshot.error = REASONS["transport"]
        return snapshot

    def retrieve(self, rid, number, *, period=None, alternative=False, max_pages=MAX_PAGES):
        if type(max_pages) is not int or not 1 <= max_pages <= MAX_PAGES:
            raise FolioError("Invalid retrieval budget.")
        try:
            combined = self.page(rid, selected=number, period=period, alternative=alternative)[0]
        except Exception:
            return BillingWindow(number, issues=["transport"], status=Integrity.UNAVAILABLE, period=period)
        while combined.next_offset is not None and combined.pages < max_pages:
            next_offset = combined.next_offset
            try:
                page = self.page(rid, selected=number, offset=next_offset, period=period)[0]
            except Exception:
                combined.issue("transport")
                combined.next_offset = None
                break
            old_ids = {t.transaction_id for t in combined.transactions}
            if any(t.transaction_id in old_ids for t in page.transactions):
                combined.issue("duplicate")
                combined.next_offset = None
                break
            if page.balance != combined.balance or page.expected_count != combined.expected_count:
                combined.issue("changed")
                combined.next_offset = None
                break
            # Validate the aggregate count only after combining; a terminal page
            # does not contain all rows previously retrieved.
            page.issues = [i for i in page.issues if i not in ("reconciliation", "sides", "balance", "range")]
            if page.returned_offset != next_offset:
                page.issue("offset")
            if page.issues:
                for issue in page.issues:
                    combined.issue(issue)
                combined.next_offset = None
                break
            combined.transactions.extend(page.transactions)
            combined.pages += 1
            combined.terminal, combined.next_offset = page.terminal, page.next_offset
        if combined.next_offset is not None:
            combined.issue("budget")
            combined.next_offset = None
        return combined.validate()


def historical_comparison(window, reference):
    """User-supplied comparator; gross historical total is not a current balance."""
    observed = window.debits
    if observed is None or observed.currency != reference.currency:
        return {"status": "NOT_COMPARABLE", "difference": None}
    difference = sum_money((observed, Money(reference.amount.copy_negate(), reference.currency)), reference.currency)
    return {"status": "OBSERVED_MATCH" if difference.amount == 0 else "OBSERVED_DIFFERENCE",
            "difference": difference, "historical_identity": "UNVERIFIED"}


def reconciliation_metadata(window):
    """Closed aggregate vocabulary only; no guest fields, identifiers or remote text."""
    result = {"rows": len(window.transactions),
        "unique_ids": len({t.transaction_id for t in window.transactions}),
        "duplicate_extra_rows": len(window.transactions) - len({t.transaction_id for t in window.transactions}),
        "explicit_window_rows": sum(t.explicit_window for t in window.transactions),
        "different_original_reservation_rows": sum(t.different_original_reservation is True for t in window.transactions),
        "original_reservation_unknown_rows": sum(t.different_original_reservation is None for t in window.transactions),
        "negative_debit_rows": sum(t.debit is not None and t.debit.amount < 0 for t in window.transactions),
        "negative_credit_rows": sum(t.credit is not None and t.credit.amount < 0 for t in window.transactions)}
    result["types"] = {key: sum(t.transaction_type == key for t in window.transactions) for key in ("Revenue", "Payment", "Wrapper")}
    result["types"]["other_or_unknown"] = sum(t.transaction_type not in ("Revenue", "Payment", "Wrapper") for t in window.transactions)
    result["amount_presence"] = {key: {state: sum(dict(t.amount_states).get(key, "unknown") == state for t in window.transactions)
        for state in ("omitted", "null", "zero", "nonzero", "unknown")} for key in ("debitAmount", "creditAmount", "postedAmount")}
    return result
