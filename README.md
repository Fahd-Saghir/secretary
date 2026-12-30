# Secretary

A local Windows tool that sends templated business emails (NOC, payment request, invoice, ...) for a subcontractor. Pick a project and who it goes to, fill a few fields, preview, send. It generates the branded Word/PDF document, emails it over SMTP, archives a copy, and tracks invoices.

Full requirements: [docs/PRD.md](docs/PRD.md).

## Status
Early development.
- M0 project setup: done
- M1 foundation: clients, contacts, projects, custom project fields, SMTP settings with test email: done
- M2 message types and documents: message types, English/Arabic Word templates, email text, test render to Word and PDF: done
- M3 send flow: pick client, project, contacts and message type, fill the fields, preview the PDF, send with the PDF attached and a BCC copy, archive the files, and keep a send log: done
- M4 reference numbers and invoices: a configurable reference format per message type (tokens, restart rules), invoice records created on send, an Invoices page with outstanding and overdue totals and mark-as-paid: done
- M5 timelines, backup and polish: a Timeline page per client or project, one-click backup, Arabic month names in dates, quick-add contact and project on the Create a letter page: done
- Create a letter rework: three choices (the email ones greyed out), no quick-add, **Preview PDF** and **Download softcopy**: done
- M6 simple letters: one shared Word letter per language, message types are just a fixed subject and text, recipient comes from client/project/contact, Send asks only for the date (and amount for invoices): done. Follow-up round: fixed reference `SRM/<project code>/<number>`, official/unofficial stamp switch, independent, optionally linked clients, projects and contacts with delete and Excel import/export, a simpler message type page. Upgrading an existing database needs the letters uploaded in Settings once, and message types rewritten if they used custom fields (a backup of the old database is kept)

Sample templates (fake, English and Arabic) are in `examples/templates/`; regenerate them with `uv run python examples/make_sample_templates.py`.

- Recipients replace authorities: who a letter is addressed to is now a **recipient**, just a name and an address. Contacts are no longer shown or used (their data stays hidden in the file), the page is called **Projects and recipients**, and Create a letter only creates the PDF for now (emailing it comes back in a later version); existing authorities are upgraded automatically: done
- Letter style and variable table: a table of every variable on Settings and Message types (with Excel download), per-language paper, margins, font, size and line spacing for the letter text, a separate stamp image you can place, rotate and size, a sample-letter preview, and download of the current letter template: done
- Project client and engineers: a project has a plain-text **Client** and up to three engineers (an optional name and an optional email each), all usable in letters; existing projects get their Client filled in automatically: done
- Clients removed: there is no separate client list any more. A project's own **Client** box is the client (printed with `{{ project.client }}`); Create a letter, Timeline, Invoices, Send log, the Excel workbook and the archive folders no longer use client records, and old letters keep the client name they were made with: done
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

Open **Create a letter** (the first page) and work down the page: set the date, pick the **recipient** (optional) and the project and the subject, fill in the remaining fields, and press **Download softcopy**. At the top you choose what to do: **Create an official letter**, **Send an email** or **Send an email with an official letter**; the two email choices are shown but greyed out because email is switched off for now. Every recipient and every project is always available; the client name in the letter comes from the project's **Client** box. Recipients and projects are added only on the **Projects and recipients** page; if there are none yet, Create a letter says so and stops. **Preview PDF** shows the letter on the page and saves nothing. If you press **Download softcopy** twice for the same letter within five minutes, the second press is stopped and you can tick **Create it again anyway**. The Word file and PDF are saved under `data/archive/<Project>/<Year>/` (letters made before clients were removed stay in their old `<Client>/<Project>/<Year>/` folder and still open from the Send log), and every attempt, including failures, appears in **Send log**. After **Download softcopy**, the download buttons for the PDF and **Download the Word file to edit** appear at the top of the page, and every row of the **Send log** also offers **Download the Word file to edit**: a .docx of the same letter for changes by hand. With Word letters it is the letter itself; with HTML letters (the server) it is built from the HTML without Word, with the text, bold, right-to-left Arabic, header, pictures and footer, so the layout can differ slightly from the PDF. Edits made in Word are not saved back into the program; print or send that file yourself. A failed attempt still uses up its reference number; it is marked as failed in the log and the number is never reused.

**Download softcopy** makes the PDF, archives it and logs it with its reference number, and you can download it straight away. It needs no SMTP settings and no email address, and it shows as "PDF only (not emailed)" in the Send log. A recipient has no email address, so emailing the PDF is not offered on this page for now; the email settings in **Settings** are kept for when it comes back, and letters that were emailed by an older version still show their email addresses in the Send log and Timeline.

