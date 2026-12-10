"""List due watchlist sources or collect one enabled source from the local command line."""

import argparse
import json
import os
import signal
from threading import Event
from pathlib import Path

from pipeline.collection_http import utc_now
from pipeline.scheduling import source_lock
from . import monitoring, reference, service, store


def main():
    """Use the same operator controls and source lock as the dashboard."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--store", type=Path, default=Path(os.getenv("COMPASS_WATCHLIST", str(store.DEFAULT_STORE))))
    command = parser.add_subparsers(dest="command", required=True)
    command.add_parser("due", help="Print a dry run without fetching any site.")
    collect = command.add_parser("collect", help="Run an enabled source if it is due.")
    collect.add_argument("source_id", type=int)
    collect.add_argument("--pilot-repeat", action="store_true", help="One explicitly requested repeat for this revision.")
    refresh = command.add_parser("embed", help="Refresh a watchlist using local EmbeddingGemma.")
    refresh.add_argument("watchlist_id", type=int)
    references = command.add_parser("import-references", help="Import verified GOV.UK HTML snapshots.")
    references.add_argument("directory", type=Path)
    alias = command.add_parser("verify-alias", help="Store a manually verified official name alias.")
    alias.add_argument("kind", choices=("hosts", "funders"))
    alias.add_argument("official_name")
    alias.add_argument("alias")
    alias.add_argument("evidence_url")
    worker = command.add_parser("monitor", help="Inspect or run the local recruitment scheduler.")
    worker.add_argument("mode", choices=("dry-run", "once", "loop"))
    worker.add_argument("--poll-seconds", type=int, default=60)
    worker.add_argument("--max-ticks", type=int, default=0, help="For controlled foreground demonstrations.")
    settings = command.add_parser("schedule", help="Enable or disable one reviewed monitoring source.")
    settings.add_argument("kind", choices=("employer", "government", "reference"))
    settings.add_argument("source_key")
    settings.add_argument("action", choices=("enable", "disable"))
    settings.add_argument("--hours", type=int)
    settings.add_argument("--retry-hours", type=int, default=6)
    settings.add_argument("--max-failures", type=int, default=3)
    settings.add_argument("--confirm-terms", action="store_true")
    settings.add_argument("--allow-partial", action="store_true")
    settings.add_argument("--initial-check", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "schedule":
            report = monitoring.configure(args.store, args.kind, args.source_key, monitoring.Schedule(
                active=args.action == "enable", interval_hours=args.hours or (168 if args.kind == "reference" else 24),
                retry_hours=args.retry_hours, max_failures=args.max_failures, confirm_terms=args.confirm_terms,
                allow_partial=args.allow_partial, initial_check=args.initial_check))
        elif args.command == "monitor":
            if args.mode == "dry-run":
                with store.connect(args.store) as db:
                    report = {"dry_run": True, "sources": monitoring.plan(db, args.store, utc_now())}
            elif args.mode == "once":
                report = monitoring.run_tick(args.store)
            else:
                if not 5 <= args.poll_seconds <= 3600 or args.max_ticks < 0:
                    raise ValueError("Use a poll interval of 5–3600 seconds and a nonnegative tick limit.")
                with source_lock(monitoring.worker_lock(args.store)) as acquired:
                    if not acquired:
                        raise ValueError("A scheduler is already running for this workspace.")
                    stopped = Event()
                    for signum in (signal.SIGINT, signal.SIGTERM):
                        signal.signal(signum, lambda *_: stopped.set())
                    count = 0
                    while not stopped.is_set():
                        result = monitoring.run_tick(args.store, take_lock=False, stop=stopped.is_set)
                        print(json.dumps(result, ensure_ascii=False), flush=True)
                        count += 1
                        if args.max_ticks and count >= args.max_ticks:
                            break
                        stopped.wait(args.poll_seconds)
                return
        elif args.command == "collect":
            report = service.execute(args.store, args.source_id, "collection", pilot_repeat=args.pilot_repeat)
        else:
            with store.connect(args.store) as db:
                if args.command == "embed":
                    report = store.refresh_semantics(db, args.watchlist_id)
                elif args.command == "verify-alias":
                    report = reference.verify_alias(db, args.kind, args.official_name, args.alias, args.evidence_url)
                elif args.command == "import-references":
                    report = [reference.import_snapshot(db, kind, (args.directory / f"{kind}.html").read_text())
                              for kind in reference.SOURCES]
                else:
                    report = [service.due_state(db, args.store, item, utc_now())
                              for item in db.execute("SELECT * FROM sources")]
    except (ValueError, KeyError, OverflowError, OSError) as error:
        parser.exit(2, f"{error.args[0]}\n")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
