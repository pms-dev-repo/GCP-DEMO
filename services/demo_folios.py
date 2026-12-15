from datetime import datetime
from decimal import Decimal

from services.demo import record, reservations, store, today


def issued_folios(code, start, end, number=""):
    issue_date = today(code)
    guests = reservations(code)
    rows = []
    for index, guest in enumerate((guests[2], guests[3]), 1):
        folio = str(196990 + index)
        if start <= issue_date <= end and (not number or folio == number):
            rows.append({
                "Folio": folio, "Issue date": issue_date.isoformat(), "Room": guest["room"],
                "Confirmation number": guest["confirmation_number"], "Window": index,
                "Amount": Decimal("267.50") + Decimal(25 * index), "Currency": "USD",
                "guest": guest, "diagnostic": index == 2,
            })
    return rows


def track_delivery(code, row, recipient, subject):
    timestamp = datetime.now().isoformat(timespec="seconds")
    delivery = {
        "Status": "Sent", "Confirmation": row["Confirmation number"], "Folio": row["Folio"],
        "Window": row["Window"], "Type": 1, "Recipient": recipient, "Timestamp": timestamp,
        "Actor": "Demo Host",
        "events": [{"Time": timestamp, "Event": "Delivery simulated", "Subject": subject}],
    }
    store(code).setdefault("folio_deliveries", []).insert(0, delivery)
    record("Folio email", recipient, row["Folio"], code)


def delivery_history(code, page, confirmation, recipient, status):
    rows = [row for row in store(code).get("folio_deliveries", [])
            if (not confirmation or row["Confirmation"] == confirmation)
            and (not recipient or row["Recipient"].casefold() == recipient.casefold())]
    return [row for row in rows[(page - 1) * 100:page * 100]
            if status == "All" or row["Status"] == status]
