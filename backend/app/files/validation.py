"""Upload checks: type sniffed from the bytes (never trusted from the name or the
browser), file-name sanitising, and safe Content-Disposition headers."""

from __future__ import annotations

import io
import unicodedata
import zipfile
from urllib.parse import quote

PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

# canonical extension first
EXTENSIONS: dict[str, tuple[str, ...]] = {
    PDF: ("pdf",),
    "image/png": ("png",),
    "image/jpeg": ("jpg", "jpeg", "jpe"),
    "image/gif": ("gif",),
    "image/webp": ("webp",),
    "image/tiff": ("tif", "tiff"),
    DOCX: ("docx",),
    XLSX: ("xlsx",),
    PPTX: ("pptx",),
    "text/plain": ("txt",),
    "text/csv": ("csv",),
}

# Shown inline by the preview endpoint. Everything else is a download.
INLINE = frozenset({PDF, "image/png", "image/jpeg", "image/gif", "image/webp"})

# Recognised so they can be refused with a clear reason.
_DANGEROUS = (
    (b"MZ", "application/x-msdownload"),  # Windows .exe/.dll
    (b"\x7fELF", "application/x-executable"),
    (b"\xfe\xed\xfa\xce", "application/x-mach-binary"),
    (b"\xfe\xed\xfa\xcf", "application/x-mach-binary"),
    (b"\xcf\xfa\xed\xfe", "application/x-mach-binary"),
    (b"\xca\xfe\xba\xbe", "application/java-vm"),
    (b"#!", "text/x-script"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "application/x-ole-storage"),  # legacy .doc/.xls (macros)
    (b"Rar!", "application/vnd.rar"),
    (b"7z\xbc\xaf\x27\x1c", "application/x-7z-compressed"),
)


class UploadRejected(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def sniff_mime(data: bytes, filename: str = "") -> str:
    """Return the MIME type the bytes really are. ``filename`` only separates
    text/csv from text/plain once the bytes are known to be plain text."""
    head = data[:16]
    if head.startswith(b"%PDF-"):
        return PDF
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "image/tiff"
    for magic, mime in _DANGEROUS:
        if head.startswith(magic):
            return mime
    if head.startswith(b"PK\x03\x04"):
        return _sniff_zip(data)
    if _is_text(data):
        stripped = data.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
        if stripped.startswith((b"<", b"{\\rtf")):
            return "text/html"  # HTML/SVG/XML can carry script: never accepted
        return "text/csv" if filename.lower().endswith(".csv") else "text/plain"
    return "application/octet-stream"


def _sniff_zip(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = set(z.namelist())
    except (zipfile.BadZipFile, ValueError):
        return "application/octet-stream"
    if "[Content_Types].xml" in names:
        if any(n.startswith("word/") for n in names):
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                return "application/vnd.ms-word.document.macroEnabled.12"
            return DOCX
        if any(n.startswith("xl/") for n in names):
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                return "application/vnd.ms-excel.sheet.macroEnabled.12"
            return XLSX
        if any(n.startswith("ppt/") for n in names):
            return PPTX
    return "application/zip"


def _is_text(data: bytes) -> bool:
    sample = data[:8192]
    if not sample or b"\x00" in sample:
        return False
    try:
        sample.decode("utf-8")
    except UnicodeDecodeError as exc:
        # a multi-byte character cut at the sample boundary is still text
        if exc.start < len(sample) - 3:
            return False
    return True


_RESERVED = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def sanitize_filename(name: str | None, max_len: int = 150) -> str:
    """A display/download name that is safe everywhere: no directories, no control
    characters, no leading dots, Gujarati and other letters kept."""
    name = unicodedata.normalize("NFC", name or "")
    name = name.replace("\\", "/").split("/")[-1]  # drop any directory part (../../x → x)
    out = []
    for ch in name:
        cat = unicodedata.category(ch)
        if cat[0] in "LMN" or ch in " ._-()[]+,":
            out.append(ch)
        elif cat[0] == "Z":
            out.append(" ")
        else:
            out.append("_")
    name = " ".join("".join(out).split()).strip(" .")
    if not name or set(name) <= {"_", "."}:
        name = "file"
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    if stem.split(".")[0].lower() in _RESERVED:
        stem = "_" + stem
    ext = ext[:10]
    stem = stem[: max_len - len(ext) - 1] or "file"
    return f"{stem}.{ext}" if ext else stem


def check_upload(data: bytes, filename: str | None, *, max_bytes: int, allowed: list[str]) -> tuple[str, str]:
    """Validate an upload. Returns (mime_type, safe_filename); raises UploadRejected."""
    if not data:
        raise UploadRejected("empty_file", "The file is empty")
    if len(data) > max_bytes:
        raise UploadRejected("file_too_large", f"File is larger than {max_bytes // (1024 * 1024)} MB")
    safe = sanitize_filename(filename)
    mime = sniff_mime(data, safe)
    if mime not in allowed or mime not in EXTENSIONS:
        raise UploadRejected("file_type_not_allowed", f"This type of file is not allowed ({mime})")
    stem, dot, ext = safe.rpartition(".")
    if not dot:
        stem, ext = safe, ""
    if ext.lower() not in EXTENSIONS[mime]:
        # the name lies about the content (or has no extension): use the real one
        safe = f"{stem if dot else safe}.{EXTENSIONS[mime][0]}"
    return mime, safe


def content_disposition(kind: str, filename: str) -> str:
    """RFC 6266 header with an ASCII fallback and the UTF-8 name (Gujarati names)."""
    ascii_name = "".join(c if 32 <= ord(c) < 127 and c not in '"\\;' else "_" for c in filename) or "file"
    return f"{kind}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"
