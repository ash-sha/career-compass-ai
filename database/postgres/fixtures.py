"""Build fictional private snapshots from a protected local checkpoint for parity tests."""

import argparse
import json
import sqlite3
from pathlib import Path

from career_watchlist import store
from local_app.workspace import workspace
from personalisation.profiles import TABLES, validate_profile
from .migrate import FICTIONAL_ACCOUNTS, read_snapshot


def build(checkpoint, destination):
    """Preserve collected content but replace personal records with explicit fixtures."""
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)
    profiles = destination / "profiles.sqlite3"
    career = destination / "career.sqlite3"
    accounts = list(FICTIONAL_ACCOUNTS)
    with read_snapshot(checkpoint / "data/career_watchlist.sqlite3") as source, sqlite3.connect(career) as target:
        source.backup(target)
    with store.connect(career) as db:
        db.execute("DELETE FROM watchlists")
        db.execute("DELETE FROM career_embeddings WHERE kind='watchlist'")
        org = db.execute("SELECT id FROM organisations WHERE name='Alan Turing Institute'").fetchone()[0]
        for number, owner in enumerate(accounts, 1):
            key = db.execute("INSERT INTO watchlists(owner,name,name_key,preferences) VALUES(?,?,?,?)",
                             (owner, f"Fictional {number}", f"fictional {number}",
                              json.dumps({"titles": ["Partner Scientist"]}))).lastrowid
            db.execute("INSERT INTO watchlist_subscriptions VALUES(?,?)", (key, org))
            db.execute("""INSERT INTO career_notifications(watchlist_id,event_key,kind,created,payload)
                          VALUES(?,?,?,?,?)""", (key, f"example:{number}", "example", "2026-12-10T12:00:00Z",
                                                 json.dumps({"message": f"Fictional notice {number}"})))
    with workspace(profiles) as db:
        for number, owner in enumerate(accounts, 1):
            profile = validate_profile({"display_name": f"Fictional graduate {number}", "date_of_birth": f"200{number}-01-01",
                                        "state": "Tamil Nadu"})
            basic = {key: value for key, value in profile.items() if key not in {*TABLES, "preferences"}}
            db.execute("INSERT INTO user_profiles VALUES (?,?)", (owner, json.dumps(basic)))
            db.execute("INSERT INTO user_preferences VALUES (?,?)", (owner, json.dumps(profile["preferences"])))
            db.execute("INSERT INTO local_tracker VALUES (?,?,?,?,?)",
                       (owner, '["tnpsc_14_2026","3270"]', "saved", f"Private fictional note {number}", None))
            db.execute("INSERT INTO local_alerts(id,profile_id,event_key,payload,created) VALUES (?,?,?,?,?)",
                       (f"fictional-{number}", owner, "example", json.dumps({"message": f"Fictional government notice {number}"}),
                        "2026-12-10T12:00:00Z"))
    return profiles, career


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    for artifact in build(args.checkpoint, args.destination):
        print(artifact)
