"""The brand theme lives in two places; keep them identical."""

import tomllib
from pathlib import Path

from secretary.cli import THEME

CONFIG = Path(__file__).parent.parent / ".streamlit" / "config.toml"


def test_config_toml_matches_cli_theme():
    theme = tomllib.loads(CONFIG.read_text(encoding="utf-8"))["theme"]
    flat = {k: v for k, v in theme.items() if k != "sidebar"}
    flat.update({f"sidebar.{k}": v for k, v in theme["sidebar"].items()})
    assert flat == THEME
