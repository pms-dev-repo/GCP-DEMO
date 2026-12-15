"""English date formatting for Sandy Lane guest letters."""
from datetime import date, datetime
import re

MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
          "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def format_guest_letter_date(value, *, keep_time: bool = False) -> str:
    """Format a reservation date while preserving blanks and existing fallbacks."""
    if value is None:
        return ""
    text = str(value).strip()
    if isinstance(value, date):
        parsed = value
    else:
        parsed = None
        iso = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:[T ]\d{2}:\d{2}.*)?", text)
        if iso:
            try:
                parsed = date.fromisoformat(iso[1])
            except ValueError:
                return text
        elif not keep_time:
            for pattern in ("%d %B %Y", "%d %b %Y", "%b-%d-%Y"):
                try:
                    parsed = datetime.strptime(text, pattern).date()
                    break
                except ValueError:
                    continue
        if parsed is None:
            return text
    formatted = f"{MONTHS[parsed.month - 1]}-{parsed.day:02d}-{parsed.year:04d}"
    if keep_time and (time := re.match(r"^\d{4}-\d{2}-\d{2}[T ](\d{2}:\d{2})", text)):
        return f"{formatted} {time[1]}"
    return formatted
