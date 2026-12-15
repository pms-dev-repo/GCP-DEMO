"""Property-scoped persistent templates. All access is through staff permissions."""
from __future__ import annotations

from datetime import datetime, timezone
import re
from uuid import uuid4

from core.config import load_client_config, get_clients_for_hotel_id
from services.auth_service import current_user, module_allowed
from services.database import get_supabase


def staff_scope(module: str) -> tuple[str, str]:
    user = current_user()
    config = load_client_config()
    permitted_clients = {item["code"] for item in get_clients_for_hotel_id(user.hotel_id)} if user else set()
    if not user or config["client"]["code"] not in permitted_clients or not module_allowed(user.role, module, user.hotel_id):
        raise PermissionError("You do not have access to this property's module.")
    return str(config["client"]["code"]), user.id


def list_templates() -> list[dict]:
    client, _ = staff_scope("templates")
    return get_supabase().table("communication_templates").select("*").eq("client_code", client).order("name").execute().data or []


STYLE_FONTS = ("default", "serif", "sans-serif", "monospace")
STYLE_COLORS = ("default", "navy", "blue", "gray")
STYLE_MARKS = ("bold", "italic", "underline")


def validate_formatting(formatting: dict, content: str) -> dict:
    if not isinstance(formatting, dict) or set(formatting) - {"font", "color", *STYLE_MARKS}:
        raise ValueError("Invalid letter formatting.")
    result = {}
    for key, choices in (("font", STYLE_FONTS), ("color", STYLE_COLORS)):
        value = formatting.get(key, "default")
        if value not in choices:
            raise ValueError("Invalid letter formatting.")
        if value != "default":
            result[key] = value
    # Textarea selections use UTF-16 code units, including for non-BMP characters.
    limit = len(content.encode("utf-16-le")) // 2
    for key in STYLE_MARKS:
        ranges = formatting.get(key, [])
        if not isinstance(ranges, list) or len(ranges) > 1000:
            raise ValueError("Invalid letter formatting.")
        previous_end = 0
        for pair in ranges:
            if (not isinstance(pair, list) or len(pair) != 2 or any(type(value) is not int for value in pair)
                    or not previous_end <= pair[0] < pair[1] <= limit):
                raise ValueError("Invalid letter formatting.")
            previous_end = pair[1]
        if ranges:
            result[key] = ranges
    return result


def save_template(values: dict, template_id: str | None = None, expected_version: int = 0) -> dict:
    client, actor = staff_scope("templates")
    fields = {key: str(values.get(key) or "").strip() for key in ("name", "category", "language", "subject", "content", "status")}
    if not fields["category"]:
        raise ValueError("Template Type is required.")
    if not fields["name"] or not fields["content"]:
        raise ValueError("Name and content are required.")
    if len(fields["content"]) > 20000 or len(fields["subject"]) > 250:
        raise ValueError("Template content or subject is too long.")
    if fields["status"] not in {"Draft", "Active", "Inactive", "Archived"}:
        raise ValueError("Select a valid template status.")
    issues = template_content_issues(fields["subject"] + "\n" + fields["content"])
    if issues:
        raise ValueError(" ".join(issues))
    if "formatting" in values:
        raw_content = str(values.get("content") or "")
        formatting = validate_formatting(values["formatting"], raw_content)
        start = len(raw_content[:len(raw_content) - len(raw_content.lstrip())].encode("utf-16-le")) // 2
        end = start + len(fields["content"].encode("utf-16-le")) // 2
        for key in STYLE_MARKS:
            if key in formatting:
                formatting[key] = [[max(left, start) - start, min(right, end) - start]
                                   for left, right in formatting[key] if left < end and right > start]
        fields["formatting"] = validate_formatting(formatting, fields["content"])
    fields.update(updated_by=actor, updated_at=datetime.now(timezone.utc).isoformat())
    query = get_supabase().table("communication_templates")
    if template_id:
        result = query.update({**fields, "version": expected_version + 1}).eq("client_code", client).eq("id", template_id).eq("version", expected_version).execute()
    else:
        result = query.insert({**fields, "id": str(uuid4()), "client_code": client, "version": 1}).execute()
    if not result.data:
        raise ValueError("This template changed in another session. Reload it before saving.")
    return result.data[0]


def render_template(content: str, values: dict, *, strict: bool = True) -> str:
    names = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", content))
    missing = names - values.keys()
    if missing and strict:
        raise ValueError("Missing template values: " + ", ".join(sorted(missing)))
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), content)


# The existing {{field}} contract is shared with persisted communications and
# local Guest Letters. Guest Letters consumption remains a separate work package.
TEMPLATE_FIELDS = (
    ("guest_first_name", "Guest First Name"),
    ("guest_last_name", "Guest Last Name"),
    ("guest_name", "Guest Full Name"),
    ("confirmation_number", "Confirmation Number"),
    ("arrival_date", "Arrival Date"),
    ("departure_date", "Departure Date"),
    ("room_number", "Room Number"),
    ("room_type", "Room Type"),
    ("hotel_name", "Property Name"),
)
SUPPORTED_FIELDS = frozenset(key for key, _ in TEMPLATE_FIELDS) | frozenset({
    "property_name", "guest_full_name", "full_name", "salutation", "letter_date", "eta", "email",
    "cancellation_date", "cancellation_reason", "guest_link", "purpose", "expires_at",
})
PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def template_content_issues(content: str) -> list[str]:
    issues = []
    unknown = set(PLACEHOLDER.findall(content)) - SUPPORTED_FIELDS
    if unknown:
        issues.append("Unsupported fields: " + ", ".join(sorted(unknown)) + ".")
    remainder = PLACEHOLDER.sub("", content)
    if "{{" in remainder or "}}" in remainder or "{{{" in content or "}}}" in content:
        issues.append("A field is incomplete. Use Insert Field to add a valid field.")
    return issues


def preview_values(property_name: str) -> dict[str, str]:
    """Sample data only; no guest lookup or external write is needed."""
    return {
        "guest_first_name": "Alex", "guest_last_name": "Guest",
        "guest_name": "Alex Guest", "guest_full_name": "Alex Guest", "full_name": "Alex Guest",
        "hotel_name": property_name, "property_name": property_name, "confirmation_number": "EXAMPLE",
        "arrival_date": "10 October 2026", "departure_date": "15 October 2026",
        "room_number": "101", "room_type": "Sample room type", "salutation": "Mx",
        "letter_date": "5 October 2026", "eta": "15:00", "email": "guest@example.com",
        "cancellation_date": "5 October 2026", "cancellation_reason": "Sample reason",
        "guest_link": "[Sample private link]", "purpose": "Sample guest communication",
        "expires_at": "Sample expiry date",
    }
