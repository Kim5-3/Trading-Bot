"""One cloud run (GitHub Actions):  python -m goldbot.cloud --site site

Reads secrets from environment variables (GitHub repository secrets):
  TWELVEDATA_API_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, SITE_URL (optional link in alerts)
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .config import ROOT, load_env, load_settings, secret
from .datasource import build_backup, build_source
from .db import Database
from .engine import Engine, MemoryLog
from .notifier import Notifier
from .site import build_site


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--site", default="site", help="output folder for the iPhone app")
    p.add_argument("--no-backups", action="store_true", help="skip daily DB copies (git history is the backup)")
    args = p.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # emoji in logs on Windows
    memlog = MemoryLog()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout), memlog])
    load_env()
    settings = load_settings()
    site = Path(args.site)
    build_site(site)
    db = Database(site / "data" / "goldbot.db")
    engine = Engine(settings, build_source(settings, secret), db,
                    Notifier(secret("TELEGRAM_BOT_TOKEN"), secret("TELEGRAM_CHAT_ID")),
                    site_dir=site, events_file=ROOT / "events.yaml", site_url=secret("SITE_URL"),
                    memlog=memlog, backups=not args.no_backups, backup_source=build_backup(settings, secret))
    status = engine.run_once()
    for tf, t in status.get("timeframes", {}).items():
        a = t.get("analysis") or {}
        logging.info("%s: %s (score %s, %s)", tf, t.get("final_action"), a.get("score"), t.get("final_reason") or "")
    logging.info("Market: %s | errors: %s", status["market"]["message"], status["errors"] or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
