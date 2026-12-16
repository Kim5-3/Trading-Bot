"""Economic event calendar and event-risk windows.

Sources (no invented dates):
  1. FOMC meetings - parsed from the Federal Reserve's official calendar page. The decision is
     released at 2:00 pm US Eastern on the last day of each meeting.
  2. BLS release calendar (CPI, Employment Situation/NFP, PPI) - official iCalendar file.
     BLS often blocks automated downloads; if so, the status says so and nothing is invented.
  3. events.yaml - your own entries (e.g. CPI / NFP / PCE / GDP dates copied from official calendars).

The module never predicts an event's result; it only marks times when new signals are paused.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
UA = {"User-Agent": "Mozilla/5.0 (compatible; gold-signal-bot/1.0; +https://github.com)"}
FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
BLS_ICS = "https://www.bls.gov/schedule/news_release/bls.ics"
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                       "august", "september", "october", "november", "december"], 1)}
BLS_KEYWORDS = {"consumer price index": ("CPI (US inflation)", "high"),
                "employment situation": ("Nonfarm Payrolls / jobs report", "high"),
                "producer price index": ("PPI (US producer prices)", "medium"),
                "job openings": ("JOLTS job openings", "medium")}


@dataclass
class Event:
    time: str      # UTC ISO
    name: str
    impact: str    # high / medium / low
    source: str

    @property
    def dt(self) -> datetime:
        return datetime.fromisoformat(self.time)


def _fetch(url: str) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", errors="replace")


def parse_fomc(html: str) -> list[Event]:
    events = []
    for block in re.split(r"(?=<h4><a[^>]*>\d{4} FOMC Meetings)", html):
        ym = re.match(r"<h4><a[^>]*>(\d{4}) FOMC Meetings", block)
        if not ym:
            continue
        year = int(ym.group(1))
        for month_txt, date_txt in re.findall(
                r'fomc-meeting__month[^"]*"><strong>([^<]+)</strong></div>\s*<div class="fomc-meeting__date[^"]*">([^<]+)</div>',
                block):
            if "notation" in date_txt.lower() or "unscheduled" in date_txt.lower():
                continue
            days = re.findall(r"\d+", date_txt)
            if not days:
                continue
            month_name = month_txt.split("/")[-1].strip().lower()  # "Apr/May" -> May (last day)
            month = MONTHS.get(month_name) or next((v for k, v in MONTHS.items() if k.startswith(month_name[:3])), None)
            if not month:
                continue
            local = datetime(year, month, int(days[-1]), 14, 0, tzinfo=ET)
            events.append(Event(local.astimezone(timezone.utc).isoformat(), "FOMC rate decision", "high",
                                "federalreserve.gov"))
    return events


def parse_bls_ics(text: str) -> list[Event]:
    events = []
    for ev in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, flags=re.S):
        summary = re.search(r"SUMMARY[^:]*:(.+)", ev)
        start = re.search(r"DTSTART([^:]*):(\d{8}T\d{4,6}Z?)", ev)
        if not summary or not start:
            continue
        name_l = summary.group(1).strip().lower()
        match = next((v for k, v in BLS_KEYWORDS.items() if k in name_l), None)
        if not match:
            continue
        raw = start.group(2)
        dt = datetime.strptime(raw[:15].rstrip("Z"), "%Y%m%dT%H%M%S" if len(raw.rstrip("Z")) == 15 else "%Y%m%dT%H%M")
        dt = dt.replace(tzinfo=timezone.utc) if raw.endswith("Z") else dt.replace(tzinfo=ET)
        events.append(Event(dt.astimezone(timezone.utc).isoformat(), match[0], match[1], "bls.gov"))
    return events


def load_manual(path: Path) -> list[Event]:
    if not path.exists():
        return []
    items = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    out = []
    for it in items:
        t = datetime.fromisoformat(str(it["time"]))
        t = t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)
        out.append(Event(t.isoformat(), str(it["name"]), str(it.get("impact", "high")).lower(), "events.yaml"))
    return out


def refresh(cache_path: Path, manual_path: Path, now: datetime, max_age_hours: float = 12) -> tuple[list[Event], list[str]]:
    """Return (events, status messages). Re-downloads official calendars at most every max_age_hours."""
    status: list[str] = []
    cache = {}
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            cache = {}
    fetched_at = datetime.fromisoformat(cache["fetched_at"]) if cache.get("fetched_at") else None
    official = [Event(**e) for e in cache.get("events", [])]
    if fetched_at is None or now - fetched_at > timedelta(hours=max_age_hours):
        new: list[Event] = []
        try:
            fomc = parse_fomc(_fetch(FED_URL))
            new += fomc
            status.append(f"FOMC: {len(fomc)} meetings from federalreserve.gov")
        except Exception as exc:
            status.append(f"FOMC calendar unavailable ({type(exc).__name__}); using cached dates")
            new += [e for e in official if e.source == "federalreserve.gov"]
        try:
            bls = parse_bls_ics(_fetch(BLS_ICS))
            new += bls
            status.append(f"BLS: {len(bls)} CPI/jobs/PPI releases from bls.gov")
        except Exception as exc:
            status.append(f"BLS calendar blocked/unavailable ({exc}); add CPI/NFP dates to events.yaml")
            new += [e for e in official if e.source == "bls.gov"]
        official = new
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps({"fetched_at": now.isoformat(), "status": status,
                                          "events": [asdict(e) for e in official]}, indent=1), encoding="utf-8")
    else:
        status = cache.get("status", [])
    events = sorted({(e.time, e.name): e for e in official + load_manual(manual_path)}.values(), key=lambda e: e.time)
    return events, status


@dataclass
class EventRisk:
    blocking: Event | None          # a high-impact event inside the no-trade window
    upcoming: list[Event]           # high/medium events in the next 7 days
    warning: Event | None           # next high-impact event within the warning window


def event_risk(events: list[Event], now: datetime, before_min: int, after_min: int, warn_min: int) -> EventRisk:
    blocking = warning = None
    upcoming = []
    for e in events:
        dt = e.dt
        if e.impact == "high" and dt - timedelta(minutes=before_min) <= now <= dt + timedelta(minutes=after_min):
            blocking = blocking or e
        if now <= dt <= now + timedelta(days=7) and e.impact in ("high", "medium"):
            upcoming.append(e)
        if e.impact == "high" and now <= dt <= now + timedelta(minutes=warn_min) and warning is None:
            warning = e
    return EventRisk(blocking, upcoming, warning)


# ---------------------------------------------------------------- calendar coverage
# Kinds of news the bot must know about, how to recognise them, and where the official dates are.
CATEGORIES = {
    "FOMC": ("Fed rate decision", ("fomc",), "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"),
    "CPI": ("CPI inflation", ("cpi", "consumer price"), "https://www.bls.gov/schedule/news_release/cpi.htm"),
    "Jobs": ("Jobs report (NFP)", ("nonfarm", "jobs report", "employment situation"),
             "https://www.bls.gov/schedule/news_release/empsit.htm"),
    "PPI": ("PPI producer prices", ("ppi", "producer price"), "https://www.bls.gov/schedule/news_release/ppi.htm"),
    "PCE": ("PCE inflation", ("pce", "personal income"), "https://www.bea.gov/news/schedule"),
}
COVERAGE_WARN_DAYS = 30


def category_of(name: str) -> str | None:
    n = name.lower()
    return next((c for c, (_, keys, _) in CATEGORIES.items() if any(k in n for k in keys)), None)


def coverage(events: list[Event], now: datetime, warn_days: int = COVERAGE_WARN_DAYS) -> list[dict]:
    """For each required kind of news: the last known date and the days until the list runs out.
    state: ok / warn (runs out within warn_days) / fail (no future date at all)."""
    out = []
    for cat, (label, _, url) in CATEGORIES.items():
        mine = [e for e in events if category_of(e.name) == cat]
        last = max(mine, key=lambda e: e.time) if mine else None
        days = (last.dt - now).total_seconds() / 86400 if last else None
        state = "fail" if days is None or days < 0 else "warn" if days < warn_days else "ok"
        out.append({"category": cat, "label": label, "last": last.time if last else None,
                    "source": last.source if last else None, "days_left": None if days is None else int(days),
                    "state": state, "official": url})
    return out
