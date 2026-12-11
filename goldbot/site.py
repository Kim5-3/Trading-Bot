"""Builds the static iPhone web app folder (web/ files + data/ written by the engine)."""
from __future__ import annotations

import shutil
from pathlib import Path

from .config import ROOT

WEB = ROOT / "web"


def build_site(site_dir: Path) -> None:
    site_dir.mkdir(parents=True, exist_ok=True)
    for f in WEB.iterdir():
        if f.is_file():
            shutil.copy2(f, site_dir / f.name)
    (site_dir / ".nojekyll").write_text("", encoding="utf-8")  # serve files as-is on GitHub Pages
    (site_dir / ".gitattributes").write_text("*.db binary\n*.enc binary\n", encoding="utf-8")  # never touch DB bytes
