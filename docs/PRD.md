# Secretary - Product Requirements Document

Status: Draft v0.1 | Owner: Fahed | Date: 2026-12-03

## 1. Summary
Secretary is a local Windows tool that lets a subcontractor send recurring business letters (NOC, payment request, invoice, etc.) in a few clicks. The user picks a project, a recipient and a message type, fills in a few parameters, previews, and creates the letter. The program generates the branded Word/PDF document from a template, assigns a reference number, archives a soft copy, and logs everything. Emailing the PDF over SMTP is built but switched off on the Create a letter page until a later version offers it again.

## 2. Users
- **Primary user (dad):** non-technical subcontractor. Sends emails daily, never edits templates or config.
- **Admin (Fahed):** installs the tool, sets up SMTP, and creates projects, recipients and message types. Trains the primary user.

## 3. Goals
1. Sending a standard email takes under 1 minute, with no retyping of recurring information.
2. Documents always match the company's letterhead/stamp/layout (Word templates).
3. Every sent document is archived and traceable (who, when, which ref, which project).
4. Invoices are tracked through to payment.
5. Works in English and Arabic.

## 4. Non-goals (v1)
- Reading or tracking replies.
- Multi-user / cloud / mobile.
- Calculating line items or VAT (amounts are typed in as plain numbers).
- Automatic reminders or scheduling (only an "overdue" flag on invoices).
- Accounting integration.

## 5. Platform and constraints
- Windows, Python, Streamlit UI launched by a `.bat` file (opens in the browser at localhost).
- Microsoft Word is installed on the target PC: used to convert .docx to PDF.
- Corporate email via SMTP.
- Fully offline apart from sending mail. All data local.

