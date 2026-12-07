"""Local preview: runs the bot every `poll_seconds` and serves the iPhone app at http://127.0.0.1:8000

    python -m goldbot              # uses data_source from config.yaml
    python -m goldbot --demo       # synthetic prices, no API key needed
"""
from __future__ import annotations

import argparse
import functools
import http.server
import logging
import sys
import threading
from pathlib import Path

from .config import ROOT, load_env, load_settings, secret
from .datasource import build_backup, build_source
from .db import Database
from .engine import Engine, MemoryLog
from .notifier import Notifier
from .site import build_site


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="use synthetic demo prices")
    ap.add_argument("--site", default=str(ROOT / "site"))
    ap.add_argument("--port", type=int, help="override port from config.yaml")
    args = ap.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # emoji in logs on Windows
    memlog = MemoryLog()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout), memlog,
                                  logging.FileHandler(ROOT / "goldbot.log", encoding="utf-8")])
    load_env()
    settings = load_settings()
    if args.demo:
        settings.data_source = "demo"
        logging.warning("DEMO DATA: prices are synthetic, not the real market.")
    if args.port:
        settings.port = args.port
    site = Path(args.site)
    build_site(site)
    db = Database(site / "data" / "goldbot.db")
    engine = Engine(settings, build_source(settings, secret), db,
                    Notifier(secret("TELEGRAM_BOT_TOKEN"), secret("TELEGRAM_CHAT_ID")),
                    site_dir=site, events_file=ROOT / "events.yaml", memlog=memlog,
                    backup_source=build_backup(settings, secret))

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
    server = http.server.ThreadingHTTPServer((settings.host, settings.port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    logging.info("App preview: http://%s:%s  (Ctrl+C to stop)", settings.host, settings.port)
    stop = threading.Event()
    try:
        while not stop.is_set():
            try:
                engine.run_once()
            except Exception:
                logging.exception("Run failed")
            stop.wait(settings.poll_seconds)
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
