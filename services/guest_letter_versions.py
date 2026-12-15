"""Private, append-only Sandy Lane Word letter revisions."""
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath
from uuid import UUID, uuid4
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from postgrest.exceptions import APIError

from core.config import load_client_config, module_enabled
from services.database import get_supabase
from services.guest_letter_service import build_guest_letter_context, guest_letter_scope
from services.template_service import staff_scope

TABLE = "guest_letter_versions"
BUCKET = "guest-letter-documents"
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_BYTES = 5 * 1024 * 1024


def validate_docx(data: bytes) -> list[str]:
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("Choose a Word document no larger than 5 MB.")
    try:
        with ZipFile(BytesIO(data)) as archive:
            entries = archive.infolist()
            names = {entry.filename for entry in entries}
            if len(entries) > 500 or len(names) != len(entries) or sum(
                entry.file_size for entry in entries
            ) > 30 * 1024 * 1024:
                raise ValueError("The Word package exceeds the supported limits.")
            if not {"[Content_Types].xml", "_rels/.rels", "word/document.xml"} <= names:
                raise ValueError("The file is not a Word document.")
            for entry in entries:
                name = entry.filename.lower()
                if (
                    entry.flag_bits & 1 or name.startswith("/") or "\\" in name
                    or ".." in PurePosixPath(name).parts or "vbaproject" in name
                    or name.startswith(("word/embeddings/", "word/activex/"))
                ):
                    raise ValueError("The Word file contains unsupported embedded content.")
                if name.endswith((".xml", ".rels")):
                    raw = archive.read(entry)
                    if b"\x00" in raw or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
                        raise ValueError("The Word file contains unsupported XML.")
                    root = ElementTree.fromstring(raw)
                    if name == "[content_types].xml" and any(
                        "macroenabled" in part.get("ContentType", "").lower()
                        for part in root
                    ):
                        raise ValueError("Macro-enabled Word files are not supported.")
                    if name.endswith(".rels") and any(
                        part.get("TargetMode", "").lower() == "external" for part in root
                    ):
                        raise ValueError("Remove external links from the Word file before uploading.")
        document = Document(BytesIO(data))
        lines = []
        for block in document.iter_inner_content():
            if isinstance(block, Paragraph):
                lines.append(block.text)
            elif isinstance(block, Table):
                lines.extend(" | ".join(cell.text for cell in row.cells) for row in block.rows)
        return lines
    except (BadZipFile, ElementTree.ParseError, KeyError, OSError, RuntimeError) as exc:
        raise ValueError("The file is not a readable Word document.") from exc


def _scope(reservation: dict, template_id: str, module: str = "communications"):
    if module == "confirmation_letters":
        client, actor = staff_scope(module)
        config = load_client_config(client)
        if not module_enabled(module, config):
            raise PermissionError("Confirmation Letters is disabled for this property.")
    else:
        client, config = guest_letter_scope()
        _, actor = staff_scope("communications")
    reservation_id = str(reservation.get("reservation_id") or "").strip()
    if client not in {"sandy_lane", "GCPHOTEL"} or reservation.get("client_code") != client or not reservation_id:
        raise PermissionError("An authorized Sandy Lane reservation is required.")
    build_guest_letter_context(reservation, config)
    return client, reservation_id, str(UUID(template_id)), actor


def _query(db, scope):
    client, reservation_id, template_id, _ = scope
    return (db.table(TABLE).select("*").eq("client_code", client)
            .eq("reservation_id", reservation_id).eq("template_id", template_id))


def _latest(db, scope):
    rows = _query(db, scope).order("version", desc=True).limit(1).execute().data or []
    return rows[0] if rows else None


def generated_confirmation_reservations(guests: list[dict], template_ids: list[str]) -> set[str]:
    client, _ = staff_scope("confirmation_letters")
    config = load_client_config(client)
    if client not in {"sandy_lane", "GCPHOTEL"} or not module_enabled("confirmation_letters", config):
        raise PermissionError("An authorized Sandy Lane property is required.")
    reservation_ids = sorted({
        str(guest["reservation_id"]).strip() for guest in guests
        if guest.get("client_code") == client and guest.get("reservation_id")
    })
    if not reservation_ids:
        return set()
    db = get_supabase()
    generated = set()
    for start in range(0, len(reservation_ids), 100):
        rows = (db.table(TABLE).select("reservation_id").eq("client_code", client)
                .eq("version", 1).in_("template_id", template_ids)
                .in_("reservation_id", reservation_ids[start:start + 100]).execute().data or [])
        generated.update(row["reservation_id"] for row in rows)
    return generated


def active_letter_version(reservation: dict, template_id: str, *, module: str = "communications") -> int | None:
    latest = _latest(get_supabase(), _scope(reservation, template_id, module))
    return latest["version"] if latest else None


def load_letter_versions(reservation: dict, template_id: str, *, include_original: bool = False, module: str = "communications"):
    scope = _scope(reservation, template_id, module)
    db = get_supabase()
    latest = _latest(db, scope)
    if not latest:
        return None
    bucket = db.storage.from_(BUCKET)

    def read(row):
        key = row["object_key"]
        if not key.startswith(scope[0] + "/"):
            raise PermissionError("The stored document is outside this property.")
        data = bucket.download(key)
        if len(data) != row["size_bytes"] or sha256(data).hexdigest() != row["sha256"]:
            raise ValueError("The stored Word document could not be verified.")
        return data

    data = read(latest)
    original = None
    if include_original:
        if latest["version"] == 1:
            original = data
        else:
            rows = _query(db, scope).eq("version", 1).limit(1).execute().data or []
            if rows:
                original = read(rows[0])
    return latest["version"], data, original


def save_letter_version(reservation: dict, template_id: str, data: bytes,
                        *, expected_version: int, template_version: int, module: str = "communications") -> int:
    scope = _scope(reservation, template_id, module)
    client, reservation_id, template_id, actor = scope
    validate_docx(data)
    db = get_supabase()
    latest = _latest(db, scope)
    current = latest["version"] if latest else 0
    if current != expected_version:
        raise ValueError("The letter changed in another session. Reload the active version and try again.")
    digest = sha256(data).hexdigest()
    if latest and latest["sha256"] == digest:
        return current
    version = current + 1
    key = f"{client}/{uuid4()}.docx"
    bucket = db.storage.from_(BUCKET)
    bucket.upload(key, data, file_options={"content-type": MIME, "upsert": "false"})
    try:
        db.table(TABLE).insert({
            "client_code": client, "reservation_id": reservation_id,
            "template_id": template_id, "version": version,
            "template_version": latest["template_version"] if latest else template_version,
            "object_key": key, "sha256": digest, "size_bytes": len(data), "created_by": actor,
        }).execute()
    except APIError as exc:
        # On a confirmed conflict the new object has no metadata reference.
        # For ambiguous responses leave it for reconciliation after checking metadata.
        if exc.code == "23505":
            bucket.remove([key])
            raise ValueError("The letter changed in another session. Reload it before uploading.") from exc
        raise
    return version
