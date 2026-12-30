"""Files uploaded to a letter, such as the signed scan.

An upload is stored next to the letter's own files in the archive and listed
under the letter. It never changes the letter itself, and there is no way to
delete, replace or rename an upload.
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import PurePosixPath

from sqlalchemy import select
from sqlalchemy.orm import Session

from secretary.db.models import Document, DocumentFile
from secretary.services import archive

MAX_BYTES = 20 * 1024 * 1024
MIME = {
    "pdf": "application/pdf",
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
}
_KIND = {"pdf": "PDF", "docx": "Word", "jpg": "JPG", "jpeg": "JPG", "png": "PNG"}
_PNG = b"\x89PNG\r\n\x1a\n"
_JPEG = b"\xff\xd8\xff"
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MAX_NAME = 255
MAX_DISK_NAME = 40  # keeps paths under Windows' limit for normal project names


def _display_name(name: str) -> str:
    """The part after the last / or \\, without control characters."""
    return _CONTROL.sub("", re.split(r"[\\/]", name)[-1])


def _is_docx(content: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as package:
            return "word/document.xml" in package.namelist()
    except (zipfile.BadZipFile, NotImplementedError, UnicodeDecodeError):
        return False


def _matches(extension: str, content: bytes) -> bool:
    if extension == "pdf":
        return b"%PDF-" in content[:1024]
    if extension == "png":
        return content.startswith(_PNG)
    if extension == "docx":
        return _is_docx(content)
    return content.startswith(_JPEG)


def _check(extension: str, content: bytes) -> None:
    if extension not in MIME:
        raise ValueError("Only PDF, Word (.docx), JPG and PNG files can be uploaded.")
    if not content:
        raise ValueError("The file is empty.")
    if len(content) > MAX_BYTES:
        raise ValueError("The file is larger than 20 MB.")
    if not _matches(extension, content):
        message = f"This does not look like a real {_KIND[extension]} file."
        if extension == "docx":
            message += " A Word file with a password cannot be uploaded."
        raise ValueError(message)


def _folder(doc: Document) -> str:
    known = doc.pdf_file or doc.docx_file
    if known:
        return str(PurePosixPath(known).parent)
    return str(
        PurePosixPath(
            archive.relative_paths(doc.project.name, doc.doc_date, doc.ref)[1]
        ).parent
    )


def list_uploads(session: Session, doc: Document) -> list[DocumentFile]:
    """The letter's uploads, newest first."""
    return list(
        session.scalars(
            select(DocumentFile)
            .where(DocumentFile.document_id == doc.id)
            .order_by(DocumentFile.id.desc())
        )
    )


def _store(session: Session, doc: Document, stem: str, ext: str, content: bytes) -> str:
    """Write the file under a name nothing else has and return its relative path.
    Mode "xb" makes even two tabs at once unable to overwrite each other."""
    folder = _folder(doc)
    archive.absolute(folder).mkdir(parents=True, exist_ok=True)
    prefix = f"{archive.safe_name(doc.ref)}-upload-"
    number = len(list_uploads(session, doc)) + 1
    while True:
        relative = f"{folder}/{prefix}{number}-{stem}.{ext}"
        number += 1
        if session.scalar(select(DocumentFile.id).where(DocumentFile.file == relative)):
            continue
        path = archive.absolute(relative)
        try:
            handle = path.open("xb")
        except FileExistsError:
            continue
        try:
            with handle:
                handle.write(content)
        except OSError:  # a part-written file must not stay behind
            path.unlink(missing_ok=True)
            raise
        return relative


def add_upload(
    session: Session, doc: Document, name: str, content: bytes
) -> DocumentFile:
    """Store `content` as an upload of the letter. Raises ValueError, storing
    nothing, if the file is not allowed or cannot be saved."""
    shown = _display_name(name)
    extension = PurePosixPath(shown).suffix.lstrip(".").lower()
    _check(extension, content)
    stem = archive.safe_name(shown[: -len(extension) - 1])[:MAX_DISK_NAME].strip(" .")
    relative = None
    try:
        relative = _store(session, doc, stem or "_", extension, content)
        upload = DocumentFile(
            document_id=doc.id,
            file=relative,
            original_name=shown[:MAX_NAME],
            size=len(content),
        )
        session.add(upload)
        session.commit()
    except Exception as e:
        session.rollback()
        if relative:
            archive.absolute(relative).unlink(missing_ok=True)
        raise ValueError(f"The file could not be saved: {e}") from e
    return upload
