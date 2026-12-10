"""Manage local profiles and run eligibility and recommendation queries from the CLI."""

import argparse
import json
import sqlite3
from pathlib import Path

from database.query_recruitment import DEFAULT_DATABASE
from .opportunities import evaluate_job_eligibility, get_job_details
from .profiles import DEFAULT_PROFILES, delete_profile, get_user_profile, save_profile
from .recommendations import frontend_matches, get_personalised_recommendations, get_upcoming_deadlines, opportunity_card


def main():
    """Print JSON for local commands. Profiles are private and identified by their local ID."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", type=Path, default=DEFAULT_PROFILES)
    parser.add_argument("--recruitment", type=Path, default=DEFAULT_DATABASE)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("create").add_argument("profile", type=Path)
    update = commands.add_parser("update")
    update.add_argument("user_id")
    update.add_argument("profile", type=Path)
    commands.add_parser("get").add_argument("user_id")
    commands.add_parser("delete").add_argument("user_id")
    for name in ("recommend", "evaluate", "deadlines"):
        action = commands.add_parser(name)
        if name != "deadlines":
            action.add_argument("user_id")
        action.add_argument("--at")
        action.add_argument("--known-at")
        if name == "recommend":
            action.add_argument("--frontend", action="store_true")
        if name == "evaluate":
            action.add_argument("job_id")
    args = parser.parse_args()
    try:
        if args.command in {"create", "update"}:
            profile = save_profile(json.loads(args.profile.read_text()), user_id=getattr(args, "user_id", None),
                                   path=args.profiles)
            output = {"user_id": profile["user_id"]}
        elif args.command == "get":
            output = get_user_profile(args.user_id, path=args.profiles)
        elif args.command == "delete":
            output = {"deleted": delete_profile(args.user_id, path=args.profiles)}
        elif args.command == "deadlines":
            output = get_upcoming_deadlines(args.recruitment, at=args.at, known_at=args.known_at)
        else:
            profile = get_user_profile(args.user_id, path=args.profiles)
            if args.command == "evaluate":
                job = get_job_details(args.job_id, args.recruitment, include_rules=True, at=args.at, known_at=args.known_at)
                output = opportunity_card(job, evaluate_job_eligibility(job, profile),
                                          {"preference_score": 0, "ranking_factors": []})
            else:
                report = get_personalised_recommendations(profile, args.recruitment, at=args.at, known_at=args.known_at)
                output = frontend_matches(report) if args.frontend else report
    except (ValueError, OSError, KeyError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
