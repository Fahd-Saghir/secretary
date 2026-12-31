"""Rendering: email text, Word documents and PDFs."""

from __future__ import annotations

import datetime as dt
import gc
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

from docxtpl import DocxTemplate, Listing
from jinja2 import StrictUndefined, TemplateSyntaxError, UndefinedError, meta
from jinja2.sandbox import SandboxedEnvironment
from markupsafe import Markup, escape

from secretary.db.models import CustomFieldDef, Project, Recipient
from secretary.services import letter_style, rich_text, word_copy
from secretary.services.directory import PROJECT_DETAILS


class RenderError(ValueError):
    """A template could not be rendered. The message is safe to show the user."""


_WD_FORMAT_PDF = 17  # Word's wdFormatPDF
PDF_TIMEOUT_SECONDS = 120

_env = SandboxedEnvironment(undefined=StrictUndefined, autoescape=False)
_html_env = SandboxedEnvironment(undefined=StrictUndefined, autoescape=True)
# docxtpl switches escaping on for the environment it is given, so it gets its own
# (otherwise "A & B" would print as "A &amp; B" in every later subject and text).
_docx_env = SandboxedEnvironment(undefined=StrictUndefined, autoescape=True)
HTML_SUFFIXES = (".html", ".htm")


@dataclass(frozen=True)
class RecipientFields:
    """What {{ recipient }} is in a template: printed alone it is the "To" block
    (name, then address); .name, .address and .engineer give one part."""

    name: str = ""
    address: str = ""
    engineer: str = ""

    def __str__(self) -> str:
        return "\n".join(p for p in (self.name, self.address) if p)

    def __bool__(self) -> bool:  # {% if recipient %} is false without a recipient
        return bool(self.name or self.address)


class _HtmlRecipientFields(RecipientFields):
    """The same for HTML letters: the lines are separated by <br>."""

    def __html__(self) -> str:
        return Markup("<br>").join(p for p in (self.name, self.address) if p)

    # filters and `~` call str(): give them the same escaped, <br>-joined value
    __str__ = __html__


ARABIC_MONTHS = (
    "يناير",
    "فبراير",
    "مارس",
    "أبريل",
    "مايو",
    "يونيو",
    "يوليو",
    "أغسطس",
    "سبتمبر",
    "أكتوبر",
    "نوفمبر",
    "ديسمبر",
)


def long_date(date: dt.date, language: str = "en") -> str:
    """4 December 2026, or the same with Arabic month names for Arabic."""
    if language == "ar":
        return f"{date.day} {ARABIC_MONTHS[date.month - 1]} {date.year}"
    return f"{date.day} {date.strftime('%B %Y')}"


