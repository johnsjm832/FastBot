"""Behavior of the canonical record parser and the as-of replay views."""
import json
import unittest
from decimal import Decimal
from pathlib import Path

from fastbot.records import parse_record, reference_side, replay_records


class RecordsTest(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        self.row = {kind: next(r for r in rows if r["kind"] == kind)
                    for kind in ("trade", "quote", "contract", "outcome")}

    def test_normalization(self):
        examples = [
            ("kraken", "taker_side", "buy", "buy"),
            ("kraken", "taker_side", "sell", "sell"),
            ("coinbase", "maker_side", "BUY", "sell"),
            ("coinbase", "maker_side", "SELL", "buy"),
            ("binance_us", "buyer_is_maker", True, "sell"),
            ("binance_us", "buyer_is_maker", False, "buy"),
        ]
        for venue, convention, raw, aggressor in examples:
            with self.subTest(venue=venue, raw=raw):
                v = parse_record(dict(self.row["trade"], venue=venue, side_convention=convention,
                                      raw_side=raw, quantity="0.00000001", price="100000.00000001")).values
                self.assertEqual(v["aggressor_side"], aggressor)
                self.assertEqual(v["raw_side"], raw)
                self.assertEqual(v["notional"], Decimal("0.0010000000000001"))
                self.assertEqual((v["base_unit"], v["quote_unit"], v["market_type"]), ("BTC", "USD", "spot"))

    def test_unclassified_trade_remains_visible(self):
        r = dict(self.row["trade"], raw_side=None, sequence=None)
        v = replay_records([r]).inputs_as_of(r["normalized_at"])[0].values
        self.assertEqual(v["aggressor_side"], "unknown")
        self.assertIn("unknown_aggressor_side", v["quality_flags"])
        self.assertEqual(r["quality_flags"], [])
        self.assertIsNone(v["sequence"])

    def test_strict_types_and_fields(self):
        for kind in self.row:
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                parse_record(dict(self.row[kind], unexpected=3))
        for kind, changes in [
            ("trade", {"schema_version": True}), ("trade", {"schema_version": 2}),
            ("trade", {"price": 1.0}), ("trade", {"price": "NaN"}),
            ("trade", {"quantity": "0"}), ("trade", {"sequence": True}),
            ("trade", {"raw_side": "ambiguous"}), ("trade", {"side_convention": "maker_side"}),
            ("trade", {"venue": "binance_us", "side_convention": "buyer_is_maker", "raw_side": 1}),
            ("trade", {"source_id": " "}), ("quote", {"synchronized": 1}),
            ("quote", {"ask": "1.01"}), ("quote", {"bid": "0.9", "ask": "0.8"}),
            ("quote", {"bid_size": "0"}), ("trade", {"event_at": "2025-01-01T12:00:00"}),
            ("trade", {"received_at": "2025-01-01T11:00:00Z"}),
            ("trade", {"normalized_at": "2025-01-01T11:00:00Z"}),
            ("contract", {"down_token": self.row["contract"]["up_token"]}),
            ("contract", {"end_at": "2025-01-01T12:10:00Z"}),
            ("outcome", {"finalized_at": "2025-01-01T13:05:02Z"}),
            ("outcome", {"status": "disputed"}), ("outcome", {"official_side": None}),
        ]:
            with self.subTest(kind=kind, changes=changes), self.assertRaises(ValueError):
                parse_record(dict(self.row[kind], **changes))
        for kind, row in self.row.items():
            partial = dict(row)
            del partial["source_schema"]
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                parse_record(partial)

    def test_dedup_preserves_first_available_observation_independent_of_order(self):
        early = self.row["trade"]
        late = dict(early, received_at="2025-01-01T12:05:09Z", normalized_at="2025-01-01T12:05:10Z",
                    raw_ref="fixture:second-delivery")
        for rows in ([early, late], [late, early]):
            replay = replay_records(rows)
            self.assertEqual(replay.duplicate_count, 1)
            self.assertEqual(replay.as_of(early["normalized_at"]), (parse_record(early),))
            self.assertEqual(replay.as_of(early["received_at"]), ())
        with self.assertRaisesRegex(ValueError, "conflicting duplicate"):
            replay_records([early, dict(late, quantity="9")])
        other = dict(early, venue="coinbase", side_convention="maker_side")
        self.assertEqual(len(replay_records([early, other]).records), 2)

    def test_official_labels_only_after_normalization_and_preserved_on_disagreement(self):
        contract, outcome = self.row["contract"], self.row["outcome"]
        outcome = dict(outcome, official_side="down", open_reference="100", close_reference="100.00")
        replay = replay_records([outcome, contract])
        key = (contract["venue"], contract["contract_id"])
        self.assertEqual(reference_side(parse_record(contract), parse_record(outcome)), "up")
        for ts in (outcome["finalized_at"], outcome["received_at"]):
            self.assertEqual(replay.labels_as_of(ts), {})
        self.assertEqual(replay.labels_as_of(outcome["normalized_at"]), {key: "down"})
        self.assertEqual([e.kind for e in replay.inputs_as_of(outcome["normalized_at"])], ["contract"])
        missing = dict(outcome, open_reference=None, close_reference=None)
        self.assertIsNone(reference_side(parse_record(contract), parse_record(missing)))
        self.assertEqual(replay_records([contract, missing]).labels_as_of(outcome["normalized_at"]), {key: "down"})

    def test_corrected_disputed_and_exceptional_outcomes(self):
        contract, first = self.row["contract"], self.row["outcome"]
        key = (contract["venue"], contract["contract_id"])
        for status in ("pending", "disputed", "void", "fractional"):
            finalized = None if status in ("pending", "disputed") else "2025-01-01T12:07:00Z"
            review = dict(first, revision=2, event_at="2025-01-01T12:07:00Z", received_at="2025-01-01T12:07:00Z",
                          normalized_at="2025-01-01T12:07:01Z", status=status, official_side=None,
                          finalized_at=finalized)
            corrected = dict(first, revision=3, event_at="2025-01-01T12:10:00Z",
                             received_at="2025-01-01T12:10:02Z", normalized_at="2025-01-01T12:10:03Z",
                             official_side="down", finalized_at="2025-01-01T12:10:00Z")
            with self.subTest(status=status):
                replay = replay_records([corrected, review, first, contract])
                self.assertEqual(replay.labels_as_of(first["normalized_at"]), {key: "up"})
                self.assertEqual(replay.labels_as_of(review["normalized_at"]), {})
                self.assertEqual(replay.labels_as_of(corrected["normalized_at"]), {key: "down"})

    def test_contract_joins(self):
        contract, quote, outcome = self.row["contract"], self.row["quote"], self.row["outcome"]
        for rows in ([quote], [outcome], [contract, dict(quote, token_id="another-token")],
                     [contract, dict(outcome, venue="another-venue")],
                     [contract, dict(outcome, finalized_at="2025-01-01T12:04:59Z")]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                replay_records(rows)
        delayed = dict(contract, received_at="2025-01-01T12:06:00Z", normalized_at="2025-01-01T12:06:01Z")
        replay = replay_records([outcome, delayed, quote])
        self.assertEqual(replay.inputs_as_of(quote["normalized_at"]), ())
        self.assertEqual(replay.labels_as_of(outcome["normalized_at"]), {})
        unsynced = replay_records([contract, dict(quote, synchronized=False)])
        self.assertEqual([r.kind for r in unsynced.inputs_as_of(quote["normalized_at"])], ["contract"])
