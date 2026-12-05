"""Validate a local synthetic fixture and report point-in-time replay coverage."""

import argparse
import json
from collections import Counter
from pathlib import Path

from fastbot.config import load_config, load_permissions
from fastbot.records import replay_records


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/offline.toml"))
    parser.add_argument("--permissions", type=Path, default=Path("config/sources.toml"))
    parser.add_argument("--fixture", type=Path, default=Path("fixtures/synthetic.json"))
    parser.add_argument("--as-of", metavar="UTC_TIMESTAMP", help="only count records available by this instant")
    args = parser.parse_args(argv)
    try:
        load_config(args.config)
        permissions = load_permissions(args.permissions)
        with args.fixture.open(encoding="utf-8") as stream:
            rows = json.load(stream, object_pairs_hook=unique_keys)
        if not isinstance(rows, list):
            raise ValueError("fixture must be a JSON array")
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("source_id"), str):
                raise ValueError("each record must declare its source_id")
            permissions.require(row["source_id"], "replay")
        replay = replay_records(rows)
        visible = replay.records if args.as_of is None else replay.as_of(args.as_of)
        summary = {
            "mode": "offline",
            "as_of": args.as_of,
            "visible_by_kind": dict(Counter(record.kind for record in visible)),
        }
        if args.as_of is None:
            summary["duplicate_count"] = replay.duplicate_count
        print(json.dumps(summary, sort_keys=True))
    except (ValueError, OSError) as exc:
        parser.exit(2, f"FastBot: {exc}\n")


if __name__ == "__main__":
    main()
