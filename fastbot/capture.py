"""Bounded BTC/USD trade ingestion. Use local synthetic frames or an authorized capture."""

import argparse
import asyncio
import json
import math
import sqlite3
from collections import Counter
from pathlib import Path

from fastbot.config import CAPTURE_VENUES, require_grants
from fastbot.store import Store


def replay_fixture(store, path):
    statuses = Counter()
    with path.open(encoding="utf-8") as stream:
        for number, line in enumerate(stream, 1):
            envelope = json.loads(line)
            fields = {"venue", "raw", "received_at", "normalized_at"}
            if not isinstance(envelope, dict) or set(envelope) != fields:
                raise ValueError(f"line {number}: invalid local envelope")
            venue = envelope["venue"]
            if venue not in CAPTURE_VENUES or not all(isinstance(value, str) for value in envelope.values()):
                raise ValueError(f"line {number}: unsupported venue or field type")
            status = store.ingest(venue, envelope["raw"], envelope["received_at"],
                                  envelope["normalized_at"], "synthetic")
            statuses[status] += 1
    return {"frames_submitted": sum(statuses.values()), "statuses": dict(statuses), "source": "synthetic"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    replay = modes.add_parser("replay", help="ingest local synthetic wire-format frames")
    replay.add_argument("--fixture", type=Path, default=Path("fixtures/stream.jsonl"))
    live = modes.add_parser("live", help="capture public trades with documented operator grants")
    live.add_argument("--permissions", type=Path, required=True)
    live.add_argument("--venue", choices=CAPTURE_VENUES, action="append")
    live.add_argument("--seconds", type=float, default=30.0)
    for command in (replay, live):
        command.add_argument("--db", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.mode == "live":
            venues = tuple(dict.fromkeys(args.venue or CAPTURE_VENUES))
            require_grants(args.permissions, venues)
            if not math.isfinite(args.seconds) or not 0 < args.seconds <= 3600:
                raise ValueError("--seconds must be positive and at most 3600")
            from fastbot.stream import collect
        store = Store(args.db)
        try:
            if args.mode == "live":
                report = asyncio.run(collect(store, venues, duration=args.seconds, permissions=args.permissions))
            else:
                report = replay_fixture(store, args.fixture)
        finally:
            store.close()
        print(json.dumps(report, sort_keys=True))
        if args.mode == "replay" and {"subscription_error", "rejected", "server_shutdown"} & report["statuses"].keys():
            parser.exit(1, "FastBot: fixture contains rejected frames\n")
        if args.mode == "live" and any(feed["status"] != "completed" for feed in report.values()):
            parser.exit(1, "FastBot: capture ended with an unhealthy feed\n")
    except (ValueError, OSError, sqlite3.Error, RuntimeError, ImportError) as exc:
        parser.exit(2, f"FastBot: {exc}\n")


if __name__ == "__main__":
    main()
