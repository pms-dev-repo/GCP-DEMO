"""Read a bounded list of issued folios without requesting transaction details."""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from postgrest.exceptions import APIError

from services.guest_folios_ohip import FolioError


def load_issued_folios(reader, start: date, end: date, *, include_keys: bool = False) -> list[dict]:
    if not 0 <= (end - start).days < 7:
        raise ValueError("Select up to seven consecutive issue dates.")
    # OHIP omits records in some multi-date searches, even when all pages are read.
    return [
        row
        for offset in range((end - start).days + 1)
        for row in _load_issue_date(reader, start + timedelta(days=offset), include_keys)
    ]


def _load_issue_date(reader, day: date, include_keys: bool) -> list[dict]:
    result = []
    offset = 0
    seen = set()
    for _ in range(10):
        payload = reader.get("/csh/v1/hotels/SANDYL/folioHistory", {
            "folioDate": day.isoformat(), "folioEndDate": day.isoformat(),
            "limit": 50, "offset": offset,
        })
        if not isinstance(payload, dict) or payload.get("warnings"):
            raise FolioError("Issued folio history returned an incomplete response.")
        rows = payload.get("folioHistory", [])
        more = payload.get("hasMore", False)
        if not isinstance(rows, list) or type(more) is not bool or (more and not rows):
            raise FolioError("Issued folio history pagination is invalid.")
        if not rows and "folioHistory" not in payload and payload.get("totalResults") != 0:
            raise FolioError("Issued folio history is missing.")
        for row in rows:
            if row.get("confidential") or row.get("anonymizedFolio"):
                continue
            number = row.get("folioNo")
            if number is None:
                continue
            issued = date.fromisoformat(row["start"][:10])
            if issued != day:
                raise FolioError("OPERA returned a folio outside the requested issue dates.")
            identity = (issued, number, row.get("folioSeqNo"), row.get("folioWindowNo"))
            if identity in seen:
                raise FolioError("OPERA returned a repeated folio during pagination.")
            seen.add(identity)
            money = row.get("folioAmount") or {}
            amount = None
            if money.get("amount") is not None:
                try:
                    value = Decimal(str(money["amount"]))
                    if value.is_finite():
                        amount = format(value, "f")
                except InvalidOperation:
                    pass
            reservation = row.get("reservationInfo") or {}
            item = {
                "Folio": str(number), "Issue date": issued.isoformat(),
                "Window": row.get("folioWindowNo"), "Amount": amount,
                "Currency": money.get("currencyCode"), "Status": row.get("folioStatus"),
                "Room": reservation.get("room"),
            }
            if include_keys:
                sequence = row.get("folioSeqNo")
                if type(sequence) is not int or sequence <= 0:
                    raise FolioError("Issued folio sequence is missing.")
                item["Sequence"] = sequence
                reservation_id = reservation.get("reservationId")
                if isinstance(reservation_id, dict):
                    reservation_id = reservation_id.get("id")
                item["Reservation ID"] = str(reservation_id) if reservation_id else None
            result.append(item)
        if not more:
            return result
        offset += len(rows)
    raise FolioError("Too many results. Select a shorter range of issue dates.")


def load_saved_issued_folios(db, hotel: str, start: date, end: date) -> list[dict]:
    if hotel not in {"SANDYL", "GCPHOTEL"} or not 0 <= (end - start).days < 7:
        raise ValueError("Invalid property or issue dates.")
    rows = []
    base_columns = "folio_number,issue_date,window_number,amount,currency,status"
    columns = base_columns + ",room,confirmation_number"

    def fetch(offset, selected_columns):
        return (db.table("gf_issued_folios")
                .select(selected_columns)
                .eq("hotel_id", hotel).gte("issue_date", start.isoformat()).lte("issue_date", end.isoformat())
                .order("issue_date", desc=True).order("folio_sequence", desc=True)
                .range(offset, offset + 199).execute().data or [])
    for offset in range(0, 1000, 200):
        try:
            page = fetch(offset, columns)
        except APIError as exc:
            if offset or exc.code not in ("42703", "PGRST204"):
                raise
            columns = base_columns
            page = fetch(offset, columns)
        rows.extend({
            "Folio": row["folio_number"], "Issue date": row["issue_date"],
            "Window": row["window_number"], "Amount": str(row["amount"]) if row["amount"] is not None else None,
            "Currency": row["currency"], "Status": row["status"],
            "Room": row.get("room"), "Confirmation number": row.get("confirmation_number"),
        } for row in page)
        if len(page) < 200:
            return rows
    raise FolioError("Too many results. Select a shorter range of issue dates.")
