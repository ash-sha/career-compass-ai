"""Serve an explicitly labelled saved-fixture watchlist with no live employer requests."""

import argparse
from pathlib import Path

import uvicorn

from career_watchlist.fetch import CollectionFailure, Page
from local_app.api import create_app

FIXTURES = Path(__file__).with_name("fixtures") / "watchlist"
CARDS = "https://careers.example.org/research"
TABLE = "https://careers.example.org/university"
UNSUPPORTED = "https://careers.example.org/js-portal"
FAILED = "https://careers.example.org/unavailable"
PAGED = "https://careers.example.org/paged"
PAGES = {CARDS: "cards.html", TABLE: "table.html", UNSUPPORTED: "unsupported.html",
         PAGED: "paged.html", PAGED + "?page=2": "paged-next.html", PAGED + "/details/1": "paged-detail.html"}


def fixture_fetch(url):
    """Read only known saved fixtures and use special-use example.org for display links."""
    if url not in PAGES:
        raise CollectionFailure("No saved fixture is available for this URL.")
    return Page(url, 200, "text/html", (FIXTURES / PAGES[url]).read_text())


def main():
    """Run a disposable fixture server on a separate loopback port."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=Path)
    parser.add_argument("--port", default=8771, type=int)
    args = parser.parse_args()
    app = create_app(profiles=args.workspace / "profiles.sqlite3", model_enabled=False, demo_at="2027-01-02T10:00:00+05:30",
                     watchlist_path=args.workspace / "watchlist.sqlite3",
                     watchlist_fetch=fixture_fetch, watchlist_fixture=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