Reference numbers are the same for every message: `SRM/<project code>/<number>`, for example `SRM/R18/011`. Each project counts its own messages, across all message types, so every project needs a code. Choose **Official** (with the stamp) or **Unofficial** (no stamp) for each letter; to make the stamp optional, wrap it in `{% if official %}...{% endif %}` in the letter template (Word: `{%p if official %}` and `{%p endif %}` in their own paragraphs). Or upload the stamp as a separate picture under **Settings > Letter style** (see below): the program then puts it on official letters only, wherever you choose.

**Projects and recipients** has two lists, **Projects** and **Recipients**, as tabs. A **recipient** (for example SEWA) is who a letter is addressed to: a name (required) and an address (optional, several lines). Neither list needs the other, but a project can optionally be linked to recipients and a recipient to projects. A letter needs a project; the recipient is optional. Each project has a **Client** box (plain text) and three engineers, each with an optional name and an optional email, entered in the New project box or in the project's edit form; an email that is filled in must look like an email address, and clearing a row and saving removes that engineer. The Projects table shows the Client. Tick several rows in either list to delete them all at once (you are asked once, with the names listed); the page stays on the same tab afterwards. A project or recipient that was ever used in a letter can only be archived, not deleted. **Import / export (Excel)** exports projects (with the Client and Engineer 1 name, Engineer 1 email ... Engineer 3 email columns), recipients (name, address, projects) and message types (subject and text per language) to one workbook and imports an edited one back (new rows are added, existing ones updated, empty cells never erase what is stored, links are written as names separated by `;` and only ever added, nothing is deleted, and nothing is imported if any row is wrong). Recipients and projects are matched by name. A workbook exported by an older version still imports: its Authorities sheet is read as Recipients, its Clients sheet and Clients columns are ignored, and its contact sheets are ignored; a note on the page says what was ignored.

**Letter fields.** In the letter template, in message type subjects and texts, and in email notes you can use `{{ recipient.name }}` and `{{ recipient.address }}` (several lines), and `{{ recipient }}`, a ready-made block with the name, then the address. When a letter has no recipient they print empty text, never an error, and `{% if recipient %} ... {% endif %}` is skipped. `{{ authority.name }}` and `{{ authority.address }}` (the old names) still work, and the name `authority` cannot be used for your own fields. `{{ contact.title }}`, `{{ contact.name }}`, `{{ contact.email }}`, `{{ contact.role }}` and `{{ contacts }}` no longer exist, and neither does `{{ recipient.email }}`: a letter template, message type or email note that still uses them stops with an "unknown placeholder" message that names the field, and no reference number is used. From a project you can also use `{{ project.client }}` and, for the three engineers, `{{ project.engineer1_name }}`, `{{ project.engineer1_email }}`, and the same for `engineer2` and `engineer3` (empty text when not filled in); put an engineer's name or email in a letter that way. `{{ client.name }}`, `{{ client.abbreviation }}` and `{{ client.address }}` no longer exist: use `{{ project.client }}`. The engineers are not emailed yet. Your own project fields cannot use these names; a field you made earlier with one of them keeps its values, but letters print the built-in value.

**Variable table.** Settings (under Letter templates) and Message types show the same table of every variable: its name, what it prints, an example and where it works (letter template, message subject, message text, email note). Variables of your custom project fields are listed too. Type in the search box to narrow the list, or press **Download as Excel** to get the whole table as a sheet. Under each uploaded letter template, Settings also lists the variables that letter uses and warns about unknown ones, a missing `{{ body }}` and a missing `{{ ref }}` (a letter without `{{ ref }}` still sends; it just does not print its number).

**Letter templates: download and change.** Under **Settings > Letter templates**, **Download the current template** gives back exactly the Word or HTML file you uploaded (for example `letter_en.docx`). Change it in Word (or an editor) and upload it again with **Use this file**.

**Letter style and stamp.** Under **Settings > Letter style**, for each language you can set, without touching the template file:
- **Paper** (A4 or Letter) and the four **margins** in millimetres (0 to 60).
- The **font** (Arial, Times New Roman, Calibri or Tahoma, which also suits Arabic), the **font size** (8 to 20 pt) and the **line spacing** (1.0 to 2.0). These change only the letter text, the part that replaces `{{ body }}`. The letterhead, the "To" block, headings, header and footer keep the template's look, and sizes you pick in the editing box for one letter still win.
- A **stamp image** (PNG or JPG, up to 5 MB), its **position** (top left, top right, bottom left, bottom right, centre or custom), **From left / From top** offsets in millimetres, **width** in millimetres (the shape is kept) and **rotation** in degrees (-45 to 45, a positive number turns clockwise). With *custom* the offsets are measured from the page's top-left corner; with any other position they move the stamp from that spot (a minus sign goes left or up). The stamp is put on page 1 of **Official** letters only, on top of the text, so no text moves. A stamp that would fall outside the page is refused with a message.

