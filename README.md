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
- M5 timelines, backup and polish: a Timeline page per client or project, one-click backup, Arabic month names in dates, quick-add contact and project on the Create a letter page: done
- M6 simple letters: one shared Word letter per language, message types are just a fixed subject and text, recipient comes from client/project/contact, Send asks only for the date (and amount for invoices): done. Follow-up round: fixed reference `SRM/<project code>/<number>`, official/unofficial stamp switch, independent, optionally linked clients, projects and contacts with delete and Excel import/export, a simpler message type page. Upgrading an existing database needs the letters uploaded in Settings once, and message types rewritten if they used custom fields (a backup of the old database is kept)

Sample templates (fake, English and Arabic) are in `examples/templates/`; regenerate them with `uv run python examples/make_sample_templates.py`.

- Authorities with contacts: a letter is addressed to an authority and to one or more of its contacts (title, optional name, optional email); the recipient block, the email and the send log use them; existing contacts are upgraded automatically: done
- Daily-use polish: the navy sidebar no longer depends on how the app is started, the email password is entered in Settings (no terminal), backups run by themselves once a day and can be restored with one command, Send asks for confirmation before emailing, Excel import never blanks stored values, and a typo in an email note can no longer use up reference numbers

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
The letter text sits in an editing box on the same page. Change it for this letter only (the subject's fixed text is not touched): new lines, bold, italic, underline, font size, alignment, bullet and numbered lists, left-to-right or right-to-left text, undo, cut, copy, paste and drag. Text pasted from Word or a web page keeps its bold, italic, lists and paragraphs but takes the letter's own font and size. **Preview PDF** shows the finished PDF on the page, so you see exactly what will be sent; the PDF, the Word file and the email all use the text as edited. The edited text is kept with the letter (Send log). The box only changes the letter's text, never the header, footer or stamp from the template. Letters made from a Word template put the formatted text where `{{ body }}` stands (alone in its paragraph; if other words share that paragraph the text goes in without formatting).

Open **Create a letter** (the first page) and work down the page: choose whether to send the PDF by email or only create it, set the date, pick the **authority** and then one or more of its **contacts**, the project and the subject, fill in the remaining fields, and press **Send email** (or **Create PDF**). Changing the authority clears the chosen contacts. To email, you need at least one contact and every chosen contact must have an email address (a contact without one is named in the message and nothing is sent or numbered). Every authority and every project is always available; the optional **Client** at the bottom is only filed with the letter and never limits the choices. The box under the pickers adds a new authority, with its first contact, without leaving the page. A box then shows who it goes to, the subject and the reference number; press **Yes, send now** to confirm (or **Cancel**). The Word file and PDF are saved under `data/archive/<Client>/<Project>/<Year>/`, and every attempt, including failures, appears in **Send log**. **Preview PDF**, a PDF made with **Create PDF**, and every row of the **Send log** also offer **Download the Word file to edit**: a .docx of the same letter for changes by hand. With Word letters it is the letter itself; with HTML letters (the server) it is built from the HTML without Word, with the text, bold, right-to-left Arabic, header, pictures and footer, so the layout can differ slightly from the PDF. Edits made in Word are not saved back into the program; print or send that file yourself. A failed send still uses up its reference number; it is marked as failed in the log and the number is never reused.

For each letter choose **Email the PDF** (sent with a BCC copy) or **Only create the PDF**: the PDF is made, archived and logged with its reference number but nothing is emailed, and you can download it straight away. PDF-only letters need no SMTP settings, no email address and no contact (the contact and authority fields in the letter are then simply empty), and show as "PDF only (not emailed)" in the Send log.

Reference numbers are the same for every message: `SRM/<project code>/<number>`, for example `SRM/R18/011`. Each project counts its own messages, across all message types, so every project needs a code. Choose **Official** (with the stamp) or **Unofficial** (no stamp) for each letter; to make the stamp optional, wrap it in `{% if official %}...{% endif %}` in the letter template (Word: `{%p if official %}` and `{%p endif %}` in their own paragraphs).

**Clients, projects and authorities** are three separate lists on one page (tabs). An **authority** (for example SEWA) has a name, an address and **contacts**: each contact has a title (required, for example "Plan Drawer") and optionally a name and an email. Open an authority in the Authorities tab to add, edit, archive or remove its contacts. None of the lists needs the others, but each can optionally be linked to any number of the others: a project can have several clients, an authority several clients and projects. A letter needs a project; to email it also needs an authority and at least one contact; the client is optional and only fills the letter's client name and address. Select several projects in the Projects tab to move them to another client, serve additional clients, or stop serving some, in one step. Tick several rows in any of the three lists to delete them all at once (you are asked once, with the names listed); the page stays on the same tab afterwards. A client, project, authority or contact that was ever used in a letter can only be archived, not deleted; deleting an authority deletes its contacts, and deleting a client only removes its links. **Import / export (Excel)** exports clients, projects, authorities (name, address, clients, projects), authority contacts (authority, name, title, email) and message types (subject and text per language) to one workbook and imports an edited one back (new rows are added, existing ones updated, empty cells never erase what is stored, links are written as names separated by `;` and only ever added, nothing is deleted). Authorities are matched by name, contacts by authority, title and name. A contact row with no title or an unknown authority is skipped and listed, and the other rows still import; for the other sheets nothing is imported if any row is wrong. A workbook exported by an older version has a Contacts sheet and is refused with a message: export a fresh one and copy your changes into it.

**Letter fields.** In the letter template, in message type subjects and texts, and in email notes you can use `{{ authority.name }}`, `{{ authority.address }}` (several lines), `{{ contact.title }}`, `{{ contact.name }}` and `{{ contact.email }}` (the first contact you chose; empty text, never an error, when there is none or the value is empty), `{{ contacts }}` (all chosen contacts, for example `{% for c in contacts %}{{ c.title }}{% endfor %}`) and `{{ recipient }}`, a ready-made block with the contact's title and name, then the authority's name and address. `{{ contact.role }}` still works and shows the title. The full list is on the Message types page and in Settings. The names `authority` and `recipient` cannot be used for your own fields.

**Invoices** lists every sent invoice-type message with outstanding and overdue totals. Mark one as paid when the money arrives.

**Timeline** shows everything sent to one client, or to one project, newest first, with filters for message type, status and dates. Open a row to see the full email, recipients and the saved files.

## Upgrading from an older version
Each contact you had becomes an **authority with one contact**: the authority has the person's name (a second one with the same name becomes "Name (2)"), the contact's title is the old role ("Contact" if it was empty), and the name and email are kept. Links to clients and projects and the archived state carry over, and old letters in the Send log and Timeline still show who they went to. A `.bak` copy of the old database is kept next to it before the upgrade. The contact's preferred language no longer exists; a letter's language comes from the message type. After upgrading, change your letter templates and email notes to the new fields: put `{{ recipient }}` (or `{{ authority.name }}` and `{{ authority.address }}`) where the recipient is printed, and use `{{ contact.title }}` where a contact may have no name. The default email greeting now falls back to the title; a note you saved yourself is not changed. The sample letters in `examples/templates/` now print the recipient with `{{ recipient }}` and no longer show the client's name and address.

## Backup
Under **Settings > Backup**, choose a folder on another drive or a USB stick. From then on the program makes a backup by itself, at most once a day, whenever you use it; **Back up now** makes one on demand. Each backup is a new dated folder holding the database, the archive of sent documents, the templates and the email notes. Old backups are never deleted. Files that did not change since the previous backup are shared with it (on NTFS drives), so daily backups of a big archive take very little extra space. The Create a letter page warns when no backup exists or the last one is older than 14 days. The email password is not part of the backups: it stays in the Windows credential store.

To restore: close the app, then in a terminal in the project folder run
```powershell
uv run secretary restore "D:\Secretary backups\secretary-backup-20261204-100000"
```
Everything currently in the data folder is moved (not deleted) into a `before-restore-<time>` folder inside it, so a wrong choice can be undone by hand.

## First-time setup
1. Start the app and open **Settings**. Enter the SMTP host, port, security, sender and BCC address, then save. (Gmail: `smtp.gmail.com`, port 465, `ssl`; Outlook / Microsoft 365: `smtp.office365.com`, port 587, `starttls`.)
2. Under **Email password**, type the account password and press **Save password**. It goes into the Windows credential store and is never written to a file. For Gmail use an app password, not the normal one.
3. Use **Send test email** on the Settings page to confirm it works.

The password can be viewed or removed later in Windows: Control Panel > Credential Manager > Windows Credentials.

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
