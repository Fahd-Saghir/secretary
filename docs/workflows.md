# Secretary workflows

This document shows, as flowcharts, every workflow of the app as it works after pull requests #22 to #28. Every box comes from the code (`src/secretary/ui/pages/*.py` and `src/secretary/services/*.py`), not from older plans. The requirements are in [PRD.md](PRD.md); the day-to-day instructions are in the [README](../README.md).

The charts are Mermaid diagrams. GitHub draws them on this page. The primary user means the person who writes letters every day; the admin means the person who sets the program up.

Contents: [0 Map and legend](#0-map-of-the-app-and-legend) | [1 Create an official letter](#1-create-an-official-letter) | [2 Send an email (switched off)](#2-send-an-email-or-an-email-with-an-official-letter-switched-off) | [3 Reference numbers](#3-reference-number-lifecycle) | [4 Upload a file](#4-upload-a-file-to-a-letter) | [5 History](#5-history-timeline-send-log-invoices) | [6 Projects and recipients](#6-projects-and-recipients) | [7 Message types](#7-message-types) | [8 Project fields](#8-project-fields) | [9 Settings](#9-settings) | [10 Start-up, upgrade, backup](#10-start-up-upgrade-and-backup-restore) | [What changed](#what-changed-in-this-series)

## 0. Map of the app and legend

The sidebar has three groups. **Write** has one page, Create a letter. **History** (Timeline, Send log, Invoices) only reads what Create a letter made, plus two small actions: uploading a file to a letter and marking an invoice paid. **Set up** holds everything the admin prepares first: projects and recipients, message types, project fields and settings. All data stays on this computer.

Who uses what: the primary user works on Create a letter and History. The admin uses the Set up pages once, and again when something changes.

```mermaid
flowchart TD
  subgraph WRITE["Sidebar group: Write"]
    SEND(["Create a letter"]):::user
  end
  subgraph HIST["Sidebar group: History"]
    TL["Timeline"]:::step
    SL["Send log"]:::step
    INV["Invoices"]:::step
  end
  subgraph SETUP["Sidebar group: Set up"]
    DIR["Projects and recipients"]:::step
    MT["Message types"]:::step
    PF["Project fields"]:::step
    SET["Settings"]:::step
  end
  subgraph STORE["Stored in the data folder"]
    DB[("secretary.db: projects, recipients, message types, letters, invoices, uploads, settings, letter style")]:::step
    ARC[("archive folder: Project / Year / letter file, PDF and uploads")]:::step
    TPL[("templates folder: one letter per language, stamp images")]:::step
    NOTE[("cover_notes.json: email notes")]:::step
  end
  CRED[("Windows credential store: SMTP password")]:::step
  BAK[("Backup folder chosen in Settings")]:::step

  DIR -->|"projects and recipients"| DB
  PF -->|"extra project fields"| DB
  MT -->|"subject and text per language"| DB
  SET -->|"SMTP, letter style, backup folder"| DB
  SET -->|"letter templates and stamp"| TPL
  SET -->|"email notes"| NOTE
  SET -->|"email password"| CRED
  DB -->|"projects, recipients, message types"| SEND
  TPL -->|"letter template and style"| SEND
  SEND -->|"Download softcopy: letter row, reference number, invoice row"| DB
  SEND -->|"letter file and PDF"| ARC
  DB -->|"read"| TL
  DB -->|"read"| SL
  DB -->|"read"| INV
  ARC -->|"downloads"| TL
  ARC -->|"downloads"| SL
  TL -->|"upload a file to a letter"| ARC
  SL -->|"upload a file to a letter"| ARC
  INV -->|"mark as paid or unpaid"| DB
  DB -->|"daily and on demand"| BAK
  ARC -->|"daily and on demand"| BAK
  TPL -->|"daily and on demand"| BAK
  NOTE -->|"daily and on demand"| BAK
  BAK -.->|"restore command, program closed"| DB
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Legend for every chart in this document:

```mermaid
flowchart LR
  L1(["User action"]):::user
  L2["System step"]:::step
  L3{"Decision"}:::decision
  L4["Ends: writes History or a record"]:::writes
  L5["Ends: writes nothing"]:::nothing
  L6["Ends: an error is shown"]:::error
  L7["Designed but switched off"]:::off
  L1 --> L2
  L2 --> L3
  L3 -->|"Yes"| L4
  L3 -->|"No"| L5
  L3 -->|"Fails"| L6
  L2 -.->|"dashed arrow: off or rarely used path"| L7
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Rounded boxes are things the user does, plain boxes are steps the program does, diamonds are decisions, green boxes are the places where something is saved, grey boxes mean nothing was saved, red boxes are errors and dashed grey boxes are switched off.

## 1. Create an official letter

This is the main workflow. The user picks a date, recipient, project and subject, optionally edits the letter text, previews the PDF and then presses **Download softcopy**, which creates the letter for real: it gets a reference number, is archived, is written to History and is offered as PDF and Word downloads. The primary user does this every day.

The page has three choices at the top: Create an official letter, Send an email and Send an email with an official letter. The two email choices are shown but disabled, because `EMAIL_CHOICES_ENABLED` in `services/sending.py` is `False`. The page forces the first choice whatever the browser remembered.

### 1a. Fill in the letter

```mermaid
flowchart TD
  A(["Open Create a letter"]):::user
  B["Show a backup warning if no backup folder is set, the drive is missing, no backup exists yet, or the last one is over 14 days old"]:::step
  C["If a letter was just created, show Download the PDF and Download the Word file for it"]:::step
  D["Show the three choices. Only Create an official letter is active"]:::step
  OFF["If the switch is turned on later: the email choices show Sending email is not available yet and the page stops"]:::off
  G{"At least one active recipient and one active project?"}:::decision
  H["Info: add one first on Projects and recipients. The page stops"]:::nothing
  I(["Choose the date (today by default)"]):::user
  J(["Choose a recipient (optional, empty at first)"]):::user
  K(["Choose the project (the first is preselected)"]):::user
  L(["Choose the Subject, which is a message type"]):::user
  M{"Any message types exist?"}:::decision
  M1["Info: set up a subject under Message types. The page stops"]:::nothing
  N{"Ready in at least one language?"}:::decision
  N1["Warning lists what is missing (letter template, empty subject or text, unknown placeholder). The page stops"]:::nothing
  O{"More than one language ready?"}:::decision
  O1(["Choose the language"]):::user
  P(["Choose Official (with stamp) or Unofficial (no stamp)"]):::user
  Q{"Is the type an invoice?"}:::decision
  Q1(["Type the amount and an optional due date"]):::user
  R["Suggest the next reference number. Nothing is reserved"]:::step
  S{"Does the project have a valid code?"}:::decision
  S1["Warning, for example the project has no code. The page stops"]:::nothing
  T["Fill the type's subject and text with the project, recipient, date and reference"]:::step
  U{"Does it render? Invoice amount must be above zero and the due date not before the date"}:::decision
  U1["Info message, for example Enter the invoice amount. The page stops"]:::nothing
  V(["Optionally edit the letter text in the editor: bold, size, lists, paste"]):::user
  W["An edited text is cleaned and replaces the type's text for this letter only"]:::step
  X["Show the Subject line (read only) and the suggested reference number"]:::step
  Y["Show Preview PDF and Download softcopy (charts 1b and 1c)"]:::step

  A --> B --> C --> D
  D -.-> OFF
  D --> G
  G -->|"No"| H
  G -->|"Yes"| I --> J --> K --> L --> M
  M -->|"No"| M1
  M -->|"Yes"| N
  N -->|"No"| N1
  N -->|"Yes"| O
  O -->|"Yes"| O1 --> P
  O -->|"No"| P
  P --> Q
  Q -->|"Yes"| Q1 --> R
  Q -->|"No"| R
  R --> S
  S -->|"No"| S1
  S -->|"Yes"| T --> U
  U -->|"No"| U1
  U -->|"Yes"| V --> W --> X --> Y
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 1b. Preview PDF

```mermaid
flowchart TD
  A(["Press Preview PDF"]):::user
  B["Forget any older preview"]:::step
  C["Make a temporary folder and use the suggested reference number"]:::step
  D{"Checks pass? project and type active, recipient not archived, type ready, subject and text not empty"}:::decision
  E["Red message with the reason"]:::error
  F["Fill the letter template and make the letter file"]:::step
  G{"PDF made by Word (Word letter) or WeasyPrint (HTML letter)?"}:::decision
  H["Show The PDF could not be created and the reason"]:::error
  I["Show the PDF on the page and remember which letter it was for"]:::step
  J["Delete the temporary folder"]:::step
  K["Nothing is saved: no letter row, no archive file, no reference number used"]:::nothing
  L{"Did anything change since the preview?"}:::decision
  M["Caption: The letter changed since the last preview. Press Preview PDF again"]:::nothing

  A --> B --> C --> D
  D -->|"No"| E --> J
  D -->|"Yes"| F --> G
  G -->|"No"| H --> J
  G -->|"Yes"| I --> J
  J --> K
  I -.-> L
  L -->|"Yes"| M
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 1c. Download softcopy, before the transaction

```mermaid
flowchart TD
  A(["Press Download softcopy"]):::user
  B{"PDF engine installed? Word for a Word letter, WeasyPrint for an HTML letter"}:::decision
  C{"Stamp image readable?"}:::decision
  D["Attempt 1 to 3: make a temporary folder"]:::step
  E["Work out the suggested reference and fill the subject and text"]:::step
  F{"Checks pass? project and type active, recipient not archived, type ready, invoice amount valid"}:::decision
  G{"Same letter made in the last 5 minutes? same recipient, project, type, amount, stamp choice"}:::decision
  H["Warning shown and the checkbox Create it again anyway appears. Nothing saved"]:::nothing
  I(["Tick Create it again anyway and press again"]):::user
  J["Make the letter file and the PDF in the temporary folder. The database is not locked while Word works"]:::step
  K{"Both files exist?"}:::decision
  L["Short transaction (chart 1d)"]:::step
  ERR["Page shows: Nothing was saved. The letter was not created. plus the reason"]:::error

  A --> B
  B -->|"No"| ERR
  B -->|"Yes"| C
  C -->|"No"| ERR
  C -->|"Yes"| D --> E --> F
  F -->|"No"| ERR
  F -->|"Yes"| G
  G -->|"Yes, not ticked"| H --> I --> A
  G -->|"No, or ticked"| J --> K
  K -->|"No"| ERR
  K -->|"Yes"| L
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 1d. Download softcopy, the short transaction

```mermaid
flowchart TD
  A["Start one short database transaction"]:::step
  B{"Reserve the next free number. Is it the number already printed in the letter?"}:::decision
  C["Roll back. Another tab took the number while the files were made"]:::nothing
  D{"Attempts left? (3 in all)"}:::decision
  E["Back to the attempt: new suggestion, new files"]:::step
  F["Delete leftover archive files named in the marker file data/creating.json that no letter uses"]:::step
  G{"Duplicate check once more, unless Create it again anyway was ticked"}:::decision
  H{"Do the archive files Project/Year/Ref (letter file or PDF) already exist?"}:::decision
  I["Add the letter row: status PDF only, reference, date, subject, text, project, recipient, client name as text, official flag"]:::step
  J{"Row accepted? project, recipient and type still exist"}:::decision
  K{"Is the type an invoice?"}:::decision
  K1["Add the invoice row: amount and due date"]:::step
  L["Write the marker file listing the two archive paths"]:::step
  M["Copy the letter file and the PDF into the archive"]:::step
  N["Commit: number, letter row, invoice row and files become permanent"]:::writes
  O["Delete the marker file"]:::step
  P["Page: drop the preview, keep the letter for the download buttons, show a success message with the reference, clear the typed fields, check the daily backup again"]:::step
  Q["Show PDF and Word downloads at the top: the Word file is the letter itself, or a Word copy made from an HTML letter"]:::step
  FAIL["Any error before the commit: delete the files copied so far and the marker, roll back. The number is free again. No row, no invoice"]:::error
  GIVEUP["Error: Other letters were being created at the same time. Try again"]:::error
  CRASH["If the program is killed after copying: the marker stays and the next letter deletes those files"]:::off

  A --> B
  B -->|"No"| C --> D
  D -->|"Yes"| E
  D -->|"No"| GIVEUP
  B -->|"Yes"| F --> G
  G -->|"Duplicate"| FAIL
  G -->|"Not a duplicate"| H
  H -->|"Yes: nothing is overwritten"| FAIL
  H -->|"No"| I --> J
  J -->|"No: deleted in the meantime"| FAIL
  J -->|"Yes"| K
  K -->|"Yes"| K1 --> L
  K -->|"No"| L
  L --> M --> N --> O --> P --> Q
  M -.-> CRASH
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Rules
- Creating a letter is all or nothing. If the PDF cannot be made, or anything fails before the commit, there is no letter row, no invoice, no archive file, and the reference number is given out again next time.
- **Preview PDF** never saves anything and never uses a reference number. The number shown on the page is only a suggestion until **Download softcopy**.
- The duplicate warning compares recipient, project, message type, amount and due date, and the Official/Unofficial choice within 5 minutes. It does not compare the edited letter text, so a letter with the same details but different text is also warned about.
- Archive files are never overwritten. The letter files are `archive/<Project>/<Year>/<Ref>.docx` (or `.html`) and `.pdf`.
- The recipient is optional. A letter without one is saved with no recipient.
- Pickers show only active (not archived) projects, recipients and message types.
- The letter is made with the shared letter template of its language and the letter style saved in Settings at that moment. Old letters never change.
- A recipient has no email address, so there is nothing to email. That is why the email choices are off.

## 2. Send an email, or an email with an official letter (switched off)

Both email choices are visible but greyed out. The sending code for them exists and is tested, but nothing on the page can reach it while `EMAIL_CHOICES_ENABLED` is `False`, and the page does not yet have its own flow for them (it stops after the choice). The chart shows the path as designed in `sending.send` and `sending._email`, so it is clear what turning it on later would do. Nothing in this chart can happen today.

```mermaid
flowchart TD
  OFF["EMAIL_CHOICES_ENABLED is False: both email choices are disabled and the page uses Create an official letter"]:::off
  A["Designed path: the draft has send_email on and the To addresses typed by the user"]:::off
  B{"Every To and CC address valid, at least one To?"}:::decision
  C{"SMTP settings complete? host, port, security, sender address, BCC address if given"}:::decision
  D{"Password found? first SECRETARY_SMTP_PASSWORD, then the Windows credential store"}:::decision
  E["Same creation steps as a letter (chart 1c and 1d), plus the email note is filled in early so a broken note stops everything before any file is made"]:::step
  F["Letter row committed with status Interrupted (pending) and the To, CC and BCC addresses. No invoice yet"]:::writes
  G["Build the message: the email note as body, the PDF attached, an HTML copy with right-to-left for Arabic"]:::step
  H["Connect by SSL or STARTTLS, log in, send to To, CC and the BCC address (BCC only in the envelope)"]:::step
  I{"What happened?"}:::decision
  S1["Sent, with the time"]:::writes
  S2["Partly sent: the server refused some addresses, the error lists them, time set"]:::writes
  S3["Unknown (check BCC): the connection broke after handing over the message, it may have been delivered"]:::writes
  S4["Failed with the error text. The row and its number are kept"]:::writes
  S5["Program stopped in the middle: the row stays Interrupted and the details page warns to check with the recipient"]:::writes
  J{"Status is not Failed and the type is an invoice?"}:::decision
  K["Add the invoice row"]:::writes
  L["Commit the outcome"]:::writes
  ERR["Error shown, nothing written, the number stays free"]:::error

  OFF -.-> A
  A -.-> B
  B -->|"No"| ERR
  B -->|"Yes"| C
  C -->|"No"| ERR
  C -->|"Yes"| D
  D -->|"No"| ERR
  D -->|"Yes"| E --> F --> G --> H --> I
  I -->|"Accepted by everyone"| S1
  I -->|"Some refused"| S2
  I -->|"Connection lost after handover"| S3
  I -->|"Login, connection or other error"| S4
  I -->|"Crash"| S5
  S1 --> J
  S2 --> J
  S3 --> J
  S4 --> L
  J -->|"Yes"| K --> L
  J -->|"No"| L
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Rules
- Status labels shown in History: Sent, PDF only (not emailed), Partly sent, Unknown (check BCC), Failed, Interrupted.
- Unlike a failed letter, a failed email keeps its row and its reference number, because the letter itself already exists. (Failed rows also remain from older versions.)
- A letter whose email failed gets no invoice row. Every other outcome does, for invoice types.
- BCC is never written in a header. It is added to the envelope only.
- The email body is only the short note from Settings > Email note; the full letter is the PDF attachment.
- The Settings test email works today and is independent of this switch (section 9).

## 3. Reference number lifecycle

A reference looks like `SRM/<project code>/<number>`, for example `SRM/R18/011`. Each project counts its own letters across all message types. The user never types a number. The program suggests one, and reserves it only at the moment the letter is really created.

### 3a. Suggest (shown on the page, in previews, at the start of an attempt)

```mermaid
flowchart TD
  A(["A page, preview or attempt asks for the next reference"]):::user
  B{"Project code present?"}:::decision
  C{"Code uses only letters, digits, - _ and . ?"}:::decision
  D["Read the project's last used number (0 if it has none)"]:::step
  E["Try last + 1, padded to three digits"]:::step
  F{"Reference longer than 60 characters?"}:::decision
  G{"Does a letter already have this reference? (case ignored)"}:::decision
  H["Try the next number (up to 10000 times)"]:::step
  I["Return the reference. Nothing is written or reserved"]:::nothing
  ERR1["Error: the project needs a project code"]:::error
  ERR2["Error: the code may use only letters, digits, - _ and ."]:::error
  ERR3["Error: the reference would be too long"]:::error
  ERR4["Error: no free reference number was found"]:::error

  A --> B
  B -->|"No"| ERR1
  B -->|"Yes"| C
  C -->|"No"| ERR2
  C -->|"Yes"| D --> E --> F
  F -->|"Yes"| ERR3
  F -->|"No"| G
  G -->|"Yes"| H
  H -->|"Tried 10000"| ERR4
  H --> E
  G -->|"No"| I
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 3b. Reserve, keep or give back

```mermaid
flowchart TD
  A["Inside the creation transaction (chart 1d): make sure the project has a counter row, starting at 0"]:::step
  B["Raise the counter by one in a single UPDATE: two tabs can never get the same number"]:::step
  C{"Does a letter already have this reference, for example two projects sharing a code?"}:::decision
  D["Skip it and raise the counter again"]:::step
  E{"Same number as the one printed in the letter?"}:::decision
  F["Roll back: the counter returns to its old value. The caller starts again with a new suggestion"]:::nothing
  G["Continue creating the letter"]:::step
  H{"Commit?"}:::decision
  I["Counter and letter row are saved together: the number is kept for good"]:::writes
  J["Error: roll back. The counter returns to its old value, so the next letter gets this number"]:::nothing
  K["Program killed between copying the files and the commit"]:::off
  L["Marker file data/creating.json still lists the copied files"]:::off
  M["Next letter, inside its own transaction, deletes the listed files that no letter row uses, then removes the marker"]:::step

  A --> B --> C
  C -->|"Yes"| D --> B
  C -->|"No"| E
  E -->|"No"| F
  E -->|"Yes"| G --> H
  H -->|"Yes"| I
  H -->|"No"| J
  G -.-> K -.-> L -.-> M
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Rules
- Numbers are per project and shared by all message types. Two projects should not share a code, but the program copes: the second skips numbers that are taken.
- A number is used up only by a committed letter. Previews, failed creations, duplicate warnings and rollbacks leave no gap.
- Uniqueness is enforced by the database (unique `ref`), by the single-statement counter, and by the case-insensitive check, because Windows file names ignore case.
- Changing a project's code later does not renumber anything. Old letters keep their reference. The counter continues from the project's last number.
- The archive file names come from the reference, cleaned for Windows (`/` becomes `_`).

## 4. Upload a file to a letter

The user can attach a file to a letter that already exists, for example the signed scan. It is done in the letter's details, which are the same on the Send log page (the Details picker) and the Timeline page (the Open picker). The letter itself never changes.

```mermaid
flowchart TD
  A(["Open a letter's details in Send log (Details) or Timeline (Open)"]):::user
  B["List the uploaded files newest first with name, size, date and a Download button, or say No files uploaded yet"]:::step
  C(["Choose a file: PDF, Word (.docx), JPG or PNG, up to 20 MB"]):::user
  D(["Press Upload"]):::user
  E{"A file chosen?"}:::decision
  F{"Same file already stored in this session? (double click guard)"}:::decision
  G["Clean the name: keep the part after the last slash, drop control characters"]:::step
  H{"Extension is pdf, docx, jpg, jpeg or png?"}:::decision
  I{"File not empty and not over 20 MB?"}:::decision
  J{"Content matches the type? PDF has the PDF mark, PNG and JPEG have their signature, Word is a real zip with a document (a password protected Word file fails)"}:::decision
  K["Choose the stored name Ref-upload-N-name.ext in the letter's archive folder. N counts up until the name is free in the database and on disk"]:::step
  L["Create the file exclusively (never overwrite) and write the bytes"]:::step
  M["Add the upload row: original name, size, time. Commit"]:::writes
  N["Success: The file was added to the reference. The list refreshes"]:::step
  O["The letter row, its status, reference and date are unchanged"]:::nothing
  E1["Choose a file first"]:::error
  E2["Only PDF, Word (.docx), JPG and PNG files can be uploaded"]:::error
  E3["The file is empty, or larger than 20 MB"]:::error
  E4["This does not look like a real file of that type"]:::error
  E5["The file could not be saved: the part-written file is removed and the database rolled back"]:::error

  A --> B --> C --> D --> E
  E -->|"No"| E1
  E -->|"Yes"| F
  F -->|"Yes"| N
  F -->|"No"| G --> H
  H -->|"No"| E2
  H -->|"Yes"| I
  I -->|"No"| E3
  I -->|"Yes"| J
  J -->|"No"| E4
  J -->|"Yes"| K --> L
  L -->|"Write or save fails"| E5
  L -->|"Written"| M --> N --> O
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Rules
- Allowed: PDF, Word (`.docx`), JPG/JPEG and PNG, up to 20 MB each.
- Uploads are stored next to the letter's own files: `archive/<Project>/<Year>/<Ref>-upload-<n>-<name>.<ext>`. The name part is cleaned and cut to 40 characters; the original name is kept and shown in the list.
- A second upload with the same name is stored under a new number. Nothing is ever overwritten.
- There is no delete, replace or rename of an upload, and none for the letter either.
- Uploads are included in the backup, because they live in the archive folder.
- If an uploaded file is missing from the archive, the list says This file is missing from the archive.
- The app never opens or scans the file beyond the signature check.

## 5. History: Timeline, Send log, Invoices

The three History pages show what was created. Every time they show is in UAE time (UTC+4); stored times stay UTC. **Timeline** is the filterable list, **Send log** is the plain newest-first list with every status, and **Invoices** tracks money. History changes in exactly three ways: a letter is created, an email is sent (switched off today), or a file is uploaded to a letter. Marking an invoice paid changes only the invoice record. The primary user reads these pages and uploads scans; the admin uses the filters to check work.

### 5a. Timeline and Send log

```mermaid
flowchart TD
  A(["Open Timeline"]):::user
  B(["Pick a project (All projects, or one, archived ones included)"]):::user
  C["For one project, show its header: code, status and the filled-in project fields"]:::step
  D(["Optionally filter by message type, status (Sent, PDF only, Partly sent, Unknown, Failed, Interrupted) and a date range"]):::user
  E["Query up to 501 letters, newest letter date first. One picked date means that single day"]:::step
  F{"Any rows?"}:::decision
  G["Info: Nothing sent here yet"]:::nothing
  H["Show the latest 500 with a caption if there are more"]:::step
  I["Table: date, ref, type, client text, project, recipient, To, status, invoice amount and state. Click a heading to sort"]:::step
  J(["Pick a letter in Open"]):::user
  K["Letter details: status, warning if interrupted, error, subject, recipient, To, CC, BCC, text"]:::step
  L["Download PDF, and Download Word file (a Word letter as it is, an HTML letter converted)"]:::step
  M["Uploaded files and the Upload box (chart 4)"]:::step
  A2(["Open Send log"]):::user
  B2(["Optionally filter by status only"]):::user
  C2["Query the latest 200 by creation time. Columns: when, ref, type, client text, project, recipient, To, subject, status"]:::step
  F2{"Any rows?"}:::decision
  G2["Info: Nothing here yet"]:::nothing
  J2(["Pick a letter in Details"]):::user

  A --> B --> C --> D --> E --> F
  F -->|"No"| G
  F -->|"Yes"| H --> I --> J --> K
  A2 --> B2 --> C2 --> F2
  F2 -->|"No"| G2
  F2 -->|"Yes"| J2 --> K
  K --> L --> M
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 5b. Invoices

```mermaid
flowchart TD
  A(["Open Invoices"]):::user
  B(["Pick a project (or All) and a status: All, Sent, Overdue, Paid"]):::user
  C["Totals: Outstanding and Overdue, always over every unpaid invoice of the chosen project, whatever the status filter shows"]:::step
  D{"Any invoices?"}:::decision
  E["Info: No invoices here yet"]:::nothing
  F["Table of up to 500: ref, client text, project, issued, due, amount, status, delivery, paid date. Unpaid first, by due date"]:::step
  G(["Pick an invoice under Payment"]):::user
  H{"Already paid?"}:::decision
  I(["Press Mark as unpaid"]):::user
  J["Paid date cleared and committed. Message: unpaid again"]:::writes
  K(["Choose the paid date (today by default) and press Mark as paid"]):::user
  L{"Valid? not already paid, not in the future, not before the invoice date"}:::decision
  M["Paid date saved and committed. Message: marked as paid"]:::writes
  N["Red message and nothing saved"]:::error

  A --> B --> C --> D
  D -->|"No"| E
  D -->|"Yes"| F --> G --> H
  H -->|"Yes"| I --> J
  H -->|"No"| K --> L
  L -->|"Yes"| M
  L -->|"No"| N
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### What writes History, and what does not

| Action | History (letter, invoice, upload) | Reference number |
|---|---|---|
| Download softcopy succeeds | Writes: one letter row, one invoice row for invoice types, files in the archive | Used |
| Email sent (switched off) | Writes: the row (Interrupted), then its outcome | Used |
| Upload a file to a letter | Writes: one upload row and one file next to the letter | Not used |
| Mark an invoice paid or unpaid | Changes the invoice's paid date only. No new entry. The Timeline Invoice column shows the new state | Not used |
| Preview PDF on Create a letter | Nothing | Not used |
| Download softcopy fails (PDF cannot be made, archive file exists, any error) | Nothing, and no archive file stays | Given back |
| Duplicate warning (Create it again anyway not ticked) | Nothing | Not used |
| Test render on Message types | Nothing | Not used |
| Letter style preview in Settings | Nothing | Not used |
| Test email in Settings | Nothing | Not used |
| Add, edit, archive, restore or delete a project, recipient, message type or project field | Nothing | Not used |
| Excel export or import | Nothing in History (it only changes projects, recipients and message types) | Not used |
| Upload a letter template, save the letter style, email note, SMTP or backup folder | Nothing | Not used |
| Backup | Nothing | Not used |
| Restore from a backup (command line) | Replaces the whole data folder with the backup's (the old data is kept aside) | Whatever the backup had |

Rules
- Letters are never edited or deleted from the app. Only the status of an old email row or an invoice's paid date can change.
- Rows written by older versions, such as Failed ones, stay exactly as they were and still appear in Send log and Timeline.
- The Client column is text saved on each letter when it was made, so later edits to a project do not change old rows.
- Timeline lists up to 500 letters, Send log the latest 200, Invoices up to 500.
- The Invoices page has no details view. To see a letter's text, Word copy or uploads, open the letter in Timeline or Send log. An invoice's Sent status means unpaid and not yet overdue.

## 6. Projects and recipients

A **project** has a name, a code (used in the reference number), notes, a status (active or closed), a plain-text Client, three people (project manager, designer and project surveyor, optional name and email each) and any custom project fields. A **recipient** is a name, an address and an optional engineer name. The two lists are separate; the app no longer offers linking them. The admin sets these up. There are no client records and no contacts in the app.

### 6a. Add a project or a recipient

```mermaid
flowchart TD
  A(["Open Projects and recipients"]):::user
  B(["Press New project or New recipient (a dialog opens)"]):::user
  C(["Fill in the form. Project: name, code, notes, Client, project manager, designer and project surveyor, project fields. Recipient: name, address lines, optional engineer name"]):::user
  D(["Press Add project or Add recipient"]):::user
  E{"Name filled in, at most 200 characters, and for projects without a semicolon?"}:::decision
  F{"Name new? Compared without case, Unicode form or Arabic marks, archived records included"}:::decision
  G{"Project only: code at most 50 characters using letters, digits, - _ and . ?"}:::decision
  H{"Project only: the three people's emails valid and project field values valid (required, number, date, dropdown)?"}:::decision
  I["Create the record, commit"]:::writes
  J["Message: added. The lists refresh"]:::step
  ERR["Red message in the dialog. Nothing saved, the dialog stays open"]:::error

  A --> B --> C --> D --> E
  E -->|"No"| ERR
  E -->|"Yes"| F
  F -->|"No"| ERR
  F -->|"Yes"| G
  G -->|"No"| ERR
  G -->|"Yes"| H
  H -->|"No"| ERR
  H -->|"Yes"| I --> J
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 6b. Edit, archive, restore and delete

```mermaid
flowchart TD
  A(["Open the Projects or Recipients tab. Show archived is a toggle"]):::user
  B(["Click a row, tick several rows, or pick one in the search box"]):::user
  C{"How many chosen?"}:::decision
  D["Hint: click a row, or use the search box"]:::nothing
  E["One row: the edit form opens"]:::step
  F["Several rows: only bulk delete is offered"]:::step
  G(["Change the fields and press Save"]):::user
  H{"Same checks as when adding"}:::decision
  I["Record saved, stored links left as they are, commit. Message: saved"]:::writes
  J(["Press Archive or Restore"]):::user
  K["Archived flag flipped and committed. Archived records disappear from pickers but stay in old letters"]:::writes
  L(["Press Delete"]):::user
  M["Warning lists the records: Delete permanently? This cannot be undone"]:::step
  N(["Press Cancel or Yes, delete"]):::user
  O{"For each record: was it ever used in a letter? (projects: any letter; recipients: any letter, including ones that used a hidden contact)"}:::decision
  P["Refused for that record: it has N letters in the send log, archive it instead. It is kept"]:::error
  Q["Record deleted with its links"]:::writes
  R["Commit once. Message says how many were deleted and why others were refused"]:::step
  ERR["Red message, nothing saved"]:::error

  A --> B --> C
  C -->|"None"| D
  C -->|"One"| E
  C -->|"Several"| F
  E --> G --> H
  H -->|"Fails"| ERR
  H -->|"Passes"| I
  E --> J --> K
  E --> L
  F --> L
  L --> M --> N
  N -->|"Cancel"| D
  N -->|"Yes, delete"| O
  O -->|"Used"| P --> R
  O -->|"Never used"| Q --> R
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 6c. Excel export and import

```mermaid
flowchart TD
  A(["Open the Import / export (Excel) tab"]):::user
  B(["Press Prepare Excel file, then Download the Excel file"]):::user
  C["One workbook: Projects (name, code, status, notes, Client, project manager, designer and project surveyor name and email, project fields; old Engineer 1 to 3 headings are still read), Recipients (name, address, engineer, Projects separated by semicolons), Message types (one row per language)"]:::step
  D(["Edit in Excel. Choose the file under Import an Excel file and press Import"]):::user
  E{"Valid .xlsx and at most 10 MB?"}:::decision
  F{"Has a Projects, Recipients, Message types or old Authorities sheet, or an old Clients or contacts sheet?"}:::decision
  G["Notes: an old Clients sheet or column is ignored, an old contacts sheet is ignored. The old Authorities sheet is read as Recipients"]:::step
  H["Open a savepoint. Read Projects: match by name, blank cell keeps the stored value"]:::step
  I["Read Recipients (Authorities sheet first, then Recipients): match by name, links to projects are only added, never removed"]:::step
  J["Read Message types: language en or ar, Invoice yes, no or empty, one row per language"]:::step
  K{"Any row invalid? unknown project name, bad status, bad email, bad language, duplicate name"}:::decision
  L["Roll back the savepoint and the session. Show Nothing was imported and the first 50 problems with sheet and row"]:::error
  M["Commit. Message: counts added and updated per sheet, plus the notes"]:::writes
  N["The file is refused with the reason"]:::error

  A --> B --> C
  A --> D --> E
  E -->|"No"| N
  E -->|"Yes"| F
  F -->|"No"| N
  F -->|"Yes"| G --> H --> I --> J --> K
  K -->|"Yes"| L
  K -->|"No"| M
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Rules
- A project or recipient that was ever used in a letter can only be archived, never deleted. Unused ones can be deleted, one or many at a time, after one confirmation.
- Archiving a project or recipient hides it from the Create a letter pickers; making a letter with an archived one is refused. Old letters are not changed.
- Names must be unique among projects (and among recipients), compared loosely, archived ones included. A project name cannot contain `;` because Excel uses it between links.
- The project code becomes part of every reference and file name, so only letters, digits, `-`, `_` and `.` are allowed.
- Excel export contains only active (not archived) projects, recipients and message types.
- Excel import adds and updates, never deletes, and blank cells never erase stored values. It either imports everything or nothing.
- The app no longer shows or changes links between projects and recipients; stored links stay in the file, only Excel can still add them, and they do not limit the Create a letter pickers.
- The project's Client and three people (1 project manager, 2 designer, 3 project surveyor) are text stored on the project, available in letters as `project.client` and `project.engineer1_name` to `project.engineer3_email`. The recipient's engineer is `recipient.engineer`. Nobody is emailed.
- Excel link columns are only written on the Recipients sheet. The old authority and contact data stay hidden in the database file.

## 7. Message types

A message type is a fixed subject and text, in English and/or Arabic, that fills the shared letter template (for example Completion of works, or Invoice). The admin writes them once; the primary user just picks one under **Subject** on Create a letter. Every type shares one letter layout per language, uploaded in Settings.

```mermaid
flowchart TD
  A(["Open Message types"]):::user
  B{"Any message types?"}:::decision
  C["Info: press New message type"]:::nothing
  D(["Press New message type, type a name, press Create"]):::user
  E{"Name filled in, at most 200 characters, not used by another type (archived included)?"}:::decision
  F["Type created with an empty English version and an empty Arabic version. It is not ready until text is written"]:::writes
  G(["Pick a type (Show archived is a toggle)"]):::user
  H["Banner: Ready to send in the listed languages, or Not ready with the problems: no letter template, unknown placeholders, no body in the letter, empty subject, empty text"]:::step
  I{"Type has only one language (older types)?"}:::decision
  J(["Press Add English or Add Arabic"]):::user
  K(["Edit the name, the subject and text of each language, and under More options the CC addresses and the invoice flag. Press Save"]):::user
  L{"Name unique? CC addresses valid emails? Placeholder syntax valid?"}:::decision
  M["Saved and committed. Unknown placeholder names are not refused here: they make the banner say Not ready"]:::writes
  N["Red message. Nothing saved"]:::error
  O["Variables you can use: searchable table with Excel download"]:::step
  P(["Press Test English or Test Arabic with sample data"]):::user
  Q{"Letter template for that language uploaded and the text renders?"}:::decision
  R["Fill the shared letter with a made-up project and recipient and reference SAMPLE-0001, in a temporary folder"]:::step
  S["Show subject and text. Download the letter file. Download the PDF, or a warning if the PDF could not be made"]:::step
  T["Nothing is saved and no reference number is used"]:::nothing
  U["Red message, for example Upload a letter template for this language first"]:::error
  V(["Press Archive this message type or Restore"]):::user
  W["Archived flag flipped. An archived type is hidden from Create a letter"]:::writes

  A --> B
  B -->|"No"| C --> D
  B -->|"Yes"| G
  D --> E
  E -->|"No"| N
  E -->|"Yes"| F --> G
  G --> H --> I
  I -->|"Yes"| J --> K
  I -->|"No"| K
  K --> L
  L -->|"No"| N
  L -->|"Yes"| M
  H --> O
  G --> P --> Q
  Q -->|"No"| U
  Q -->|"Yes"| R --> S --> T
  G --> V --> W
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Rules
- A type is sendable in a language only when its subject and text are filled, use only known placeholders, and the shared letter template of that language exists, has `{{ body }}` and only known placeholders. The Create a letter page offers only the ready languages.
- The text can still be edited for one letter on the Create a letter page; that never changes the type.
- The invoice flag makes Create a letter ask for an amount and an optional due date, makes `{{ amount }}` and `{{ due_date }}` available in the subject and text, and creates an invoice row for each letter made.
- Message types are archived, never deleted. A letter keeps its type even when archived.
- The CC addresses are validated and kept (and travel in the Excel Message types sheet), but nothing uses them today: Create a letter does not email, and the page never fills a CC list.
- Test renders use the saved letter style and the shared letter template and write nothing.

## 8. Project fields

Extra fields for every project, such as site or PO number, defined in the app with no code. They appear in the project forms, as Excel columns, in the Timeline project header and as `{{ project.<key> }}` in letters and texts. The admin manages them.

```mermaid
flowchart TD
  A(["Open Project fields"]):::user
  B["List of fields: label, key, type, Required. Buttons Up, Down and Delete per field"]:::step
  C(["Press Up or Down"]):::user
  D["Order changed and committed. The order is the order in project forms"]:::writes
  E(["Press Delete"]):::user
  F["Warning: its values are removed from every project and this cannot be undone"]:::step
  G(["Press Cancel or Yes, delete"]):::user
  H["Field and every stored value of it are removed from all projects, committed"]:::writes
  I(["Fill in Add a field: label, type (short text, long text, number, date, dropdown), dropdown options, default, required. Press Add field"]):::user
  J{"Label given? Type known? Dropdown has an option?"}:::decision
  K["Key made from the label: lower case a to z, digits and underscores. A label with no Latin letters gets field, field_2 and so on"]:::step
  L{"Key not already a field and not a name the program fills itself (name, code, notes, client, engineer fields, dict method names)?"}:::decision
  M{"Default value valid for the type?"}:::decision
  N["Field added at the end and committed. Existing projects get an empty value, which letters print as empty"]:::writes
  ERR["Red message. Nothing saved"]:::error

  A --> B
  B --> C --> D
  B --> E --> F --> G
  G -->|"Yes, delete"| H
  G -->|"Cancel"| B
  B --> I --> J
  J -->|"No"| ERR
  J -->|"Yes"| K --> L
  L -->|"No"| ERR
  L -->|"Yes"| M
  M -->|"No"| ERR
  M -->|"Yes"| N
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Rules
- Only add, reorder and delete exist. An existing field cannot be edited; delete it and add it again to change it (its values are lost).
- A Required field must be filled whenever a project is added or saved, so a new required field makes saving older projects ask for a value.
- A field named like a built-in (for example `name` or `client`) is refused, because the built-in value is the one letters print.
- Dropdown values are checked on every save.

## 9. Settings

Settings is one long page of sections. The admin fills it once: email, backup folder, the letter templates and style, and the email notes. Only the letter templates are needed to create letters; the email parts are for when sending email comes back, except the test email, which works now.

### 9a. Email (SMTP), password and test email

```mermaid
flowchart TD
  A(["Open Settings"]):::user
  B(["Fill SMTP host, port, security (ssl, starttls, none), sender name and address, login username, BCC address and press Save settings"]):::user
  C{"Host given? Port 1 to 65535? Security known? Sender address valid? BCC valid if given?"}:::decision
  D["Saved in the database (not the password). Message: Settings saved"]:::writes
  E{"Password supplied by SECRETARY_SMTP_PASSWORD?"}:::decision
  F["Info: the password comes from the server configuration"]:::nothing
  G{"Login (username, else sender address) saved?"}:::decision
  H["Info: save the email settings first"]:::nothing
  I["Show whether a password is stored for the login"]:::step
  J(["Type the password and press Save password"]):::user
  K{"Password typed and the credential store reachable?"}:::decision
  L["Password stored in the Windows credential store. Never in a file or in backups"]:::writes
  M(["Type an address (default: the sender) and press Send test email"]):::user
  N{"Saved settings complete and a password available?"}:::decision
  O["Send a short test email with SMTP (the BCC address also gets a copy). Message: Test email sent"]:::step
  P["Nothing saved in History. Success or the error text from the server is shown"]:::nothing
  ERR["Red message"]:::error

  A --> B --> C
  C -->|"No"| ERR
  C -->|"Yes"| D
  A --> E
  E -->|"Yes"| F
  E -->|"No"| G
  G -->|"No"| H
  G -->|"Yes"| I --> J --> K
  K -->|"No"| ERR
  K -->|"Yes"| L
  A --> M --> N
  N -->|"No"| ERR
  N -->|"Yes"| O --> P
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 9b. Letter templates (one per language)

```mermaid
flowchart TD
  A(["Open Letter templates: English and Arabic boxes"]):::user
  B{"A template is uploaded for this language?"}:::decision
  C["Show Uploaded. Show the variables it uses, a warning for unknown placeholders, no body (cannot be used), no ref, and stamp switch notes. Offer Download the current template"]:::step
  D["Info: not uploaded. Needed only if a message type uses this language"]:::nothing
  E(["Choose a .docx or .html file and press Use this file"]):::user
  F{"At most 10 MB? Word file opens, or HTML saved as UTF-8?"}:::decision
  G["Write the upload to a temporary file next to the template and check its placeholders"]:::step
  H{"Placeholder syntax valid?"}:::decision
  I{"Template file can be replaced? (not open in Word)"}:::decision
  J["Replace the template. Delete the other kind (docx or html) of the same language"]:::writes
  K["Message: template saved, listing unknown placeholders if any"]:::step
  ERR["Red message. The template that already works is not touched"]:::error

  A --> B
  B -->|"Yes"| C --> E
  B -->|"No"| D --> E
  E --> F
  F -->|"No"| ERR
  F -->|"Yes"| G --> H
  H -->|"No"| ERR
  H -->|"Yes"| I
  I -->|"No"| ERR
  I -->|"Yes"| J --> K
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 9c. Letter style (per language) with preview

```mermaid
flowchart TD
  A(["Open Letter style for a language"]):::user
  B["Show the current stamp and a form: paper, four margins, font, size, line spacing, stamp image, position, offsets, width, rotation. Empty boxes keep the template's own look"]:::step
  C(["Press Preview, Save, Reset to template or Remove stamp"]):::user
  D{"A new stamp image chosen? PNG or JPG, up to 5 MB, readable, not huge"}:::decision
  E["Stamp reduced to 2000 pixels on its long side and stored as PNG"]:::step
  F{"Every value in range? margins 0 to 60 mm, size 8 to 20 pt, spacing 1.0 to 2.0, rotation within 45 degrees"}:::decision
  G{"Preview: letter template uploaded, and Word installed if it is a Word letter?"}:::decision
  H["Make a sample letter with made-up text in a temporary folder using the entered values (not saved). Show the PDF and a Word download"]:::step
  I["Nothing is saved"]:::nothing
  J{"Save: does the stamp fit on the page?"}:::decision
  K["Write the style row and then the stamp file. Commit. Message: letter style saved"]:::writes
  L["Reset to template: clear paper, margins, font, size and spacing. The stamp stays"]:::writes
  M["Remove stamp: delete the stamp image. Letters then come out as the template makes them"]:::writes
  ERR["Red message. Nothing saved"]:::error

  A --> B --> C
  C -->|"Preview or Save"| D
  D -->|"Bad image"| ERR
  D -->|"Fine or none"| E --> F
  F -->|"No"| ERR
  F -->|"Yes, Preview"| G
  G -->|"No"| ERR
  G -->|"Yes"| H --> I
  F -->|"Yes, Save"| J
  J -->|"No"| ERR
  J -->|"Yes"| K
  C -->|"Reset"| L
  C -->|"Remove stamp"| M
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 9d. Email note and backup folder

```mermaid
flowchart TD
  A(["Open Email note: one box per language"]):::user
  B(["Edit the short note (placeholders such as recipient.name, ref, project.name, project.client) and press Save"]):::user
  C{"Box empty?"}:::decision
  D["Default note restored (the entry is removed from cover_notes.json)"]:::writes
  E{"Known placeholders only? Does a sample render work?"}:::decision
  F["Note written to cover_notes.json. Message: email note saved"]:::writes
  ERR["Red message. Nothing saved"]:::error
  G(["Open Backup: type a full folder path and press Save folder"]):::user
  H{"Full path, not inside the program's data folder, can be created?"}:::decision
  I["Folder saved. Back up now and the last-backup line appear"]:::writes
  J(["Press Back up now"]):::user
  K["Backup (chart 10b). Message: Backup saved to the new folder"]:::step

  A --> B --> C
  C -->|"Yes"| D
  C -->|"No"| E
  E -->|"No"| ERR
  E -->|"Yes"| F
  G --> H
  H -->|"No"| ERR
  H -->|"Yes"| I --> J --> K
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Rules
- The email password lives only in the Windows credential store (or the `SECRETARY_SMTP_PASSWORD` environment variable on a server). It is not in the database, the Excel file or a backup.
- The test email uses the saved settings, not unsaved text in the form.
- A broken letter template never replaces a working one. The old file stays.
- Letter style applies only to letters made after it is saved. Old letters never change. Reset to template keeps the stamp; Remove stamp is separate.
- The email note default is used until a note is saved; the note is not part of the database, it is the file `cover_notes.json`, which backups include.

## 10. Start-up, upgrade and backup, restore

The program starts with `launch.bat` (or `uv run secretary`). On the first page load it brings the database up to date, keeping a copy of the old file first, and makes the daily backup if one is due. The admin runs the restore command by hand; the primary user never has to.

### 10a. Start-up and upgrade

```mermaid
flowchart TD
  A(["Double-click launch.bat, or run uv run secretary"]):::user
  B{"The uv tool found? (launch.bat only)"}:::decision
  C["Message: Secretary needs uv. Install it and run this file again"]:::error
  D{"Command is secretary restore?"}:::decision
  E["Restore (chart 10c)"]:::step
  F["Start Streamlit with the theme options. With SECRETARY_SERVER set it listens on all addresses for Docker"]:::step
  G["app.py: page settings, style, then auto_backup()"]:::step
  H["First database use: open data/secretary.db, or the folder in SECRETARY_DATA_DIR. Foreign keys on"]:::step
  I{"Database file exists with an older version number than the program?"}:::decision
  J{"Copy secretary.db.before-VERSION.bak already there?"}:::decision
  K["Copy the database to secretary.db.before-VERSION.bak first (never overwritten later)"]:::writes
  L["Run the migrations up to the newest (0015). Each of 0012 to 0015 is a single transaction, so a failure leaves the old data"]:::step
  M["New database: the tables are created. No .bak is made"]:::step
  N{"Migration error?"}:::decision
  O["The page shows the error instead of opening. The .bak copy is the good one. Restore it by hand"]:::error
  P["Navigation opens on Create a letter"]:::step

  A --> B
  B -->|"No"| C
  B -->|"Yes"| D
  D -->|"Yes"| E
  D -->|"No"| F --> G --> H --> I
  I -->|"No, new database"| M --> P
  I -->|"No, already current"| P
  I -->|"Yes"| J
  J -->|"No"| K --> L
  J -->|"Yes"| L
  L --> N
  N -->|"Yes"| O
  N -->|"No"| P
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 10b. Backup (daily automatic, or Back up now)

```mermaid
flowchart TD
  A["Every page load: auto_backup runs at most once every 10 minutes per browser session. Creating a letter re-arms it"]:::step
  B{"A backup folder is set, reachable, and the newest backup is over a day old or none exists?"}:::decision
  C["Nothing to do"]:::nothing
  M(["Press Back up now in Settings"]):::user
  D{"Folder exists? (drive connected)"}:::decision
  E["Create secretary-backup-DATE-TIME.partial. Never reuse an existing name"]:::step
  F["Copy the archive and templates folders. Files unchanged since the last backup are hard-linked, others copied"]:::step
  G["Copy cover_notes.json"]:::step
  H["Take a consistent snapshot of the database last, so every row has its files in the copy"]:::step
  I["Rename .partial to the final name. Only a finished backup has no .partial suffix"]:::writes
  J["Failure: remove the partial folder. Automatic runs stay silent and Create a letter shows the backup warning. Back up now shows the error"]:::error
  K["Create a letter shows a warning if no folder is set, the drive is missing, no backup exists, or the last is over 14 days old"]:::nothing

  A --> B
  B -->|"No"| C
  B -->|"Yes"| D
  M --> D
  D -->|"No"| J
  D -->|"Yes"| E --> F --> G --> H --> I
  F -.->|"copy error"| J
  H -.->|"error"| J
  J -.-> K
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

### 10c. Restore

```mermaid
flowchart TD
  A(["Close the program, then run: uv run secretary restore with the backup folder path"]):::user
  B["Prints that the program must be closed"]:::step
  C{"The folder contains secretary.db?"}:::decision
  D["Error: not a Secretary backup folder. Exit code 1"]:::error
  E{"The folder is not the data folder or inside it?"}:::decision
  F["Error: choose a backup folder, not the program's own data"]:::error
  G["Make before-restore-DATE-TIME inside the data folder"]:::step
  H["Move the current secretary.db, archive, templates and cover_notes.json into it (moved, not deleted)"]:::writes
  I["Copy the same items from the backup into the data folder"]:::writes
  J{"A copy or move fails? (for example the program is still open)"}:::decision
  K["Undo: remove what was copied and move the old data back. Error: the restore failed and nothing was changed"]:::error
  L["Print: restored from the folder. The data that was here before is kept in before-restore-DATE-TIME"]:::step

  A --> B --> C
  C -->|"No"| D
  C -->|"Yes"| E
  E -->|"No"| F
  E -->|"Yes"| G --> H --> I --> J
  J -->|"Yes"| K
  J -->|"No"| L
  classDef user fill:#dbeafe,stroke:#1d4ed8,color:#0f172a
  classDef step fill:#ffffff,stroke:#64748b,color:#0f172a
  classDef decision fill:#fef9c3,stroke:#ca8a04,color:#0f172a
  classDef writes fill:#bbf7d0,stroke:#15803d,color:#052e16,stroke-width:2px
  classDef nothing fill:#e5e7eb,stroke:#6b7280,color:#111827
  classDef error fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef off fill:#f3f4f6,stroke:#9ca3af,color:#6b7280,stroke-dasharray:5 5
```

Rules
- The `.bak` copy is made only when an existing database is older than the program. It is named `secretary.db.before-<newest version>.bak`, sits in the data folder, and is never overwritten, so after a failed attempt the first copy stays the good one.
- Backups contain the database, the archive (letters and uploads), the templates (letters and stamp images) and `cover_notes.json`. They do not contain the email password, the `.bak` files or the `creating.json` marker.
- Every backup is a complete copy. Unchanged files share disk space with the previous backup when the drive allows it, so deleting any one backup is safe.
- A restore keeps the replaced data in `before-restore-<time>`, so a wrong choice can be undone by hand.
- The data folder is `data` next to the program, or the folder in `SECRETARY_DATA_DIR`. The backup folder cannot be inside it.

## What changed in this series

Eight pull requests changed the app between the letter-style work and this document. Each one is a section above if you want the result.

| PR | Name | What changed for the user | Database |
|---|---|---|---|
| #22 | Authority contacts | A letter was addressed to an authority and its contacts (later superseded by #26) | Migration 0009 |
| #23 | Letter style | Settings: stamp image with position, paper, margins, font, size and line spacing per language, preview, full variable table, download of the current template | Migration 0010 |
| #24 | Project client and engineers | A project got a plain-text Client and three engineers (name and email each), available in letters | Migration 0011 |
| #25 | Remove the client system | No client records, tab, picker, Timeline or Invoices client filter. Archive path is Project / Year. Old letters keep the client name as text | Migration 0012 |
| #26 | Recipients replace authorities | An authority is now a recipient with a name and an address. Contacts are hidden (their data stays in the file). Excel reads the old Authorities sheet as Recipients. Old `authority.*` placeholders still work, `contact.*` are unknown | Migration 0013 |
| #27 | Create-a-letter rework | Three choices with the two email choices greyed out. No quick-add of projects or recipients. Preview PDF and Download softcopy (PDF and Word) | None |
| #28 | History rules | A failed letter writes nothing and frees its number. Only a created letter, a sent email or an uploaded file writes History. Files can be uploaded to a letter from Send log and Timeline | Migration 0014 (new table for uploads) |
| #31 | Recipient engineer and UAE time | A recipient has an optional engineer name (`recipient.engineer`). The project's three people are labelled project manager, designer and project surveyor. Every time shown is UAE time (stored times stay UTC). Projects and recipients can no longer be linked in the app | Migration 0015 (new recipient column) |