def build_context(
    project: Project,
    recipient: Recipient | None,
    date: dt.date,
    ref: str,
    subject: str,
    body: str,
    params: dict,
    language: str = "en",
    official: bool = True,
) -> dict:
    """Everything a template can use. `authority` is the old name of `recipient`."""
    fields = RecipientFields(
        recipient.name if recipient else "",
        recipient.address if recipient else "",
        # sample recipients are never saved, so this may still be None
        (recipient.engineer or "") if recipient else "",
    )
    context = {
        # built-ins last, so a field that shares a built-in name cannot hide it
        "project": {
            **project.custom_values,
            "name": project.name,
            "code": project.code,
            "notes": project.notes,
            # sample projects are never saved, so these may still be None
            "client": project.client_name or "",
            **{
                c: getattr(project, c) or ""
                for c in PROJECT_DETAILS
                if c != "client_name"
            },
        },
        "recipient": fields,
        "authority": fields,
        "date": date.strftime("%d/%m/%Y"),
        "date_long": long_date(date, language),
        "date_iso": date.isoformat(),
        "ref": ref,
        "subject": subject,
        "body": body,
        "official": official,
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


def render_docx(
    template_path: Path | str,
    context: dict,
    out_path: Path | str,
    style: letter_style.Style = letter_style.NO_STYLE,
) -> Path:
    """Fill a Word template and save it. Line breaks in values are kept. The
    style sets paper and margins, the font, size and spacing of the letter text
    (only the text that replaces {{ body }}) and the official letter's stamp."""
    values = {
        k: Listing(v) if isinstance(v, str) and "\n" in v else v
        for k, v in context.items()
    }
    rich = context.get("body_html") or ""
    if not rich and style.changes_text:  # the text is restyled like edited text
        rich = rich_text.from_text(context.get("body", ""))
    if rich:  # formatted text goes in after the fill, in place of this marker
        values["body"] = word_copy.BODY_MARKER
    try:
        doc = DocxTemplate(str(template_path))
        doc.render(values, _docx_env, autoescape=True)  # keeps & < > in values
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
    letter_style.apply_docx_page(doc.docx, style)
    doc.save(str(out_path))
    if rich:
        try:
            word_copy.fill_rich_body(
                out_path,
                rich,
                context.get("body", ""),
                style.font,
                style.font_size_pt,
                style.line_spacing,
            )
        except Exception as e:  # noqa: BLE001 - a broken file must not pass silently
            raise RenderError(f"The letter text could not be put in: {e}") from None
    try:
        letter_style.add_docx_stamp(out_path, style, context.get("official", True))
    except ValueError as e:
        raise RenderError(str(e)) from None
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


def _word_pids() -> set[int]:
    """Process ids of all running Word instances."""
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq WINWORD.EXE", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    ).stdout
    pids = set()
    for line in out.splitlines():
        parts = line.split(",")
        if len(parts) > 1 and parts[0].strip('"').upper() == "WINWORD.EXE":
            pids.add(int(parts[1].strip('"')))
    return pids


def _convert(docx_path: Path, pdf_path: Path, word_pids: list, errors: list) -> None:
    """Runs in a worker thread. Records Word's process id so a hung Word can be
    killed, and any failure in `errors` (exceptions do not cross threads)."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    word = document = None
    try:
        before = _word_pids()
        # DispatchEx starts a private, hidden Word. It never touches (or quits)
        # a Word the user already has open.
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        new = _word_pids() - before
        if len(new) == 1:  # only ever kill a process we are sure is ours
            word_pids.extend(new)
        document = word.Documents.Open(str(docx_path), ReadOnly=True)
        document.SaveAs2(str(pdf_path), FileFormat=_WD_FORMAT_PDF)
    except Exception as e:  # noqa: BLE001 - COM errors are varied; report plainly
        errors.append(RenderError(f"Word could not create the PDF: {e}"))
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


def convert_to_pdf(
    docx_path: Path | str,
    pdf_path: Path | str,
    timeout: float = PDF_TIMEOUT_SECONDS,
) -> Path:
    """Convert with Microsoft Word. If Word hangs (a dialog nobody can see),
    it is killed after `timeout` seconds and a RenderError is raised."""
    if not word_available():
        raise RenderError(
            "Microsoft Word is required to create PDFs but was not found."
        )
    docx_path = Path(docx_path).resolve()
    pdf_path = Path(pdf_path).resolve()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.unlink(missing_ok=True)  # a leftover file must not look like success

    word_pids: list[int] = []
    errors: list[RenderError] = []
    worker = threading.Thread(
        target=_convert, args=(docx_path, pdf_path, word_pids, errors), daemon=True
    )
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        for pid in word_pids:  # /T also stops anything Word started
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                check=False,
            )
        worker.join(10)
        raise RenderError(
            f"Word did not respond within {int(timeout)} seconds, so the PDF "
            "was not created."
        )
    if errors:
        raise errors[0]
    if not pdf_path.exists():
        raise RenderError("Word did not produce a PDF file.")
    return pdf_path


# ---- HTML letters (no Word needed; used on servers) -----------------------------


def is_html(path: Path | str) -> bool:
    return Path(path).suffix.lower() in HTML_SUFFIXES


def html_variables(source: str) -> set[str]:
    """Top-level placeholder names used in an HTML letter."""
    try:
        return meta.find_undeclared_variables(_html_env.parse(source))
    except TemplateSyntaxError as e:
        raise RenderError(
            f"Placeholder syntax error in the HTML file: {e.message}"
        ) from None


def _html_lines(value):
    """A value for an HTML letter: line breaks become <br>, the rest is escaped
    later by the template environment."""
    if isinstance(value, RecipientFields):
        return _HtmlRecipientFields(
            _html_lines(value.name),
            _html_lines(value.address),
            _html_lines(value.engineer),
        )
    if isinstance(value, str) and "\n" in value:
        return Markup(escape(value).replace("\n", Markup("<br>")))
    return value


def render_html(
    template_path: Path | str,
    context: dict,
    out_path: Path | str,
    style: letter_style.Style = letter_style.NO_STYLE,
) -> Path:
    """Fill an HTML letter and save it. Values are escaped; line breaks become <br>.
    The style is applied like in render_docx."""
    values = {k: _html_lines(v) for k, v in context.items()}
    edited = bool(context.get("body_html"))
    if edited:  # edited on the page: already cleaned HTML
        values["body"] = rich_text.for_letter(context["body_html"])
    if style.changes_text and "body" in values:
        values["body"] = letter_style.wrap_html_body(values["body"], style, edited)
    try:
        source = Path(template_path).read_text(encoding="utf-8")
        html = _html_env.from_string(source).render(values)
    except UndefinedError as e:
        raise RenderError(
            f"Unknown placeholder in the HTML file: {e.message}"
        ) from None
    except TemplateSyntaxError as e:
        raise RenderError(
            f"Placeholder syntax error in the HTML file: {e.message}"
        ) from None
    except Exception as e:  # noqa: BLE001 - e.g. blocked expressions, bad encoding
        raise RenderError(f"The HTML file could not be filled in: {e}") from None
    try:
        html = letter_style.style_html(html, style, context.get("official", True))
    except ValueError as e:
        raise RenderError(str(e)) from None
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    return out_path


def html_pdf_available() -> bool:
    """True when WeasyPrint (and the system libraries it needs) can be loaded."""
    try:
        import weasyprint  # noqa: F401
    except (ImportError, OSError):
        return False
    return True


def html_to_pdf(html_path: Path | str, pdf_path: Path | str) -> Path:
    if not html_pdf_available():
        raise RenderError(
            "The HTML-to-PDF engine (WeasyPrint) is not installed on this computer."
        )
    import weasyprint

    pdf_path = Path(pdf_path)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.unlink(missing_ok=True)
    try:
        weasyprint.HTML(filename=str(html_path)).write_pdf(str(pdf_path))
    except Exception as e:  # noqa: BLE001 - report plainly, keep the HTML file
        raise RenderError(f"The PDF could not be created: {e}") from None
    return pdf_path


def pdf_engine_available(template_path: Path | str) -> bool:
    return html_pdf_available() if is_html(template_path) else word_available()


def pdf_engine_missing_message(template_path: Path | str) -> str:
    if is_html(template_path):
        return "The HTML-to-PDF engine (WeasyPrint) is not installed on this computer."
    return "Microsoft Word is required to create PDFs but was not found."


def render_source(
    template_path: Path | str,
    context: dict,
    out_path: Path | str,
    style: letter_style.Style = letter_style.NO_STYLE,
):
    """Fill the letter template (Word or HTML, by file type)."""
    if is_html(template_path):
        return render_html(template_path, context, out_path, style)
    return render_docx(template_path, context, out_path, style)


@dataclass
class RenderedFiles:
    docx_path: Path
    pdf_path: Path | None
    pdf_error: str = ""


def render_files(
    template_path: Path | str,
    context: dict,
    out_dir: Path,
    stem: str,
    style: letter_style.Style = letter_style.NO_STYLE,
) -> RenderedFiles:
    """Fill the Word template and convert it to PDF. A Word problem is reported
    in `pdf_error` so the Word file is still available; template problems
    raise RenderError."""
    html = is_html(template_path)
    suffix = ".html" if html else ".docx"
    docx_path = render_source(
        template_path, context, out_dir / f"{stem}{suffix}", style
    )
    result = RenderedFiles(docx_path, None)
    try:
        convert = html_to_pdf if html else convert_to_pdf
        result.pdf_path = convert(docx_path, out_dir / f"{stem}.pdf")
    except RenderError as e:
        result.pdf_error = str(e)
    return result
