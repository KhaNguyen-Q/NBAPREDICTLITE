"""Latest News snapshot: fetched by the pipeline, published to R2, served by GET /news."""

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from scripts import fetch_news, r2_sync, update_pipeline
from scripts.artifact_manifest import DATA_FILES

NOW = datetime(2026, 12, 26, 23, 0, tzinfo=timezone.utc)

ESPN_XML = """<?xml version="1.0"?>
<rss><channel>
<item><title>Celtics run win streak to 11 over Heat</title>
<link>https://www.espn.com/nba/story/_/id/1/celtics-heat</link>
<pubDate>Sat, 26 Dec 2026 14:40:24 EST</pubDate></item>
<item><title>NBA awards watch: MVP odds</title>
<link>https://www.espn.com/espn/betting/story/_/id/2/awards</link>
<pubDate>Sat, 26 Dec 2026 14:40:54 EST</pubDate></item>
<item><title>Wemby silences MSG in clutch</title>
<link>https://www.espn.com/nba/story/_/id/3/wemby</link>
<pubDate>Sat, 26 Dec 2026 16:15:34 EST</pubDate></item>
<item><title>Old story from last week</title>
<link>https://www.espn.com/nba/story/_/id/4/old</link>
<pubDate>Fri, 11 Dec 2026 10:00:00 EST</pubDate></item>
<item><title>No date story</title>
<link>https://www.espn.com/nba/story/_/id/5/nodate</link></item>
</channel></rss>"""

GOOGLE_XML = """<?xml version="1.0"?>
<rss><channel>
<item><title>Knicks' Towns surprised by timing of extension - ESPN</title>
<link>https://news.google.com/rss/articles/abc</link>
<source url="https://espn.com">ESPN</source>
<pubDate>Fri, 25 Dec 2026 23:53:00 GMT</pubDate></item>
<item><title>Illinois basketball: ranking remaining games - Yahoo Sports</title>
<link>https://news.google.com/rss/articles/def</link>
<source url="https://sports.yahoo.com">Yahoo Sports</source>
<pubDate>Fri, 25 Dec 2026 12:03:59 GMT</pubDate></item>
</channel></rss>"""


def _downloader(mapping):
    def download(url):
        value = mapping.get(url)
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise RuntimeError(f"unexpected url {url}")
        return value
    return download


def test_espn_feed_builds_dated_article_snapshot(tmp_path):
    out = tmp_path / "news_latest.json"
    result = fetch_news.refresh_news(
        str(out), now=NOW, download=_downloader({fetch_news.ESPN_RSS_URL: ESPN_XML})
    )
    assert result["status"] == "updated" and result["source"] == "espn"
    snap = json.loads(out.read_text())
    titles = [i["title"] for i in snap["items"]]
    assert titles == ["Wemby silences MSG in clutch", "Celtics run win streak to 11 over Heat"]
    assert all(i["url"].startswith("https://www.espn.com/nba/story/") for i in snap["items"])
    assert snap["items"][0]["published_at_utc"] == "2026-12-26T21:15:34Z"
    assert snap["items"][1]["team_abbr"] in {"BOS", "MIA"}
    assert snap["generated_at_utc"] == "2026-12-26T23:00:00Z"


def test_falls_back_to_google_news_and_filters_non_nba(tmp_path):
    out = tmp_path / "news_latest.json"
    result = fetch_news.refresh_news(
        str(out),
        now=NOW,
        download=_downloader({
            fetch_news.ESPN_RSS_URL: RuntimeError("espn down"),
            fetch_news.GOOGLE_RSS_URL: GOOGLE_XML,
        }),
    )
    assert result["status"] == "updated" and result["source"] == "google_news"
    snap = json.loads(out.read_text())
    assert [i["title"] for i in snap["items"]] == ["Knicks' Towns surprised by timing of extension"]
    assert snap["items"][0]["source"] == "ESPN"


