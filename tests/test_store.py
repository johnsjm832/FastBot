"""Durability, provenance, and frame-level rollback in the spot collector."""
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zlib

from fastbot.store import Store


EVENT = '2025-01-01T12:00:00.000000Z'
RECEIVED = '2025-01-01T12:00:00.010000Z'
NORMALIZED = '2025-01-01T12:00:00.011000Z'
LATER = '2025-01-01T12:00:01.000000Z'


def trade(number, **changes):
    return {'trade_id': number, 'symbol': 'BTC/USD', 'side': 'sell', 'timestamp': EVENT,
            'price': 10000.0, 'qty': 0.125, **changes}


def batch(*items):
    return json.dumps({'channel': 'trade', 'type': 'update', 'data': items})


class StoreTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'capture.db'
        self.store = Store(self.path)
        self.addCleanup(lambda: self.store.close())
        self.reader = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.reader.close)

    def ingest(self, raw, received=RECEIVED, normalized=NORMALIZED, source='fixture'):
        return self.store.ingest('kraken', raw, received, normalized, source)

    def test_durable_exact_payload_and_normalized_fields(self):
        raw = batch(trade(7)).replace('10000.0', '10000.0000000000000001')
        self.assertEqual(self.ingest(raw), 'trade')
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.ingest(raw), 'duplicate')
        self.assertEqual(self.ingest(raw, LATER, LATER), 'duplicate')
        self.assertEqual(self.reader.execute('SELECT count(*) FROM raw_frames').fetchone(), (2,))
        price, amount, notional, side, seq, event, received, completed, ref = self.reader.execute(
            'SELECT price,quantity,notional,aggressor_side,sequence,event_at,received_at,normalized_at,frame_id '
            'FROM trades').fetchone()
        self.assertEqual((price, amount, notional, side, seq),
                         ('10000.0000000000000001', '0.125', '1250.0000000000000000125', 'sell', '7'))
        self.assertEqual((event, received, completed), (EVENT, RECEIVED, NORMALIZED))
        data, digest = self.reader.execute('SELECT payload_zlib,payload_sha256 FROM raw_frames WHERE id=?',
                                           (ref,)).fetchone()
        self.assertEqual(zlib.decompress(data), raw.encode())
        self.assertEqual(hashlib.sha256(raw.encode()).hexdigest(), digest)

    def test_whole_frame_conflict_quarantined_with_provenance(self):
        self.ingest(batch(trade(7)))
        conflicting = batch(trade(10), trade(7, qty=5))
        self.assertEqual(self.ingest(conflicting), 'rejected')
        self.assertEqual(self.reader.execute('SELECT trade_id FROM trades').fetchall(), [('7',)])
        self.assertEqual(self.reader.execute('SELECT trade_id FROM cursors').fetchall(), [('7',)])
        notice = self.reader.execute('SELECT kind,detail,status,payload_zlib FROM notices '
                                     'JOIN raw_frames ON frame_id=raw_frames.id').fetchall()
        self.assertEqual(len(notice), 1)
        kind, detail, status, payload = notice[0]
        self.assertEqual((kind, status), ('conflict', 'rejected'))
        self.assertIn('7', detail)
        self.assertEqual(zlib.decompress(payload).decode(), conflicting)

    def test_cursor_survives_restart_scoped_to_source(self):
        self.ingest(batch(trade(7)))
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(self.ingest(batch(trade(10))), 'trade')
        self.assertEqual(self.ingest(batch(trade(9))), 'out_of_order')
        self.assertEqual(self.ingest(batch(trade(7, qty=2)), source='live-source'), 'trade')
        self.assertEqual(self.reader.execute('SELECT kind FROM notices ORDER BY id').fetchall(),
                         [('sequence_gap',), ('out_of_order',)])
        self.assertEqual(self.reader.execute('SELECT source_id,trade_id FROM cursors ORDER BY source_id').fetchall(),
                         [('fixture', '10'), ('live-source', '7')])

    def test_duplicate_keeps_earliest_delivery_and_scales_compare_numerically(self):
        raw = batch(trade(7))
        self.ingest(raw, LATER, LATER)
        self.assertEqual(self.ingest(raw.replace('10000.0', '10000.000')), 'duplicate')
        self.assertEqual(self.reader.execute('SELECT received_at,normalized_at,frame_id FROM trades').fetchone(),
                         (RECEIVED, NORMALIZED, 2))

    def test_bad_clock_and_bad_json_are_auditable(self):
        self.assertEqual(self.ingest(batch(trade(5)), normalized=EVENT), 'rejected')
        self.assertEqual(self.ingest(batch(trade(6, timestamp=LATER))), 'rejected')
        self.assertEqual(self.ingest('{"channel":"trade","channel":"heartbeat"}'), 'rejected')
        self.assertEqual(self.ingest('{"value":NaN}'), 'rejected')
        self.assertEqual(self.reader.execute('SELECT kind FROM notices ORDER BY id').fetchall(),
                         [('clock_inversion',), ('invalid_frame',), ('invalid_frame',), ('invalid_frame',)])
        self.assertEqual(self.reader.execute('SELECT count(*) FROM trades').fetchone(), (0,))

    def test_capture_clock_recorded_after_validation(self):
        import fastbot.store as storage
        steps = []
        original = storage.parse_record

        def validate(row):
            steps.append('validate')
            return original(row)

        def clock():
            steps.append('clock')
            return NORMALIZED

        with patch.object(storage, 'parse_record', validate), patch.object(storage, '_clock', clock):
            self.assertEqual(self.ingest(batch(trade(6)), normalized=None), 'trade')
        self.assertEqual(steps, ['validate', 'clock'])
        self.assertEqual(self.reader.execute('SELECT normalized_at FROM trades').fetchone(), (NORMALIZED,))

    def test_stale_on_arrival_requires_at_least_one_timely_ordered_unique_trade(self):
        def live(raw):
            return self.store.ingest('kraken', raw, LATER, LATER, 'kraken', max_lag_seconds=0.5)

        self.assertEqual(live(batch(trade(1))), 'stale_trade')
        self.assertEqual(live(batch(trade(1))), 'duplicate')
        self.assertEqual(live(batch(trade(1), trade(2))), 'stale_trade')
        self.assertEqual(live(batch(trade(3), trade(4, timestamp='2025-01-01T12:00:00.500000Z'))), 'trade')
        self.assertEqual(live(batch(trade(0, timestamp=LATER))), 'out_of_order')
        self.assertEqual(self.reader.execute('SELECT count(*) FROM trades').fetchone(), (5,))
        notices = self.reader.execute("SELECT detail FROM notices WHERE kind='stale_on_arrival'").fetchall()
        self.assertEqual(len(notices), 3)
        self.assertTrue(all('1.000000s' in detail and '0.5s' in detail for (detail,) in notices))

    def test_storage_failure_rolls_back_and_disables_writer(self):
        self.reader.execute("CREATE TRIGGER disk_failure BEFORE INSERT ON trades BEGIN "
                            "SELECT RAISE(ABORT, 'simulated storage failure'); END")
        with self.assertRaisesRegex(sqlite3.Error, 'simulated storage failure'):
            self.ingest(batch(trade(8)))
        for table in ('trades', 'raw_frames', 'notices', 'cursors'):
            self.assertEqual(self.reader.execute(f'SELECT count(*) FROM {table}').fetchone(), (0,))
        self.reader.execute('DROP TRIGGER disk_failure')
        with self.assertRaisesRegex(sqlite3.Error, 'reopen required'):
            self.store.notice('kraken', 'connect', 'retry', LATER)
        self.store.close()
        self.store = Store(self.path)
        self.store.notice('kraken', 'connect', 'after restart', LATER)
        self.assertEqual(self.ingest(batch(trade(8))), 'trade')
