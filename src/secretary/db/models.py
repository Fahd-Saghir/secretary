"""Database models."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    JSON,
    Column,
    ForeignKey,
    Index,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


# Clients, projects and authorities are independent records; these tables hold
# the optional links between them (any can be linked to any number of the others).
client_project = Table(
    "client_project",
    Base.metadata,
    Column("client_id", ForeignKey("client.id"), primary_key=True),
    Column("project_id", ForeignKey("project.id"), primary_key=True),
)
client_authority = Table(
    "client_authority",
    Base.metadata,
    Column("client_id", ForeignKey("client.id"), primary_key=True),
    Column("authority_id", ForeignKey("authority.id"), primary_key=True),
)
project_authority = Table(
    "project_authority",
    Base.metadata,
    Column("project_id", ForeignKey("project.id"), primary_key=True),
    Column("authority_id", ForeignKey("authority.id"), primary_key=True),
)
# Which contacts a letter was addressed to.
document_contact = Table(
    "document_contact",
    Base.metadata,
    Column("document_id", ForeignKey("document.id"), primary_key=True),
    Column("contact_id", ForeignKey("contact.id"), primary_key=True),
)


class Client(Base):
    __tablename__ = "client"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    abbreviation: Mapped[str] = mapped_column(String(20), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    # Lines printed under the name in a letter, e.g. city and department.
    address: Mapped[str] = mapped_column(Text, default="")
    archived: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)

    authorities: Mapped[list[Authority]] = relationship(
        secondary=client_authority, back_populates="clients"
    )
    projects: Mapped[list[Project]] = relationship(
        secondary=client_project, back_populates="clients"
    )


class Authority(Base):
    """An organisation letters are written to; its contacts are the people
    (or roles) inside it."""

    __tablename__ = "authority"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    # Lines printed under the authority's name in a letter.
    address: Mapped[str] = mapped_column(Text, default="")
    archived: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)

    clients: Mapped[list[Client]] = relationship(
        secondary=client_authority, back_populates="authorities"
    )
    projects: Mapped[list[Project]] = relationship(
        secondary=project_authority, back_populates="authorities"
    )
    contacts: Mapped[list[Contact]] = relationship(
        back_populates="authority",
        cascade="all, delete-orphan",
        order_by="Contact.id",
    )


class Contact(Base):
    """A role (and optionally a person) inside an authority. Only the title is
    required; the email is needed only to send a letter by email."""

    __tablename__ = "contact"

    id: Mapped[int] = mapped_column(primary_key=True)
    authority_id: Mapped[int] = mapped_column(ForeignKey("authority.id"), index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    title: Mapped[str] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), default="")
    archived: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)

    authority: Mapped[Authority] = relationship(back_populates="contacts")


class Project(Base):
    __tablename__ = "project"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    code: Mapped[str] = mapped_column(String(50), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    # The client as plain text (not linked to the client records) and the three
    # engineers working on the project.
    client_name: Mapped[str] = mapped_column(String(200), default="")
    engineer1_name: Mapped[str] = mapped_column(String(200), default="")
    engineer1_email: Mapped[str] = mapped_column(String(320), default="")
    engineer2_name: Mapped[str] = mapped_column(String(200), default="")
    engineer2_email: Mapped[str] = mapped_column(String(320), default="")
    engineer3_name: Mapped[str] = mapped_column(String(200), default="")
    engineer3_email: Mapped[str] = mapped_column(String(320), default="")
    status: Mapped[str] = mapped_column(String(20), default="active")
    custom_values: Mapped[dict] = mapped_column(JSON, default=dict)
    archived: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)

    clients: Mapped[list[Client]] = relationship(
        secondary=client_project, back_populates="projects"
    )
    authorities: Mapped[list[Authority]] = relationship(
        secondary=project_authority, back_populates="projects"
    )


class CustomFieldDef(Base):
    """Admin-defined extra project field. `scope` is always "project" and
    `owner_id` 0 (shared by all projects)."""

    __tablename__ = "custom_field_def"
    __table_args__ = (UniqueConstraint("scope", "owner_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(String(30))
    owner_id: Mapped[int] = mapped_column(default=0, server_default="0")
    key: Mapped[str] = mapped_column(String(50))
    label: Mapped[str] = mapped_column(String(200))
    field_type: Mapped[str] = mapped_column(String(20))
    required: Mapped[bool] = mapped_column(default=False)
    default: Mapped[str] = mapped_column(String(500), default="")
    options: Mapped[list] = mapped_column(JSON, default=list)
    position: Mapped[int] = mapped_column(default=0)


class MessageType(Base):
    """A kind of letter the user can send. Its subject and text are fixed per
    language; only the date (and, for invoices, amount and due date) is typed."""

    __tablename__ = "message_type"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    tracked_as_invoice: Mapped[bool] = mapped_column(default=False)
    default_cc: Mapped[str] = mapped_column(Text, default="")
    # Reference number format, e.g. "{client}-{yyyy}-{seq:3}"; empty = default.
    ref_format: Mapped[str] = mapped_column(String(200), default="")
    ref_scope: Mapped[str] = mapped_column(String(20), default="continuous")
    archived: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)

    templates: Mapped[list[MessageTemplate]] = relationship(
        back_populates="message_type",
        cascade="all, delete-orphan",
        order_by="MessageTemplate.id",
    )


class MessageTemplate(Base):
    """One language version of a message type: its subject and text. Every
    message type has one primary language and at most one more."""

    __tablename__ = "message_template"
    __table_args__ = (UniqueConstraint("message_type_id", "language"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    message_type_id: Mapped[int] = mapped_column(ForeignKey("message_type.id"))
    language: Mapped[str] = mapped_column(String(10))
    is_primary: Mapped[bool] = mapped_column(default=False)
    subject_template: Mapped[str] = mapped_column(Text, default="")
    body_template: Mapped[str] = mapped_column(Text, default="")

    message_type: Mapped[MessageType] = relationship(back_populates="templates")


class RefSequence(Base):
    """Last sequence number handed out for a message type. `scope_key` is
    "" (continuous), the year, or the client id, depending on the type's scope."""

    __tablename__ = "ref_sequence"

    message_type_id: Mapped[int] = mapped_column(
        ForeignKey("message_type.id"), primary_key=True
    )
    scope_key: Mapped[str] = mapped_column(String(20), primary_key=True, default="")
    last_value: Mapped[int] = mapped_column(default=0)