Leave a box empty to keep the template's own value. Press **Preview** to see a PDF of a made-up sample letter with the values you typed (nothing is saved), **Save** to keep them, **Reset to template** to clear paper, margins, font, size and spacing, or **Remove stamp** to go back to the template's own stamp. Style is baked into each letter when it is made: letters already sent are never changed, and with nothing set, letters look exactly as before. If your template already has its own stamp picture inside `{% if official %}`, Settings warns that letters will show two stamps; remove the picture from the template file. On a computer without Word, a Word letter cannot be previewed as PDF: Settings says so, and you can download the template, edit it and upload it again (HTML letters preview anywhere). The Word file you can download for a letter carries the stamp and the style too.

**Invoices** lists every sent invoice-type message with outstanding and overdue totals. Mark one as paid when the money arrives.

**Timeline** shows everything sent, or only what went for one project, newest first, with Client and Recipient columns and filters for message type, status and dates. Open a row to see the full email, recipients and the saved files.

## Upgrading from an older version
**Authorities are now recipients.** The first start after this change makes a copy of your database named `secretary.db.before-0013.bak` (in the `data` folder), then renames authorities to recipients: every name, address, archived flag, project link and old letter keeps its place. **Contacts are hidden but kept in the file**: they are not shown, chosen, exported or usable any more, and the Create a letter page has no contact picker. `{{ authority.name }}` and `{{ authority.address }}` in your letter templates still work; `{{ contact.* }}` and `{{ contacts }}` do not, so replace them in letter templates, message types and email notes (use `{{ recipient.name }}`, or put the person in the project's engineer boxes). `{{ recipient }}` no longer prints a contact line first: it prints the recipient's name, then the address. Emailing from Create a letter is switched off for now; letters emailed before still show their addresses in the Send log. In Excel, the Authorities sheet is read as Recipients and the contact sheets are ignored. To go back to the older version, close the program, install the older version and copy `secretary.db.before-0013.bak` over `secretary.db` (letters made since the upgrade are then missing from the log). The program cannot go back by itself.

**Clients are removed.** The first start after this change makes a copy of your database named `secretary.db.before-0012.bak` (in the `data` folder), then removes the client list. Nothing else is lost: every project with an empty **Client** box gets the name of the first client it was linked to (first by name; a project whose box you filled in is left alone), and every old letter keeps its client's name as text, shown in the Send log, Timeline and Invoices. Letters keep their old archive folders and reference numbers do not change. A client's address, short name and notes are dropped. Letters made from now on show the project's Client as it was when they were made. Edit your letter templates, message types and email notes that use `{{ client.name }}` to `{{ project.client }}`; `{{ client.address }}` and `{{ client.abbreviation }}` have no replacement. To go back to the older version, close the program, install the older version and copy `secretary.db.before-0012.bak` over `secretary.db` (letters made since the upgrade are then missing from the log). The program cannot go back by itself.

Every project's **Client** is filled in from the first client it is linked to (first by name; empty if it has none), and the three engineers start empty. Nothing you typed is overwritten on later starts. If you had made a project field called "Client" yourself, `{{ project.client }}` now prints the project's built-in Client instead; copy the old values into the Client box if you want them back. Export a fresh workbook after upgrading: an old workbook's "Client" column now fills the built-in Client box of a project (a custom project field you made called Client keeps its old value).

In the version that introduced authorities, each contact you had became an authority with one contact (a second one with the same name became "Name (2)", the contact's title was the old role, "Contact" if it was empty). Those authorities are now recipients, as described above, and the contact rows are kept hidden. The sample letters in `examples/templates/` print the recipient with `{{ recipient }}` and no longer show the client's name and address.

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
No Word is needed there: upload an **HTML** letter per language in Settings (images embedded in the file) and PDFs are made with WeasyPrint. The image carries look-alike fonts for Arial, Times New Roman and Calibri (Liberation and Carlito) and Arabic fonts, so letter style fonts print sensibly; Tahoma falls back to a similar sans-serif font there.

```
echo SECRETARY_SMTP_PASSWORD=your-app-password > .env
docker compose up -d --build
```
Open http://<server>:8501. Data lives in the `secretary-data` volume; set the backup folder to `/backups` in Settings.
