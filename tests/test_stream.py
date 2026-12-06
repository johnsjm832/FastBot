import asyncio
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastbot.config import PermissionDenied
from fastbot.store import Store
from fastbot.stream import collect


class MemoryStore:
    def __init__(self):
        self.messages = []
        self.notices = []

    def ingest(self, venue, raw, received_at, normalized_at, source_id, *, max_lag_seconds):
        self.messages.append((venue, raw, received_at, normalized_at, source_id, max_lag_seconds))
        return "trade" if raw.startswith("trade") else raw

    def notice(self, venue, kind, detail, at, *, source_id):
        self.notices.append((venue, kind, detail, at, source_id))

    def gap_counts(self, venue, source_id):
        return {"sequence_gaps": 0, "trade_id_discontinuities": 0}

    def notice_kinds(self, venue):
        return [kind for source, kind, _, _, _ in self.notices if source == venue]


class FakeSocket:
    def __init__(self, *messages, repeat=None):
        self.message_iterator = iter(messages)
        self.repeat = repeat
        self.sent = []
        self.closed = False

    async def send(self, message):
        self.sent.append(json.loads(message))

    async def recv(self):
        item = next(self.message_iterator, None)
        if isinstance(item, Exception):
            raise item
        if item is not None:
            return item
        if self.repeat is not None:
            await asyncio.sleep(0.002)
            return self.repeat
        await asyncio.Future()

    async def close(self):
        self.closed = True


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_public_feeds_open_concurrently(self):
        store = MemoryStore()
        kraken = FakeSocket("control", "trade from Kraken")
        binance = FakeSocket("trade from Binance.US")
        sockets = {
            "wss://ws.kraken.com/v2": kraken,
            "wss://stream.binance.us:9443/ws/btcusd@trade": binance,
        }
        opened = set()
        both_open = asyncio.Event()

        async def connect(endpoint):
            opened.add(endpoint)
            if opened == sockets.keys():
                both_open.set()
            await both_open.wait()
            return sockets[endpoint]

        result = await collect(store, ("kraken", "binance_us"), connector=connect, duration=0.12)
        self.assertEqual(opened, sockets.keys())
        self.assertEqual(kraken.sent, [{
            "method": "subscribe",
            "params": {"channel": "trade", "symbol": ["BTC/USD"], "snapshot": False},
            "req_id": 1,
        }])
        self.assertEqual(binance.sent, [])
        self.assertTrue(kraken.closed and binance.closed)
        self.assertEqual(result["kraken"]["status"], "completed")
        self.assertEqual(result["binance_us"]["status"], "completed")
        self.assertEqual(result["kraken"]["messages"], 2)
        self.assertEqual(result["kraken"]["trade_frames"], 1)
        self.assertEqual(len(store.messages), 3)
        for venue, raw, received_at, normalized_at, source_id, max_lag in store.messages:
            self.assertEqual(datetime.fromisoformat(received_at).utcoffset(), timedelta())
            self.assertTrue(received_at.endswith("Z"))
            self.assertIsNone(normalized_at)
            self.assertEqual(source_id, "synthetic")
            self.assertEqual(max_lag, 5.0)
        self.assertEqual({row[1] for row in store.messages}, {
            "control", "trade from Binance.US", "trade from Kraken",
        })
        self.assertEqual({row[4] for row in store.notices}, {"synthetic"})

    async def test_reconnect_resubscribes_and_reports_gap_and_resumption(self):
        store = MemoryStore()
        first = FakeSocket("trade one", ConnectionResetError("test disconnect"))
        second = FakeSocket("duplicate", "trade two")
        sockets = iter((first, second))

        async def connect(endpoint):
            return next(sockets)

        result = (await collect(
            store, ("kraken",), connector=connect, duration=0.12,
            backoff_initial=0.005, backoff_cap=0.01,
        ))["kraken"]
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["reconnects"], 1)
        self.assertEqual(result["trade_frames"], 2)
        self.assertEqual(result["gaps"], 1)
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["gap_open"])
        self.assertEqual(store.notice_kinds("kraken"), [
            "connected", "receive_error", "gap", "connected", "resumed",
        ])
        self.assertTrue(first.closed and second.closed)
        self.assertEqual(first.sent, second.sent)
        self.assertEqual(len(second.sent), 1)

    async def test_hanging_feed_exhausts_retries_without_affecting_peer(self):
        store = MemoryStore()
        binance = FakeSocket("trade available")

        async def connect(endpoint):
            if endpoint == "wss://ws.kraken.com/v2":
                await asyncio.Future()
            return binance

        result = await collect(
            store, ("kraken", "binance_us"), connector=connect, duration=0.14,
            connect_timeout=0.015, backoff_initial=0.005, backoff_cap=0.01, max_retries=1,
        )
        self.assertEqual(result["kraken"]["status"], "retries_exhausted")
        self.assertEqual(result["kraken"]["attempts"], 2)
        self.assertEqual(store.notice_kinds("kraken"), ["connect_error", "gap", "connect_error", "no_trades"])
        self.assertEqual(result["binance_us"]["status"], "completed")
        self.assertTrue(binance.closed)

    async def test_non_trade_messages_do_not_reset_trade_staleness(self):
        for repeat in ("control", "duplicate", "stale_trade"):
            with self.subTest(repeat=repeat):
                store = MemoryStore()
                socket = FakeSocket("trade one", repeat=repeat)

                async def connect(endpoint):
                    return socket

                result = (await collect(
                    store, ("kraken",), connector=connect, duration=0.15,
                    stale_after=0.02, max_retries=0,
                ))["kraken"]
                self.assertEqual(result["status"], "retries_exhausted")
                self.assertEqual(result["trade_frames"], 1)
                self.assertGreater(result["messages"], 1)
                self.assertEqual(result["last_failure"], "stale")
                self.assertTrue(result["gap_open"])
                self.assertIn("stale", store.notice_kinds("kraken"))
                self.assertEqual(result["stale_trade_frames"] > 0, repeat == "stale_trade")
                self.assertTrue(socket.closed)

    async def test_rejected_and_binary_messages_remain_a_gap_until_fresh_data(self):
        for recovery in ((), ("trade two",)):
            with self.subTest(recovery=recovery):
                store = MemoryStore()
                socket = FakeSocket("trade one", "rejected", b"unexpected binary JSON", *recovery)

                async def connect(endpoint):
                    return socket

                result = (await collect(
                    store, ("kraken",), connector=connect, duration=0.08,
                ))["kraken"]
                self.assertEqual(result["status"], "completed" if recovery else "ended_unhealthy")
                self.assertEqual(result["gap_open"], not recovery)
                self.assertEqual(result["rejected_messages"], 2)
                self.assertEqual(result["gaps"], 1)
                self.assertIn("unexpected_frame", store.notice_kinds("kraken"))
                self.assertEqual("resumed" in store.notice_kinds("kraken"), bool(recovery))

    async def test_subscription_error_terminates_without_retries(self):
        store = MemoryStore()
        socket = FakeSocket("subscription_error")

        async def connect(endpoint):
            return socket

        result = (await collect(store, ("kraken",), connector=connect, duration=0.12))["kraken"]
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(result["rejected_messages"], 1)
        self.assertIn("subscription_error", store.notice_kinds("kraken"))
        self.assertTrue(socket.closed)

    async def test_venue_unavailable_requires_online_status_and_fresh_trade(self):
        cases = (
            (("trade during maintenance",), "ended_unhealthy", 1, True),
            (("venue_online", "duplicate"), "ended_unhealthy", 1, False),
            (("venue_online", "trade after online"), "completed", 2, False),
        )
        for messages, status, trade_frames, unavailable in cases:
            with self.subTest(messages=messages):
                store = MemoryStore()
                socket = FakeSocket("trade before maintenance", "venue_unavailable", *messages)

                async def connect(endpoint):
                    return socket

                report = (await collect(store, ("kraken",), connector=connect, duration=0.07))["kraken"]
                self.assertEqual(report["status"], status)
                self.assertEqual(report["trade_frames"], trade_frames)
                self.assertEqual(report["venue_unavailable"], unavailable)
                self.assertEqual(report["gaps"], 1)

    async def test_venue_unavailable_persists_across_unverified_reconnect(self):
        store = MemoryStore()
        sockets = iter((
            FakeSocket("trade before maintenance", "venue_unavailable", ConnectionResetError()),
            FakeSocket("trade without online status"),
        ))

        async def connect(endpoint):
            return next(sockets)

        report = (await collect(
            store, ("kraken",), connector=connect, duration=0.12,
            backoff_initial=0.005, backoff_cap=0.01,
        ))["kraken"]
        self.assertEqual(report["status"], "ended_unhealthy")
        self.assertEqual(report["reconnects"], 1)
        self.assertEqual(report["trade_frames"], 1)
        self.assertTrue(report["venue_unavailable"])

    async def test_no_trade_before_deadline_is_unavailable(self):
        store = MemoryStore()
        socket = FakeSocket("control")

        async def connect(endpoint):
            return socket

        result = (await collect(store, ("kraken",), connector=connect, duration=0.03))["kraken"]
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(store.notice_kinds("kraken"), ["connected", "no_trades"])
        self.assertTrue(socket.closed)

    async def test_store_failure_propagates_and_closes_both_sockets(self):
        class BrokenStore(MemoryStore):
            def ingest(self, *args, **kwargs):
                raise OSError("test write failure")

        kraken, binance = FakeSocket(), FakeSocket("trade")
        k_open = asyncio.Event()

        async def connect(endpoint):
            if endpoint == "wss://ws.kraken.com/v2":
                k_open.set()
                return kraken
            await k_open.wait()
            return binance

        with self.assertRaisesRegex(OSError, "test write failure"):
            await collect(BrokenStore(), ("kraken", "binance_us"), connector=connect)
        self.assertTrue(kraken.closed and binance.closed)

    async def test_invalid_arguments_do_not_open_sockets(self):
        async def connect(endpoint):
            self.fail(f"Unexpected connection to {endpoint}")

        for venues, options in (
            ((), {}), (("kraken", "kraken"), {}), (("coinbase",), {}),
            (("binance_us",), {"duration": float("inf")}),
            (("kraken",), {"max_retries": True}),
        ):
            with self.subTest(venues=venues, options=options), self.assertRaises(ValueError):
                await collect(MemoryStore(), venues, connector=connect, **options)

    async def test_public_connector_requires_scoped_capture_grants(self):
        allowed = FakeSocket("trade")

        async def connect(endpoint):
            return allowed

        with tempfile.TemporaryDirectory() as directory:
            permissions = Path(directory) / "grants.toml"
            permissions.write_text('schema_version=1\n[grants]\nkraken="test evidence"\n', encoding="utf-8")
            with patch("fastbot.stream._public_connector", return_value=(connect, (OSError,))) as public:
                with self.assertRaises(PermissionDenied):
                    await collect(MemoryStore(), ("kraken",))
                with self.assertRaises(PermissionDenied):
                    await collect(MemoryStore(), ("kraken", "binance_us"), permissions=permissions)
                public.assert_not_called()
                store = MemoryStore()
                result = await collect(store, ("kraken",), duration=0.03, permissions=permissions)
                public.assert_called_once()
                self.assertEqual(result["kraken"]["status"], "completed")
                self.assertEqual(store.messages[0][4], "kraken")
                self.assertEqual(store.notices[0][4], "kraken")

    async def test_reports_source_scoped_sequence_and_trade_id_deltas(self):
        envelopes = [json.loads(line) for line in Path("fixtures/stream.jsonl").read_text().splitlines()]
        kraken = json.loads(next(item["raw"] for item in envelopes if item["venue"] == "kraken"))
        binance = json.loads(next(item["raw"] for item in envelopes if item["venue"] == "binance_us"))
        instant = datetime.now(UTC)
        received = instant.isoformat().replace("+00:00", "Z")
        kraken["type"] = "update"
        kraken["data"][0]["timestamp"] = (instant - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
        binance["T"] = binance["E"] = int((instant - timedelta(seconds=1)).timestamp() * 1000)

        def kraken_trade(trade_id):
            kraken["data"][0]["trade_id"] = trade_id
            return json.dumps(kraken)

        def binance_trade(trade_id):
            binance["t"] = trade_id
            return json.dumps(binance)

        sockets = {
            "wss://ws.kraken.com/v2": FakeSocket(kraken_trade(1), kraken_trade(3)),
            "wss://stream.binance.us:9443/ws/btcusd@trade": FakeSocket(binance_trade(1), binance_trade(3)),
        }

        async def connect(endpoint):
            return sockets[endpoint]

        store = Store(":memory:")
        self.addCleanup(store.close)
        for trade_id in (1, 3):
            store.ingest("kraken", kraken_trade(trade_id), received, received, "kraken")
        result = await collect(store, ("kraken", "binance_us"), connector=connect, duration=0.10)
        self.assertEqual(result["kraken"]["sequence_gaps"], 1)
        self.assertEqual(result["kraken"]["trade_id_discontinuities"], 0)
        self.assertEqual(result["binance_us"]["sequence_gaps"], 0)
        self.assertEqual(result["binance_us"]["trade_id_discontinuities"], 1)
        self.assertEqual(store.gap_counts("kraken", "kraken")["sequence_gaps"], 1)
        self.assertEqual(store.gap_counts("kraken", "synthetic")["sequence_gaps"], 1)
