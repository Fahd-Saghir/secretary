"""Command line entry point: starts the Streamlit app."""

import sys
from pathlib import Path

from streamlit.web import cli as stcli


def main() -> None:
    app = Path(__file__).parent / "ui" / "app.py"
    sys.argv = ["streamlit", "run", str(app), "--browser.gatherUsageStats", "false"]
    sys.exit(stcli.main())


if __name__ == "__main__":
    main()
