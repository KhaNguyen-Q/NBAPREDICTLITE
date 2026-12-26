"""Fetch NBA headlines and write the news snapshot the site shows in "Latest News".

Runs inside scripts/update_pipeline.py, which the Data refresh workflow runs every 3 hours.
The snapshot (data/raw/news_latest.json) is published with the R2 data release, and
scripts/r2_sync.py publish-public copies it to public/news.json for public-data-worker.

Sources, in order:
  1. ESPN NBA RSS (direct links to espn.com articles, real publish dates)
  2. Google News basketball topic RSS (links go through news.google.com to the article)

If every source fails, the previous snapshot is kept unchanged, so the site keeps showing
the last good headlines with their real "updated" time instead of claiming a refresh.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Callable, Optional
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

import requests

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

NEWS_SNAPSHOT_PATH = os.path.join("data", "raw", "news_latest.json")
NEWS_TIMEOUT_SECONDS = float(os.environ.get("NEWS_TIMEOUT_SECONDS", "12"))
NEWS_MAX_ITEMS = int(os.environ.get("NEWS_MAX_ITEMS", "8"))
NEWS_MAX_AGE_DAYS = float(os.environ.get("NEWS_SNAPSHOT_MAX_AGE_DAYS", "5"))
USER_AGENT = "Mozilla/5.0 (compatible; CourtOracle/1.0; +https://github.com/KhaNguyen-Q/NBAPREDICTLITE)"

ESPN_RSS_URL = os.environ.get("NEWS_ESPN_RSS_URL", "https://www.espn.com/espn/rss/nba/news")
GOOGLE_RSS_URL = os.environ.get(
    "NEWS_GOOGLE_RSS_URL",
    "https://news.google.com/rss/headlines/section/topic/BASKETBALL?hl=en-US&gl=US&ceid=US:en",
)

# Google's basketball topic mixes in college, WNBA and betting pages; keep NBA stories only.
_NON_NBA = re.compile(
    r"\b(wnba|ncaa|college|illinois|illini|tar heels|recruit\w*|betting|player props?|prediction, pick|odds for)\b",
    re.IGNORECASE,
)


def _parse_pub(text: Optional[str]) -> Optional[datetime]:
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text.strip())
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _clean(text: Optional[str]) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _valid_url(url: str) -> bool:
    try:
        parts = urlparse(url)
    except ValueError:
        return False
    return parts.scheme in {"http", "https"} and bool(parts.netloc)


def _team_abbr_for(title: str) -> Optional[str]:
    """Best-effort team tag for the card avatar, from team nicknames/cities in the title."""
    try:
        from scripts.team_utils import load_nba_teams

        teams = load_nba_teams()
    except Exception:
        return None
    lowered = f" {title.lower()} "
    best = None
    for team in teams:
        name = str(team.get("name") or "")
        nickname = name.split()[-1] if name else ""
        for needle in (name, nickname):
            needle = needle.lower()
            if needle and re.search(rf"\b{re.escape(needle)}\b", lowered):
                pos = lowered.find(needle)
                if best is None or pos < best[0]:
                    best = (pos, str(team.get("abbreviation")))
                break
    return best[1] if best else None


def parse_rss(xml_text: str, source_name: str, strip_source_suffix: bool = False) -> list[dict]:
    root = ET.fromstring(xml_text)
    items = []
    for item in root.findall(".//item"):
        title = _clean(item.findtext("title"))
        link = (item.findtext("link") or "").strip()
        published = _parse_pub(item.findtext("pubDate"))
        source = _clean(item.findtext("source")) or source_name
        if strip_source_suffix and source and title.endswith(f" - {source}"):
            title = title[: -len(f" - {source}")].strip()
        if not title or not _valid_url(link) or published is None:
            continue
        items.append({
            "title": title,
            "url": link,
            "source": source,
            "published_at_utc": published.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "_published": published,
        })
    return items


def _download(url: str) -> str:
    resp = requests.get(url, timeout=NEWS_TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    return resp.text


def _select(items: list[dict], now: datetime, nba_only: bool) -> list[dict]:
    cutoff = now - timedelta(days=NEWS_MAX_AGE_DAYS)
    seen_titles: set[str] = set()
    seen_urls: set[str] = set()
    kept = []
    for item in sorted(items, key=lambda i: i["_published"], reverse=True):
        if item["_published"] < cutoff or item["_published"] > now + timedelta(hours=6):
            continue
        if nba_only and _NON_NBA.search(item["title"]):
            continue
        if "/betting/" in item["url"]:
            continue
        key = item["title"].lower()
        if key in seen_titles or item["url"] in seen_urls:
            continue
        seen_titles.add(key)
        seen_urls.add(item["url"])
        kept.append(item)
        if len(kept) >= NEWS_MAX_ITEMS:
            break
    out = []
    for idx, item in enumerate(kept):
        clean = {k: v for k, v in item.items() if k != "_published"}
        clean["id"] = f"news-{idx + 1}"
        clean["team_abbr"] = _team_abbr_for(clean["title"])
        out.append(clean)
    return out


def build_snapshot(now: Optional[datetime] = None, download: Callable[[str], str] = _download) -> tuple[Optional[dict], list[str]]:
    """Return (snapshot, errors). snapshot is None when no source produced usable items."""
    now = now or datetime.now(timezone.utc)
    errors: list[str] = []
    sources = [
        ("espn", ESPN_RSS_URL, "ESPN", False, False),
        ("google_news", GOOGLE_RSS_URL, "Google News", True, True),
    ]
    for key, url, label, strip_suffix, nba_only in sources:
        try:
            parsed = parse_rss(download(url), label, strip_source_suffix=strip_suffix)
            items = _select(parsed, now, nba_only=nba_only)
        except Exception as exc:  # network, HTTP, XML
            errors.append(f"{key}: {exc}")
            continue
        if not items:
            errors.append(f"{key}: no recent items")
            continue
        return {
            "generated_at_utc": now.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "source": key,
            "items": items,
        }, errors
    return None, errors


def _read_existing(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) and data.get("items") else None
    except Exception:
        return None


def _write_atomic(path: str, payload: dict) -> None:
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".news_", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def refresh_news(path: str = NEWS_SNAPSHOT_PATH, now: Optional[datetime] = None,
                 download: Callable[[str], str] = _download) -> dict:
    snapshot, errors = build_snapshot(now=now, download=download)
    if snapshot is not None:
        _write_atomic(path, snapshot)
        print(f"News snapshot: {len(snapshot['items'])} headlines from {snapshot['source']} -> {path}")
        return {"status": "updated", "items": len(snapshot["items"]), "source": snapshot["source"], "errors": errors}
    existing = _read_existing(path)
    for err in errors:
        print(f"Warning: news fetch failed: {err}")
    if existing:
        print(f"News snapshot unchanged; keeping previous {path} from {existing.get('generated_at_utc')}")
        return {"status": "retained_previous", "items": len(existing["items"]), "errors": errors}
    print("News snapshot unavailable and no previous snapshot to keep.")
    return {"status": "unavailable", "items": 0, "errors": errors}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", default=NEWS_SNAPSHOT_PATH)
    args = parser.parse_args(argv)
    result = refresh_news(args.output)
    # News is best-effort: never fail the data refresh because a news feed is down.
    return 0 if result["status"] != "unavailable" else 0


if __name__ == "__main__":
    raise SystemExit(main())
