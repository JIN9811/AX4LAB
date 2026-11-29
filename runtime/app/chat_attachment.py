"""Decode one bounded Live attachment for a single reference-only question."""
import base64
import hashlib
from io import BytesIO
from pathlib import Path
import tempfile
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict, Field

from backends.llm_backend import LLMImageInput, SUPPORTED_IMAGE_MIME_TYPES
from knowledge.credential_guard import admit_credential_free_text
from knowledge.source_extraction import extract_source

IMAGE_BYTES = 1024 * 1024
TEXT_BYTES = 16 * 1024
DOCX_BYTES = 256 * 1024
MAX_BODY = (IMAGE_BYTES + 2) // 3 * 4 + 32 * 1024
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
FORMATS = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
           ".txt": "text/plain", ".md": "text/markdown", ".docx": DOCX}


class AttachmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: str = Field(min_length=1, max_length=160)
    route_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    filename: str = Field(min_length=1, max_length=120)
    mime_type: str = Field(max_length=100)
    content_b64: str = Field(min_length=4, max_length=(IMAGE_BYTES + 2) // 3 * 4)


def check_docx(raw: bytes) -> None:
    try:
        with ZipFile(BytesIO(raw)) as archive:
            files = archive.infolist()
            if (len(files) > 128 or sum(f.file_size for f in files) > 512 * 1024
                    or len({f.filename for f in files}) != len(files)):
                raise ValueError("DOCX package exceeds the inspection limits")
            for member in files:
                if member.filename == "[Content_Types].xml" or (
                        member.filename.startswith("word/") and member.filename.endswith(".xml")):
                    xml = archive.read(member).lower()
                    if b"\0" in xml or b"<!doctype" in xml or b"<!entity" in xml:
                        raise ValueError("Unsupported DOCX XML encoding or declaration")
            types = ElementTree.fromstring(archive.read("[Content_Types].xml"))
            namespace = "{http://schemas.openxmlformats.org/package/2006/content-types}"
            if not any(row.get("PartName") == "/word/document.xml" and row.get("ContentType") ==
                       "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
                       for row in types.findall(namespace + "Override")):
                raise ValueError("Expected a Word document")
    except (BadZipFile, ElementTree.ParseError, KeyError, RuntimeError, NotImplementedError) as exc:
        raise ValueError("Invalid DOCX package") from exc


def decode(turn: AttachmentInput, options: dict) -> tuple[dict, list[LLMImageInput], str]:
    suffix = Path(turn.filename).suffix.lower()
    if (any(ord(c) < 32 or c in "/\\:" for c in turn.filename) or turn.filename.startswith(".")
            or turn.filename != turn.filename.strip() or suffix not in options["formats"]):
        raise ValueError("Unsupported attachment name or format for the selected endpoint")
    mime = FORMATS[suffix]
    if turn.mime_type != mime and not (suffix == ".md" and turn.mime_type == "text/plain"):
        raise ValueError("File extension and declared MIME type disagree")
    limit = options["formats"][suffix]["max_bytes"]
    if len(turn.content_b64) > (limit + 2) // 3 * 4:
        raise ValueError("Attachment exceeds its size limit")
    raw = base64.b64decode(turn.content_b64, validate=True)
    if not 0 < len(raw) <= limit:
        raise ValueError("Attachment exceeds its size limit or is empty")
    meta = {"filename": turn.filename, "mime_type": mime, "size_bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest()}
    if mime in SUPPORTED_IMAGE_MIME_TYPES:
        try:
            with Image.open(BytesIO(raw)) as frame:
                if (Image.MIME.get(frame.format) != mime or frame.width * frame.height > 2_000_000
                        or getattr(frame, "n_frames", 1) != 1):
                    raise ValueError("Image type, frame count or pixel dimensions are unsupported")
                frame.verify()
            with Image.open(BytesIO(raw)) as frame:
                frame.load()
        except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
            raise ValueError("Invalid raster image") from exc
        return meta, [LLMImageInput(raw, mime, label="user attachment")], ""
    if mime == DOCX:
        check_docx(raw)
    else:
        text = raw.decode("utf-8")
        if any(ord(c) < 32 and c not in "\r\n\t" for c in text):
            raise ValueError("Expected a UTF-8 document without control characters")
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / ("source" + suffix)
        path.write_bytes(raw)
        text = extract_source(path, source_id=meta["sha256"])["markdown"]
    if len(text.encode("utf-8")) > TEXT_BYTES:
        raise ValueError("Extracted text exceeds the Live context limit")
    admit_credential_free_text(text, limit=TEXT_BYTES)
    return meta, [], text


def formats(vision: bool) -> dict:
    return {ext: {"mime_type":mime, "max_bytes":IMAGE_BYTES if mime in SUPPORTED_IMAGE_MIME_TYPES
                  else DOCX_BYTES if mime == DOCX else TEXT_BYTES}
            for ext,mime in FORMATS.items() if vision or mime not in SUPPORTED_IMAGE_MIME_TYPES}