## 6. Core concepts and data model
**Project** (name, code, notes, status, a plain-text client, and three people with an optional name and email each: project manager, designer and project surveyor) and **Recipient** are independent records. Older versions could link them; stored links are kept but the program no longer shows or changes them (Excel can still add them). There are no separate client records: the client is the project's own text.
**Recipient** (name, address, optional engineer name): who a letter is addressed to, nothing more. Older versions kept contacts (title, name, email) under each recipient (then called an authority); those rows stay hidden in the database file and are no longer shown or used.
**Message type** (admin-defined, see 7.4).
**Document** = one created letter: the client name as text (the project's Client when the letter was made), project, recipient, message type, ref number, date, parameters used, language, file paths (.docx and PDF), status. Letters emailed by older versions also keep the addresses they went to.
**Invoice record** = created automatically for message types flagged "invoice": amount, issue date, due date, status (Sent / Paid / Overdue), paid date.
**Ref counter**: per message type (scope rules TBD, see 9).
**Send log**: timestamp, recipients, CC/BCC, subject, attachments, success or error message. It is written only when a letter is created or an email is sent; a letter that could not be made leaves no entry (rows from older versions that failed stay as they were). A letter can have **uploaded files** (PDF, Word, JPG or PNG, up to 20 MB each), added from the Send log or the Timeline and never deleted.

Storage: SQLite database plus an archive folder `Archive/<Project>/<Year>/<Ref>.docx|pdf` (letters filed earlier under a client folder stay where they are). A file uploaded to a letter is stored next to the letter's files as `<Ref>-upload-<n>-<name>`.

## 7. Features

### 7.1 Send flow (P0)
1. Pick the **recipient** (optional) and the **project** (the client name in the letter comes from the project's Client text).
2. Pick **message type**, then **language** (only if the type offers a second language).
3. Fill the type's **parameters** (see 7.4). Date defaults to today with a date picker; ref number is auto-suggested.
4. **Preview PDF**: shows the generated letter (subject and body filled in) on the page and saves nothing. The letter text is editable.
5. **Download softcopy**: the Word/HTML file and the PDF are made first; only when both exist are the ref number kept, the files archived and the log written, all together. If the PDF cannot be made, nothing is written and the number is used by the next letter. Emailing the PDF (step 6 and the BCC rule below) is built but not offered on this page for now: a recipient has no email address.
6. (Email path, switched off for now.) On SMTP failure the document is not marked as sent, the error is shown plainly, and the ref number is kept (not reused) and flagged in the log.

Every email is BCC'd to the primary user's address (configurable).

### 7.2 Documents (P0)
- Templates are Word `.docx` files containing placeholders (for example `{{ref}}`, `{{date}}`, `{{recipient}}`, `{{project}}`, `{{body}}`, `{{amount}}`). Letterhead, stamp and layout come from the template; in Settings the stamp image and its position, plus paper, margins, and the font, size and line spacing of the letter text, can also be set per language (empty means the template's own look; old letters are never changed).
- Engine: docxtpl (Jinja in docx); PDF conversion through Word.
- Both .docx and PDF are archived. The PDF is what gets attached.

### 7.3 Arabic and language support (P0)
- Each message type has **one required language** and an **optional second language**, each with its own .docx template, email subject and email body.
- RTL layout is handled by Word in the template. Email body is sent as HTML with correct `dir="rtl"` when Arabic.
- UTF-8 everywhere (subjects, filenames, UI text).
- Streamlit UI is in English; Arabic content must display correctly in previews and tables.

### 7.4 Message types (P0, admin)
Defined through an admin screen (no code edits). Each message type has:
- Name.
- **One shared Word letter template per language** (letterhead, stamp, layout), uploaded once in Settings; every message type uses it.
- Email subject and email body templates per language.
- Subject and text are **fixed per message type** (per language); the text can be edited for a single letter on the Send screen.
- **Standard parameters** (always present, not configurable): recipient (`recipient.name`, `recipient.address`, `recipient.engineer`, and `recipient`, a ready-made block: name, then address, for the letter's "To" lines; `authority` is the old name of `recipient` and still works but is not listed), project (name, code, notes, `project.client` and `project.engineer1_name` ... `project.engineer3_email`), date, ref number, subject, body. There are no contact fields. At creation time the user chooses only the date; invoice types also ask for an amount and an optional due date.
- **Ref number format**: configurable, **left empty for now** (see 9).
- Flag: "tracked as invoice". Invoice types take an amount and optional due date at send time (available as `{{ amount }}` and `{{ due_date }}` in their subject and text); invoice records read their values from those.
- Default CC and extra static attachments (optional).
- No message types are shipped preconfigured: the admin creates all of them in-app.

### 7.5 Projects and recipients (P0, admin)
- Add, edit, archive projects and recipients. Anything used in a letter can only be archived, not deleted.
- A recipient is a name, an address and an optional engineer name; there are no contacts.
- Excel import/export has Projects, Recipients and Message types sheets; the old Authorities sheet is read as Recipients, and old Clients and contact sheets are ignored with a note.
- A project holds a plain-text **client** and three people (optional name and email each): **project manager**, **designer** and **project surveyor**, available in templates as `{{project.client}}` and `{{project.engineer1_name}}` / `{{project.engineer1_email}}` (and 2 for the designer, 3 for the project surveyor; the variable names keep the old numbering). They are stored and usable in letters; they are not emailed yet. The Projects sheet in Excel carries these seven columns; old workbooks with the headings "Engineer 1 name" ... still import.
- Every date and time shown is UAE time (UTC+4, no daylight saving); stored times stay UTC and only the display is converted. Letter dates are calendar dates and are not shifted.
- **Custom project fields**: the admin defines extra fields for projects in-app (key, label, type: text, long text, number, date, dropdown, required flag, default), e.g. site, PO number, contract value. Values are entered per project and are available as placeholders in templates and email text (e.g. `{{project.po_number}}`) and shown on the project timeline header.

### 7.6 Reference numbers (P0 skeleton, format TBD)
- The reference is `SRM/<project code>/<number>`; each project counts its own messages across all message types, and uniqueness is enforced by the database. Client records no longer play a part in numbering.
- (History: M4 built a per-message-type format with tokens and scopes, including a client abbreviation; the fixed project scheme replaced it in M6 and the client records were removed afterwards.)

### 7.7 Timeline (P0)
- A **timeline** of all documents sent, optionally for one project, with a Client column (the client name kept on each letter): chronological list.
- Columns: date, ref number, message type, project, recipient, to (the emails of letters sent by older versions), status (and amount for invoices).
- **Sortable** by any column and **filterable** by type, date range and status.
- Clicking an item opens the archived PDF and shows its send details.

### 7.8 Invoice tracking (P0)
- Status: Sent, Paid, Overdue (auto-computed when due date passes unpaid).
- Mark as paid manually, with the paid date.
- Outstanding dashboard: total outstanding and overdue, filterable by project.

### 7.9 Settings and safety (P0)
- SMTP host, port, security, sender name and address, BCC address. Configured by admin.
- SMTP password stored in the Windows credential store, not in a plain file. The README includes a step-by-step guide for adding the entry to the Windows credential store; the app only reads it and shows a clear message if it is missing.
- Test-email button in settings.
- One-click backup of database and archive folder to a local folder chosen in settings (timestamped copies, old ones kept).
- Full send log viewable in the app.
- Letter templates: download the stored template, a table of every variable (what it prints, example, where it works; searchable and downloadable as Excel) and a per-language Letter style section (stamp image and position, paper, margins, font, size, line spacing) with a preview of a sample letter.

## 8. Non-functional requirements
- **Simplicity:** the primary user needs no technical knowledge; the main screen is the send flow.
- **Reliability:** never lose a record; a failed send never leaves a half-recorded state.
- **Privacy:** all data local; nothing sent anywhere except the SMTP server.
- **Installability:** setup by the admin using a README plus a launcher script; no installer needed in v1.
- **Auditability:** every document is traceable to its ref, parameters and send result.

## 9. Open questions
Deferred (to be resolved later; the build proceeds without them):
1. **Ref number structure** (likely company abbreviation + date + other parts), including whether sequences restart yearly or run continuously. The mechanism ships with no preset format.
2. **Real templates** (one Arabic, one English) to validate the placeholder approach and PDF conversion. These will also reveal the ref number structure.

Resolved:
- Message types and their parameters are not predefined; they are created in-app (7.4).
- SMTP details are entered in the in-app settings; the password goes in the Windows credential store, with a README guide.

- Projects support the same in-app custom fields as message types (7.5).
- Backup destination is a local folder, chosen in settings (7.9).

Still open: none beyond the deferred items above.

## 10. Suggested milestones
1. **M1:** Data model, admin screens (projects and recipients), settings, SMTP test.
2. **M2:** Message types and template rendering (.docx to PDF), including Arabic.
3. **M3:** Send flow with preview, BCC, archive and log.
4. **M4:** Ref number engine (once format is known), invoice tracking and dashboard.
5. **M5:** Timelines, backup, polish and user testing with dad.
