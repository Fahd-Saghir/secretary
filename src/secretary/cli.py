"""Command line entry point: starts the Streamlit app."""

import os
import sys
from pathlib import Path

from streamlit.web import cli as stcli

# Passed as command line options so they apply wherever the app is started from.
THEME = {
    "base": "light",
    "primaryColor": "#1a3d7c",
    "backgroundColor": "#ffffff",
    "secondaryBackgroundColor": "#eef2f8",
    "textColor": "#1b2433",
    "baseRadius": "0.6rem",
    "sidebar.backgroundColor": "#14305f",
    "sidebar.secondaryBackgroundColor": "#1d417f",
    "sidebar.textColor": "#ffffff",
    "sidebar.primaryColor": "#ffffff",
}


def main() -> None:
    app = Path(__file__).parent / "ui" / "app.py"
    sys.argv = [
        "streamlit",
        "run",
        str(app),
        "--browser.gatherUsageStats",
        "false",
        "--client.toolbarMode",
        "minimal",  # no Deploy button or developer menu for the user
    ]
    for name, value in THEME.items():
        sys.argv += [f"--theme.{name}", value]
    if os.environ.get("SECRETARY_SERVER"):  # running on a server (Docker)
        sys.argv += [
            "--server.address",
            "0.0.0.0",
            "--server.headless",
            "true",
            "--server.port",
            os.environ.get("SECRETARY_PORT", "8501"),
        ]
    sys.exit(stcli.main())


if __name__ == "__main__":
    main()
