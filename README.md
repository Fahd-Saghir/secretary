# Secretary

A local Windows tool that sends templated business emails (NOC, payment request, invoice, ...) for a subcontractor. Pick a client and project, fill a few fields, preview, send. It generates the branded Word/PDF document, emails it over SMTP, archives a copy, and tracks invoices.

Full requirements: [docs/PRD.md](docs/PRD.md).

## Status
Early development.
- M0 project setup: done
- M1 foundation: clients, contacts, projects, custom project fields, SMTP settings with test email: done
- M2 message types and documents: message types, English/Arabic Word templates, email text, test render to Word and PDF: done
- M3 send flow: pick client, project, contacts and message type, fill the fields, preview the PDF, send with the PDF attached and a BCC copy, archive the files, and keep a send log: done
- M4 reference numbers and invoices: a configurable reference format per message type (tokens, restart rules), invoice records created on send, an Invoices page with outstanding and overdue totals and mark-as-paid: done
- M5 timelines, backup and polish: a Timeline page per client or project, one-click backup, Arabic month names in dates, quick-add contact and project on the Send page: done
- M6 simple letters: one shared Word letter per language, message types are just a fixed subject and text, recipient comes from client/project/contact, Send asks only for the date (and amount for invoices): done. Follow-up round: fixed reference `SRM/<project code>/<number>`, official/unofficial stamp switch, independent, optionally linked clients, projects and contacts with delete and Excel import/export, a simpler message type page. Upgrading an existing database needs the letters uploaded in Settings once, and message types rewritten if they used custom fields (a backup of the old database is kept)

Sample templates (fake, English and Arabic) are in `examples/templates/`; regenerate them with `uv run python examples/make_sample_templates.py`.

## Requirements
- Windows with Microsoft Word installed (used for PDF conversion)
- [uv](https://docs.astral.sh/uv/)

## Run
```powershell
uv sync
uv run secretary
```
Or double-click `launch.bat`. The app opens in your browser.

## Sending
Open **Send** (the first page). Choose the client, project, recipients and message type, fill in the fields, and press **Send**. The Word file and PDF are saved under `data/archive/<Client>/<Project>/<Year>/`, and every attempt, including failures, appears in **Send log**. A failed send still uses up its reference number; it is marked as failed in the log and the number is never reused.

For each letter choose **Email the PDF** (sent with a BCC copy) or **Only create the PDF**: the PDF is made, archived and logged with its reference number but nothing is emailed, and you can download it straight away. PDF-only letters need no SMTP settings or contact, and show as "PDF only (not emailed)" in the Send log.

Reference numbers are the same for every message: `SRM/<project code>/<number>`, for example `SRM/R18/011`. Each project counts its own messages, across all message types, so every project needs a code. Choose **Official** (with the stamp) or **Unofficial** (no stamp) for each letter; to make the stamp optional, wrap it in `{% if official %}...{% endif %}` in the letter template (Word: `{%p if official %}` and `{%p endif %}` in their own paragraphs).

**Clients, projects and contacts** are three separate lists on one page (tabs). None of them needs the others, but each can optionally be linked to any number of the others: a project can have several clients, a contact several clients and projects. A letter needs a project and at least one contact; the client is optional and only fills the letter's client name and address. Select several projects in the Projects tab to move them to another client, serve additional clients, or stop serving some, in one step. A client or project that was ever sent to can only be archived, not deleted; deleting a client only removes its links. **Import / export (Excel)** exports clients, contacts, projects and message types (subject and text per language) to one workbook and imports an edited one back (new rows are added, existing ones updated, links are written as names separated by `;` and only ever added, nothing is deleted).

**Invoices** lists every sent invoice-type message with outstanding and overdue totals. Mark one as paid when the money arrives.

**Timeline** shows everything sent to one client, or to one project, newest first, with filters for message type, status and dates. Open a row to see the full email, recipients and the saved files.

## Backup
Under **Settings > Backup**, choose a folder on another drive or a USB stick and press **Back up now**. Each backup is a new dated folder holding the database, the archive of sent documents and the templates; old backups are never deleted. The Send page reminds you when no backup exists or the last one is older than 14 days.

To restore: close the app, then copy secretary.db, rchive and 	emplates from the backup folder into the data folder (replacing what is there).

## First-time setup
1. Start the app and open **Settings**. Enter the SMTP host, port, security, sender and BCC address, then save.
2. Store the email password in the Windows credential store (it is never written to a file). In a terminal in the project folder:
   ```powershell
   uv run keyring set secretary-smtp <login>
   ```
   `<login>` is the login username shown on the Settings page (the sender address if no username is set). You are asked for the password; typing is hidden.
3. Use **Send test email** on the Settings page to confirm it works.

Passwords can be viewed or removed later in Windows: Control Panel > Credential Manager > Windows Credentials.

## Where data lives
By default in a `data/` folder next to the project (the database `secretary.db`). Set the `SECRETARY_DATA_DIR` environment variable to use another folder.

## Develop
```powershell
uv run pytest
uv run ruff check .
uv run ruff format .
```

## Data and privacy
All data stays local. The database, archive, backups and real templates are git-ignored and must never be committed. Only fake sample templates belong in `examples/`.

## Running on a server (Docker)
No Word is needed there: upload an **HTML** letter per language in Settings (images embedded in the file) and PDFs are made with WeasyPrint.

```
echo SECRETARY_SMTP_PASSWORD=your-app-password > .env
docker compose up -d --build
```
Open http://<server>:8501. Data lives in the `secretary-data` volume; set the backup folder to `/backups` in Settings.