def test_failed_fetch_keeps_previous_snapshot(tmp_path):
    out = tmp_path / "news_latest.json"
    previous = {"generated_at_utc": "2026-12-26T10:00:00Z", "source": "espn",
                "items": [{"id": "news-1", "title": "Earlier", "url": "https://www.espn.com/nba/story/_/id/9/x"}]}
    out.write_text(json.dumps(previous))
    boom = RuntimeError("offline")
    result = fetch_news.refresh_news(
        str(out), now=NOW,
        download=_downloader({fetch_news.ESPN_RSS_URL: boom, fetch_news.GOOGLE_RSS_URL: boom}),
    )
    assert result["status"] == "retained_previous"
    assert json.loads(out.read_text()) == previous


def test_failed_fetch_without_previous_writes_nothing(tmp_path):
    out = tmp_path / "news_latest.json"
    boom = RuntimeError("offline")
    result = fetch_news.refresh_news(
        str(out), now=NOW,
        download=_downloader({fetch_news.ESPN_RSS_URL: boom, fetch_news.GOOGLE_RSS_URL: "<rss/>"}),
    )
    assert result["status"] == "unavailable"
    assert not out.exists()


@pytest.mark.parametrize("profile", ["fast", "full"])
def test_pipeline_profiles_refresh_news(profile):
    steps = [name for name, _ in update_pipeline._pipeline_steps_for_profile(profile, fast_ingest=False)]
    assert "fetch_news" in steps


def test_news_snapshot_is_part_of_data_channel():
    assert "data/raw/news_latest.json" in DATA_FILES


class _FakeClient:
    def __init__(self):
        self.puts = []

    def put_object(self, **kwargs):
        self.puts.append(kwargs)


def test_publish_public_news_writes_public_key(tmp_path, monkeypatch):
    monkeypatch.setattr(r2_sync, "get_bucket", lambda: "bucket")
    path = tmp_path / "data" / "raw"
    path.mkdir(parents=True)
    (path / "news_latest.json").write_text(json.dumps({
        "generated_at_utc": "2026-12-26T23:00:00Z", "source": "espn",
        "items": [{"id": "news-1", "title": "Headline", "url": "https://www.espn.com/nba/story/_/id/1/x"}],
    }))
    client = _FakeClient()
    snap = r2_sync.publish_public_news(tmp_path, client=client)
    assert snap and client.puts[0]["Key"] == "public/news.json"
    assert json.loads(client.puts[0]["Body"])["items"][0]["title"] == "Headline"


def test_publish_public_news_leaves_previous_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(r2_sync, "get_bucket", lambda: "bucket")
    client = _FakeClient()
    assert r2_sync.publish_public_news(tmp_path, client=client) is None
    assert client.puts == []


def test_news_endpoint_returns_snapshot(api, tmp_path, monkeypatch):
    path = tmp_path / "news_latest.json"
    path.write_text(json.dumps({
        "generated_at_utc": "2026-12-26T23:00:00Z", "source": "espn",
        "items": [
            {"id": "news-1", "title": "Headline", "url": "https://www.espn.com/nba/story/_/id/1/x",
             "source": "ESPN", "published_at_utc": "2026-12-26T21:15:34Z", "team_abbr": "BOS"},
            {"id": "news-2", "title": "Bad link", "url": "javascript:alert(1)"},
        ],
    }))
    monkeypatch.setattr(api, "NEWS_SNAPSHOT_PATH", str(path))
    resp = TestClient(api.app).get("/news")
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert [i["title"] for i in body["items"]] == ["Headline"]
    assert body["generated_at_utc"] == "2026-12-26T23:00:00Z"
    assert "max-age=300" in resp.headers.get("cache-control", "")


def test_news_endpoint_without_snapshot_is_empty_not_sample(api, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "NEWS_SNAPSHOT_PATH", str(tmp_path / "missing.json"))
    body = TestClient(api.app).get("/news").json()
    assert body == {"generated_at_utc": None, "source": None, "items": [], "available": False}
