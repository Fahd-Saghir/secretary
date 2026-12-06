"""Command line entry point: starts the Streamlit app."""

import os
import sys
from pathlib import Path

from streamlit.web import cli as stcli


def main() -> None:
    app = Path(__file__).parent / "ui" / "app.py"
    sys.argv = ["streamlit", "run", str(app), "--browser.gatherUsageStats", "false"]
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
