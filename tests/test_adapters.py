"""Invented frames matching the venues' documented public trade stream shapes."""
import json
import unittest
from decimal import Decimal

from fastbot.adapters import ServerShutdown, SubscriptionError, decode
from fastbot.records import parse_record, replay_records


RECEIPT = "2025-01-01T00:00:00.010Z"
NORMALIZED = "2025-01-01T00:00:00.011Z"


def decode_test(venue, frame, received_at=RECEIPT, normalized_at=NORMALIZED):
    return decode(venue, frame, received_at, normalized_at, "synthetic", "fixture:frame")


def kraken_trade():
    return json.loads(
        '{"symbol":"BTC/USD","side":"sell","price":95001.50000001,'
        '"qty":1.23e-7,"ord_type":"market","trade_id":41,'
        '"timestamp":"2025-01-01T00:00:00.006002Z"}',
        parse_float=Decimal,
    )


def kraken_batch(*trades, kind="update"):
    return {"channel": "trade", "type": kind, "data": list(trades)}


def binance_trade():
    return {"e": "trade", "s": "BTCUSD", "E": 1735689600007, "T": 1735689600005,
            "t": 913, "p": "95005.60000000", "q": "0.00004000", "m": True,
            "b": 71, "a": 72, "M": False}


class AdaptersTest(unittest.TestCase):
    def test_kraken_taker_side_both_directions_and_precision(self):
        sell = kraken_trade()
        buy = dict(sell, trade_id=42, side="buy")
        rows = decode_test("kraken", kraken_batch(sell, buy))
        self.assertEqual([parse_record(row).values["aggressor_side"] for row in rows], ["sell", "buy"])
        self.assertEqual(rows[0]["price"], "95001.50000001")
        self.assertEqual(rows[0]["quantity"], "0.000000123")
        self.assertEqual(rows[0]["sequence"], 41)
        self.assertEqual(rows[0]["event_at"], sell["timestamp"])
        self.assertEqual(rows[0]["raw_ref"], "fixture:frame")

    def test_binance_buyer_is_maker_and_trade_clock(self):
        trade = binance_trade()
        for maker, expected in [(True, "sell"), (False, "buy")]:
            with self.subTest(maker=maker):
                trade["m"] = maker
                row, = decode_test("binance_us", trade)
                self.assertEqual(row["trade_id"], "913")
                self.assertIsNone(row["sequence"])
                self.assertEqual(row["event_at"], "2025-01-01T00:00:00.005Z")
                self.assertEqual(row["raw_side"], maker)
                self.assertEqual(parse_record(row).values["aggressor_side"], expected)
                self.assertEqual(row["price"], trade["p"])
                combined = {"stream": "btcusd@trade", "data": trade}
                self.assertEqual(decode_test("binance_us", combined), [row])

    def test_binance_publication_clock_bounds(self):
        for published in (1735689600004, 1735689600011):
            with self.subTest(published=published), self.assertRaisesRegex(ValueError, "publication"):
                decode_test("binance_us", dict(binance_trade(), E=published))
        for published in (1735689600005, 1735689600010):
            self.assertEqual(len(decode_test("binance_us", dict(binance_trade(), E=published))), 1)

    def test_unknown_side_stays_unknown(self):
        trade = kraken_trade()
        del trade["side"]
        for venue, frame in [("kraken", kraken_batch(trade)),
                             ("binance_us", dict(binance_trade(), m=None))]:
            with self.subTest(venue=venue):
                row, = decode_test(venue, frame)
                self.assertIsNone(row["raw_side"])
                self.assertEqual(row["quality_flags"], ["unknown_aggressor_side"])
                self.assertEqual(parse_record(row).values["aggressor_side"], "unknown")

    def test_snapshot_update_duplicate_conflict_and_earliest_delivery(self):
        item = kraken_trade()
        snapshot = decode_test("kraken", kraken_batch(item, kind="snapshot"))
        update = decode("kraken", kraken_batch(item), "2025-01-01T00:00:01Z",
                        "2025-01-01T00:00:02Z", "synthetic", "fixture:later-frame")
        replay = replay_records(update + snapshot)
        self.assertEqual(replay.duplicate_count, 1)
        self.assertEqual(replay.records[0].values["raw_ref"], "fixture:frame")
        conflict = decode_test("kraken", kraken_batch(dict(item, side="buy")))
        with self.assertRaisesRegex(ValueError, "conflicting duplicate"):
            replay_records(snapshot + conflict)

    def test_rejects_invalid_trade_or_local_clocks_for_whole_batch(self):
        item = kraken_trade()
        bad = dict(item, trade_id=42, timestamp="2025-01-01T00:00:00.010001Z")
        with self.assertRaisesRegex(ValueError, "event_at <="):
            decode_test("kraken", kraken_batch(item, bad))
        with self.assertRaisesRegex(ValueError, "event_at <="):
            decode_test("binance_us", dict(binance_trade(), T=1735689600011))
        with self.assertRaisesRegex(ValueError, "normalized_at"):
            decode_test("binance_us", binance_trade(), normalized_at="2025-01-01T00:00:00Z")

    def test_control_frames(self):
        for frame in [
            {"channel": "heartbeat"},
            {"channel": "status", "type": "update", "data": [{"system": "online", "api_version": "v2"}]},
            {"method": "subscribe", "success": True,
             "result": {"channel": "trade", "symbol": "BTC/USD", "snapshot": True}},
            {"method": "pong", "time_out": RECEIPT},
        ]:
            self.assertEqual(decode_test("kraken", frame), [])
        self.assertEqual(decode_test("binance_us", {"result": None, "id": 4}), [])

    def test_rejects_bad_acknowledgements_and_explicit_errors(self):
        for venue, frame in [
            ("kraken", {"method": "subscribe", "success": False, "error": "unknown symbol"}),
            ("kraken", {"method": "subscribe", "success": "true"}),
            ("kraken", {"method": "subscribe", "success": True,
                        "result": {"channel": "trade", "symbol": "BTC/EUR"}}),
            ("binance_us", {"code": 2, "msg": "invalid request"}),
            ("binance_us", {"result": None, "id": True}),
            ("binance_us", {"result": [], "id": 4}),
        ]:
            with self.subTest(frame=frame), self.assertRaises(SubscriptionError):
                decode_test(venue, frame)

    def test_server_shutdown_requests_reconnect(self):
        event = {"e": "serverShutdown", "E": 1735689600007}
        for frame in [event, {"stream": "!serverShutdown", "data": event}]:
            with self.subTest(frame=frame), self.assertRaises(ServerShutdown):
                decode_test("binance_us", frame)

    def test_wrong_streams_and_invalid_field_types(self):
        frames = [
            ("kraken", {}), ("kraken", "text"), ("kraken", kraken_batch({})),
            ("kraken", {"channel": "trade", "type": "update", "data": {}}),
            ("kraken", {"channel": "status", "type": "update", "data": []}),
            ("kraken", {"channel": "book", "type": "snapshot", "data": []}),
            ("binance_us", {"stream": "btcusdt@trade", "data": binance_trade()}),
            ("other", binance_trade()),
        ]
        for changes in [
            {"price": 0.1}, {"price": "1.0"}, {"price": True}, {"price": Decimal("Infinity")},
            {"price": Decimal("1e9999999")}, {"qty": Decimal("1e-9999999")},
            {"qty": 0}, {"trade_id": True}, {"trade_id": "41"}, {"symbol": "BTC/USDT"},
            {"timestamp": "2025-01-01T00:00:00.0000009Z"}, {"side": "maker"},
        ]:
            frames.append(("kraken", kraken_batch(dict(kraken_trade(), **changes))))
        for changes in [
            {"e": "aggTrade"}, {"s": "BTCUSDT"}, {"T": True}, {"T": -1},
            {"T": 10**24}, {"E": "123"}, {"m": 1}, {"m": "true"}, {"t": False},
            {"t": -1}, {"p": 1}, {"p": "1e2"}, {"q": "0"},
        ]:
            frames.append(("binance_us", dict(binance_trade(), **changes)))
        for venue, frame in frames:
            with self.subTest(venue=venue, frame=frame), self.assertRaises(ValueError):
                decode_test(venue, frame)


if __name__ == "__main__":
    unittest.main()