class ProjectRefSequence(Base):
    """Last reference number handed out for a project (SRM/<code>/<number>)."""

    __tablename__ = "project_ref_sequence"

    project_id: Mapped[int] = mapped_column(ForeignKey("project.id"), primary_key=True)
    last_value: Mapped[int] = mapped_column(default=0)


class Document(Base):
    """One send attempt: what was sent, to whom, and what happened. This is
    also the send log. A row is written (with its ref) before anything is
    rendered or sent, so a ref number is never lost or reused."""

    __tablename__ = "document"
    __table_args__ = (
        Index("ix_document_client", "client_id", "created_at"),
        Index("ix_document_project", "project_id", "created_at"),
        Index("ix_document_created", "created_at"),
        Index("ix_document_authority", "authority_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ref: Mapped[str] = mapped_column(String(100), unique=True)
    message_type_id: Mapped[int] = mapped_column(ForeignKey("message_type.id"))
    # A letter may be sent without a client (only the project is required).
    client_id: Mapped[int | None] = mapped_column(ForeignKey("client.id"))
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id"))
    # The authority the letter was addressed to; a PDF-only letter may have none.
    authority_id: Mapped[int | None] = mapped_column(
        ForeignKey("authority.id"), default=None
    )
    language: Mapped[str] = mapped_column(String(10))
    doc_date: Mapped[dt.date]
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    subject: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    # the letter text as edited on the page (bold, sizes, lists); None = plain `body`
    body_html: Mapped[str | None] = mapped_column(Text, default=None)
    to_addresses: Mapped[list] = mapped_column(JSON, default=list)
    cc_addresses: Mapped[list] = mapped_column(JSON, default=list)
    bcc_address: Mapped[str] = mapped_column(String(320), default="")
    # An official letter carries the company stamp; an unofficial one does not.
    official: Mapped[bool] = mapped_column(default=True, server_default="1")
    # pending (in progress or interrupted), sent, partial (some recipients
    # refused) or failed
    status: Mapped[str] = mapped_column(String(20), default="pending")
    error: Mapped[str] = mapped_column(Text, default="")
    docx_file: Mapped[str] = mapped_column(String(500), default="")
    pdf_file: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)
    sent_at: Mapped[dt.datetime | None] = mapped_column(default=None)

    message_type: Mapped[MessageType] = relationship()
    client: Mapped[Client | None] = relationship()
    project: Mapped[Project] = relationship()
    authority: Mapped[Authority | None] = relationship()
    contacts: Mapped[list[Contact]] = relationship(
        secondary=document_contact, order_by="Contact.id"
    )


class Invoice(Base):
    """Created when a message type flagged as an invoice is sent. Whether it is
    outstanding, overdue or paid is worked out from the dates, not stored."""

    __tablename__ = "invoice"
    __table_args__ = (Index("ix_invoice_open", "paid_date", "due_date"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("document.id"), unique=True)
    amount: Mapped[str] = mapped_column(String(40))  # exact decimal text
    due_date: Mapped[dt.date | None] = mapped_column(default=None)
    paid_date: Mapped[dt.date | None] = mapped_column(default=None)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)

    document: Mapped[Document] = relationship()


class Setting(Base):
    __tablename__ = "setting"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class LetterStyle(Base):
    """How letters of one language look. A NULL page or text value means "use the
    letter template's own"; whether there is a stamp image is decided by its file."""

    __tablename__ = "letter_style"

    language: Mapped[str] = mapped_column(String(10), primary_key=True)
    paper: Mapped[str | None] = mapped_column(String(10), default=None)
    margin_top_mm: Mapped[float | None] = mapped_column(default=None)
    margin_bottom_mm: Mapped[float | None] = mapped_column(default=None)
    margin_left_mm: Mapped[float | None] = mapped_column(default=None)
    margin_right_mm: Mapped[float | None] = mapped_column(default=None)
    font: Mapped[str | None] = mapped_column(String(50), default=None)
    font_size_pt: Mapped[float | None] = mapped_column(default=None)
    line_spacing: Mapped[float | None] = mapped_column(default=None)
    stamp_position: Mapped[str] = mapped_column(
        String(20), default="bottom-right", server_default="bottom-right"
    )
    stamp_x_mm: Mapped[float] = mapped_column(default=0.0, server_default="0")
    stamp_y_mm: Mapped[float] = mapped_column(default=0.0, server_default="0")
    stamp_width_mm: Mapped[float] = mapped_column(default=40.0, server_default="40")
    stamp_rotation: Mapped[float] = mapped_column(default=0.0, server_default="0")
