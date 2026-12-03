# Secretary

A local Windows tool that sends templated business emails (NOC, payment request, invoice, ...) for a subcontractor. Pick a client and project, fill a few fields, preview, send. It generates the branded Word/PDF document, emails it over SMTP, archives a copy, and tracks invoices.

Full requirements: [docs/PRD.md](docs/PRD.md).

## Status
Early development. Milestone M0 (project setup) done.

## Requirements
- Windows with Microsoft Word installed (used for PDF conversion)
- [uv](https://docs.astral.sh/uv/)

## Run
```powershell
uv sync
uv run secretary
```
Or double-click `launch.bat`. The app opens in your browser.

## Develop
```powershell
uv run pytest
uv run ruff check .
uv run ruff format .
```

## Data and privacy
All data stays local. The database, archive, backups and real templates are git-ignored and must never be committed. Only fake sample templates belong in `examples/`.
