"""Rendering: email text, Word documents and PDFs."""

from __future__ import annotations

import datetime as dt
import gc
import sys
from pathlib import Path

from docxtpl import DocxTemplate, Listing
from jinja2 import StrictUndefined, TemplateSyntaxError, UndefinedError, meta
from jinja2.sandbox import SandboxedEnvironment

from secretary.db.models import Client, Contact, CustomFieldDef, Project


class RenderError(ValueError):
    """A template could not be rendered. The message is safe to show the user."""


_WD_FORMAT_PDF = 17  # Word's wdFormatPDF

_env = SandboxedEnvironment(undefined=StrictUndefined, autoescape=False)


def _contact_dict(contact: Contact | None) -> dict:
    if contact is None:
        return {"name": "", "email": "", "role": ""}
    return {"name": contact.name, "email": contact.email, "role": contact.role}


def build_context(
    client: Client,
    project: Project,
    contacts: list[Contact],
    date: dt.date,
    ref: str,
    subject: str,
    body: str,
    params: dict,
) -> dict:
    """Everything a template can use. `contact` is the first selected contact."""
    context = {
        "client": {"name": client.name, "abbreviation": client.abbreviation},
        # built-ins last, so a field that shares a built-in name cannot hide it
        "project": {
            **project.custom_values,
            "name": project.name,
            "code": project.code,
            "notes": project.notes,
        },
        "contact": _contact_dict(contacts[0] if contacts else None),
        "contacts": [_contact_dict(c) for c in contacts],
        "date": date.strftime("%d/%m/%Y"),
        "date_long": f"{date.day} {date.strftime('%B %Y')}",
        "date_iso": date.isoformat(),
        "ref": ref,
        "subject": subject,
        "body": body,
    }
    context.update(params)
    return context


def sample_value(definition: CustomFieldDef) -> str:
    """A believable fake value for test renders."""
    if definition.default:
        return definition.default
    return {
        "number": "1000",
        "date": dt.date.today().isoformat(),
        "dropdown": definition.options[0] if definition.options else "",
        "long_text": f"Sample {definition.label}\nsecond line",
    }.get(definition.field_type, f"Sample {definition.label}")


def render_text(template: str, context: dict) -> str:
    """Render subject/body text. Unknown placeholders are errors, not blanks."""
    try:
        return _env.from_string(template).render(context)
    except UndefinedError as e:
        raise RenderError(f"Unknown placeholder: {e.message}") from None
    except TemplateSyntaxError as e:
        raise RenderError(f"Placeholder syntax error: {e.message}") from None
    except Exception as e:  # noqa: BLE001 - e.g. blocked or failing expressions
        raise RenderError(f"The text could not be filled in: {e}") from None


def render_subject(template: str, context: dict) -> str:
    """Like render_text, but always one line: line breaks in a value (a
    multi-line field) must never reach the email header."""
    return " ".join(render_text(template, context).split())


def text_variables(template: str) -> set[str]:
    """Top-level placeholder names used in a subject/body text."""
    try:
        return meta.find_undeclared_variables(_env.parse(template))
    except TemplateSyntaxError as e:
        raise RenderError(f"Placeholder syntax error: {e.message}") from None


def docx_variables(template_path: Path | str) -> set[str]:
    """Top-level placeholder names used in a Word template."""
    try:
        return set(DocxTemplate(str(template_path)).get_undeclared_template_variables())
    except TemplateSyntaxError as e:
        raise RenderError(
            f"Placeholder syntax error in the Word file: {e.message}"
        ) from None
    except Exception as e:  # noqa: BLE001 - missing, corrupt or locked file
        raise RenderError(f"The Word file could not be read: {e}") from None


def render_docx(template_path: Path | str, context: dict, out_path: Path | str) -> Path:
    """Fill a Word template and save it. Line breaks in values are kept."""
    values = {
        k: Listing(v) if isinstance(v, str) and "\n" in v else v
        for k, v in context.items()
    }
    try:
        doc = DocxTemplate(str(template_path))
        doc.render(values, _env, autoescape=True)  # keeps & < > in values
    except UndefinedError as e:
        raise RenderError(
            f"Unknown placeholder in the Word file: {e.message}"
        ) from None
    except TemplateSyntaxError as e:
        raise RenderError(
            f"Placeholder syntax error in the Word file: {e.message}"
        ) from None
    except Exception as e:  # noqa: BLE001 - e.g. blocked expressions, corrupt file
        raise RenderError(f"The Word file could not be filled in: {e}") from None
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path


def word_available() -> bool:
    """True when Microsoft Word is installed (needed for PDF conversion)."""
    if sys.platform != "win32":
        return False
    import winreg

    try:
        winreg.CloseKey(
            winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID")
        )
    except OSError:
        return False
    return True


def convert_to_pdf(docx_path: Path | str, pdf_path: Path | str) -> Path:
    """Convert with Microsoft Word. Safe to call from a worker thread."""
    if not word_available():
        raise RenderError(
            "Microsoft Word is required to create PDFs but was not found."
        )
    import pythoncom
    import win32com.client

    docx_path = Path(docx_path).resolve()
    pdf_path = Path(pdf_path).resolve()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.unlink(missing_ok=True)  # a leftover file must not look like success
    pythoncom.CoInitialize()
    word = document = None
    try:
        # DispatchEx starts a private, hidden Word. It never touches (or quits)
        # a Word the user already has open.
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        document = word.Documents.Open(str(docx_path), ReadOnly=True)
        document.SaveAs2(str(pdf_path), FileFormat=_WD_FORMAT_PDF)
    except Exception as e:  # COM errors are varied; report plainly
        raise RenderError(f"Word could not create the PDF: {e}") from e
    finally:
        try:
            if document is not None:
                document.Close(False)
        except Exception:  # noqa: BLE001, S110 - best-effort cleanup
            pass
        document = None  # release the document proxy while Word is still alive
        gc.collect()
        try:
            if word is not None:
                word.Quit()
        except Exception:  # noqa: BLE001, S110 - best-effort cleanup
            pass
        word = None
        gc.collect()
        pythoncom.CoUninitialize()
    if not pdf_path.exists():
        raise RenderError("Word did not produce a PDF file.")
    return pdf_path
