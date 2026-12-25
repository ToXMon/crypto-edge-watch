"""Collect public market-research leads. No scoring, orders, or credentials."""
import argparse
import json
import sqlite3
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "briefs" / "periodic-edge" / "social-leads.sqlite3"
SOURCES = (
    ("aave-governance", "stablecoin-lending", "rss", "https://governance.aave.com/latest.rss"),
    ("uniswap-governance", "dex-liquidity", "rss", "https://gov.uniswap.org/latest.rss"),
    ("aave-releases", "stablecoin-lending", "github", "https://api.github.com/repos/aave/aave-v3-core/releases?per_page=10"),
    ("uniswap-releases", "dex-liquidity", "github", "https://api.github.com/repos/Uniswap/v4-core/releases?per_page=10"),
)
LIMIT = 1_000_000


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def parse(kind, body):
    if kind == "rss":
        if b"<!doctype" in body.lower():
            raise ValueError("DTD not accepted")
        root = ET.fromstring(body)
        channel = root.find("channel")
        if root.tag != "rss" or channel is None:
            raise ValueError("not an RSS channel")
        entries = (
            (item.findtext("guid") or item.findtext("link"), item.findtext("title"),
             item.findtext("link"), item.findtext("pubDate"))
            for item in channel.findall("item")[:20]
        )
    else:
        data = json.loads(body)
        if not isinstance(data, list):
            raise ValueError("not a release list")
        entries = (
            (str(item["id"]), item.get("name") or item.get("tag_name"),
             item.get("html_url"), item.get("published_at"))
            for item in data[:20]
        )
    rows = list(entries)
    if any(not all(isinstance(value, str) and value.strip() for value in row) for row in rows):
        raise ValueError("missing item identity, title, URL or date")
    return rows


def collect(path, opener):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    outcomes = []
    from contextlib import closing

    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS leads (
            source TEXT, item_id TEXT, lane TEXT, title TEXT, url TEXT,
            published TEXT, first_seen TEXT, PRIMARY KEY(source, item_id))""")
        db.execute("""CREATE TABLE IF NOT EXISTS coverage (
            observed_at TEXT, source TEXT, status TEXT, fetched INTEGER, added INTEGER)""")
        for source, lane, kind, url in SOURCES:
            status, fetched, added = "ok", None, None
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "ToolkitPublicResearch/1.0"})
                with opener.open(request, timeout=6) as response:
                    body = response.read(LIMIT + 1)
                if len(body) > LIMIT:
                    raise ValueError("response too large")
                rows = parse(kind, body)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, ET.ParseError) as exc:
                code = getattr(exc, "code", None)
                status = f"http-{code}" if code is not None else type(exc).__name__
            else:
                fetched, added = len(rows), 0
                for item_id, title, link, published in rows:
                    result = db.execute("INSERT OR IGNORE INTO leads VALUES (?, ?, ?, ?, ?, ?, ?)",
                                        (source, item_id, lane, title, link, published, now))
                    added += result.rowcount
            db.execute("INSERT INTO coverage VALUES (?, ?, ?, ?, ?)", (now, source, status, fetched, added))
            outcomes.append(dict(source=source, status=status, fetched=fetched, added=added))
    return outcomes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DB, help="local SQLite path")
    args = parser.parse_args()
    results = collect(args.db, urllib.request.build_opener(NoRedirect()))
    print(json.dumps(results))
    return 0 if any(result["status"] == "ok" for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
