"""Upload validation and content-addressed file storage."""

from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path

from fastapi import HTTPException, UploadFile, status

from app.core.config import get_settings

PDF_MAGIC = b"%PDF-"
ALLOWED_CONTENT_TYPES = {"application/pdf", "application/x-pdf", "application/octet-stream", ""}


def safe_filename(name: str) -> str:
    name = Path(name or "lecture.pdf").name
    name = re.sub(r"[^\w.\- ()äöüÄÖÜß]", "_", name).strip() or "lecture.pdf"
    return name[:200]


async def read_validated_pdf(upload: UploadFile) -> tuple[bytes, str]:
    """Stream the upload with a hard size cap and check type + PDF magic bytes. Returns (bytes, sha256)."""
    s = get_settings()
    filename = safe_filename(upload.filename or "")
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only PDF files are accepted")
    if (upload.content_type or "").split(";")[0].strip().lower() not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, f"Unsupported content type {upload.content_type}")
    h = hashlib.sha256()
    buf = bytearray()
    while chunk := await upload.read(1024 * 1024):
        buf.extend(chunk)
        h.update(chunk)
        if len(buf) > s.max_upload_bytes:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, f"File exceeds {s.max_upload_mb} MB")
    if len(buf) < 64 or not bytes(buf[:1024]).lstrip().startswith(PDF_MAGIC):
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "File is not a valid PDF")
    if b"%%EOF" not in bytes(buf[-2048:]) and b"%%EOF" not in bytes(buf):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "PDF appears truncated")
    try:  # make sure the PDF actually opens (and is not encrypted)
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(bytes(buf))
        n = len(doc)
        doc.close()
        if n == 0:
            raise ValueError("no pages")
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Cannot open PDF: {e}") from e
    return bytes(buf), h.hexdigest()


def store_pdf(owner_id: uuid.UUID, course_id: uuid.UUID, sha256: str, data: bytes) -> Path:
    root = get_settings().storage_dir / "uploads" / str(owner_id) / str(course_id)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{sha256}.pdf"
    if not path.exists():
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
    return path


def resolve_stored(path_str: str) -> Path:
    """Resolve a stored path and make sure it stays inside the storage dir."""
    root = get_settings().storage_dir.resolve()
    p = Path(path_str).resolve()
    if root not in p.parents:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    return p
