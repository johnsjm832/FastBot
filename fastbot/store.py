"""Crash-atomic raw delivery, trade, and health journal for the F2 spot feeds."""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, DecimalException
import hashlib
import json
import math
import sqlite3
import zlib

from .adapters import ServerShutdown, SubscriptionError, decode
from .records import _time, parse_record


_SCHEMA = (
    """CREATE TABLE raw_frames (
        id INTEGER PRIMARY KEY, venue TEXT NOT NULL, source_id TEXT NOT NULL,
        received_at TEXT NOT NULL, normalized_at TEXT NOT NULL, payload_sha256 TEXT NOT NULL,
        payload_zlib BLOB NOT NULL, status TEXT NOT NULL, supplied_normalized_at TEXT,
        UNIQUE (venue, source_id, received_at, payload_sha256, supplied_normalized_at))""",
    """CREATE UNIQUE INDEX live_raw_frames ON raw_frames(venue, source_id, received_at, payload_sha256)
        WHERE supplied_normalized_at IS NULL""",
    """CREATE TABLE trades (
        source_id TEXT NOT NULL, venue TEXT NOT NULL, instrument TEXT NOT NULL, trade_id TEXT NOT NULL,
        schema_version INTEGER NOT NULL, source_schema TEXT NOT NULL, event_at TEXT NOT NULL,
        sequence TEXT, price TEXT NOT NULL, quantity TEXT NOT NULL, notional TEXT NOT NULL,
        market_type TEXT NOT NULL, base_unit TEXT NOT NULL, quote_unit TEXT NOT NULL,
        side_convention TEXT NOT NULL, raw_side TEXT NOT NULL, aggressor_side TEXT NOT NULL,
        quality_flags TEXT NOT NULL, received_at TEXT NOT NULL, normalized_at TEXT NOT NULL,
        frame_id INTEGER NOT NULL REFERENCES raw_frames(id),
        PRIMARY KEY (source_id, venue, instrument, trade_id)) WITHOUT ROWID""",
    "CREATE INDEX trades_as_of ON trades(source_id, venue, normalized_at)",
    """CREATE TABLE notices (
        id INTEGER PRIMARY KEY, venue TEXT NOT NULL, source_id TEXT NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL,
        at TEXT NOT NULL, frame_id INTEGER REFERENCES raw_frames(id))""",
    "CREATE INDEX notices_source_kind ON notices(source_id,venue,kind)",
    """CREATE TABLE cursors (
        source_id TEXT NOT NULL, venue TEXT NOT NULL, instrument TEXT NOT NULL,
        trade_id TEXT NOT NULL, event_at TEXT NOT NULL,
        PRIMARY KEY (source_id, venue, instrument)) WITHOUT ROWID""",
)
_APP_ID = 0x46425332  # FBS2
_IDENTITY = ('source_id', 'venue', 'instrument', 'trade_id')
_KEY_WHERE = 'source_id=? AND venue=? AND instrument=? AND trade_id=?'


def _timestamp(value):
    return value.isoformat(timespec='microseconds').replace('+00:00', 'Z')


def _clock():
    return _timestamp(datetime.now(timezone.utc))


def _object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f'duplicate JSON field {name!r}')
        result[name] = value
    return result


def _reject_constant(value):
    raise ValueError(f'invalid JSON literal {value}')


def _fixed(number):
    value = format(number, 'f')
    return value.rstrip('0').rstrip('.') if '.' in value else value


def _trade_fields(values):
    row = {name: values[name] for name in (*_IDENTITY, 'schema_version', 'source_schema',
           'market_type', 'base_unit', 'quote_unit', 'side_convention', 'aggressor_side')}
    row.update({name: _fixed(values[name]) for name in ('price', 'quantity', 'notional')})
    row.update(event_at=_timestamp(values['event_at']),
               sequence=None if values['sequence'] is None else str(values['sequence']),
               raw_side=json.dumps(values['raw_side']), quality_flags=json.dumps(values['quality_flags']))
    return row


class _Conflict(ValueError):
    pass


class _ClockInversion(ValueError):
    pass


class Store:
    """One synchronous writer. Reopen explicitly after any SQLite failure."""

    def __init__(self, path):
        self._failed = False
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        try:
            self._db.execute('PRAGMA foreign_keys=ON')
            self._db.execute('PRAGMA synchronous=FULL')
            with self._transaction():
                app_id = self._db.execute('PRAGMA application_id').fetchone()[0]
                version = self._db.execute('PRAGMA user_version').fetchone()[0]
                if (app_id, version) == (0, 0) and not self._db.execute(
                    'SELECT 1 FROM sqlite_master LIMIT 1'
                ).fetchone():
                    for statement in _SCHEMA:
                        self._db.execute(statement)
                    self._db.execute(f'PRAGMA application_id={_APP_ID}')
                    self._db.execute('PRAGMA user_version=2')
                elif (app_id, version) == (_APP_ID, 1):
                    raise sqlite3.DatabaseError(
                        'FastBot journal v1 lacks the supplied normalization clock. Keep it for SQLite reads '
                        'and use a new journal path for capture or replay of the original envelopes.'
                    )
                elif (app_id, version) != (_APP_ID, 2):
                    raise sqlite3.DatabaseError('unrecognized FastBot journal schema')
        except BaseException:
            self._db.close()
            raise

    @contextmanager
    def _transaction(self):
        if self._failed:
            raise sqlite3.DatabaseError('journal disabled after storage failure; reopen required')
        try:
            with self._db:
                self._db.execute('BEGIN IMMEDIATE')
                yield
        except sqlite3.Error:
            self._failed = True
            raise

    def close(self):
        self._db.close()

    def _notice(self, venue, source_id, kind, detail, at, frame_id=None):
        self._db.execute('INSERT INTO notices(venue,source_id,kind,detail,at,frame_id) VALUES (?,?,?,?,?,?)',
                         (venue, source_id, kind, detail, at, frame_id))

    def notice(self, venue, kind, detail, at, *, source_id='operator'):
        with self._transaction():
            self._notice(venue, source_id, kind, detail, _timestamp(_time(at, 'at')))

    def gap_counts(self, venue, source_id):
        """Count persisted sequence and ID discontinuities for one feed source."""
        counts = dict(self._db.execute(
            "SELECT n.kind, COUNT(*) FROM notices AS n JOIN raw_frames AS f ON f.id=n.frame_id "
            "WHERE f.venue=? AND f.source_id=? AND n.kind IN ('sequence_gap','trade_id_discontinuity') "
            "GROUP BY n.kind", (venue, source_id),
        ))
        return {
            'sequence_gaps': counts.get('sequence_gap', 0),
            'trade_id_discontinuities': counts.get('trade_id_discontinuity', 0),
        }

    def _observe(self, row, frame_id, at):
        key = tuple(row[k] for k in ('source_id', 'venue', 'instrument'))
        prior = self._db.execute('SELECT trade_id,event_at FROM cursors WHERE source_id=? '
                                 'AND venue=? AND instrument=?', key).fetchone()
        current_id = int(row['trade_id'])
        ordered = True
        if prior is not None:
            previous_id = int(prior['trade_id'])
            if current_id < previous_id:
                self._notice(row['venue'], row['source_id'], 'out_of_order', f'trade {current_id} after {previous_id}', at, frame_id)
                ordered = False
            if row['event_at'] < prior['event_at']:
                self._notice(row['venue'], row['source_id'], 'event_time_regression',
                             f"trade {current_id} precedes event time {prior['event_at']}", at, frame_id)
                ordered = False
            if current_id > previous_id + 1:
                kind = 'sequence_gap' if row['sequence'] is not None else 'trade_id_discontinuity'
                self._notice(row['venue'], row['source_id'], kind, f'unobserved ID range {previous_id + 1}..{current_id - 1}',
                             at, frame_id)
        high_id = max(current_id, int(prior['trade_id'])) if prior else current_id
        high_time = max(row['event_at'], prior['event_at']) if prior else row['event_at']
        self._db.execute('INSERT OR REPLACE INTO cursors VALUES (?,?,?,?,?)', (*key, str(high_id), high_time))
        return ordered

    def _put(self, row, received, normalized, frame_id, max_lag_seconds):
        key = tuple(row[name] for name in _IDENTITY)
        prior = self._db.execute('SELECT * FROM trades WHERE ' + _KEY_WHERE, key).fetchone()
        delivery = (normalized, received, frame_id)
        if prior is not None:
            if any(prior[k] != value for k, value in row.items()):
                raise _Conflict(f'conflicting trade {key!r}; prior raw frame {prior["frame_id"]}')
            if delivery < (prior['normalized_at'], prior['received_at'], prior['frame_id']):
                self._db.execute('UPDATE trades SET normalized_at=?, received_at=?, frame_id=? WHERE '
                                 + _KEY_WHERE, (*delivery, *key))
            return 'duplicate'
        row.update(normalized_at=normalized, received_at=received, frame_id=frame_id)
        columns = ','.join(row)
        params = ','.join('?' for _ in row)
        self._db.execute(f'INSERT INTO trades ({columns}) VALUES ({params})', tuple(row.values()))
        ordered = self._observe(row, frame_id, normalized)
        if max_lag_seconds is not None:
            lag = (datetime.fromisoformat(received) - datetime.fromisoformat(row['event_at'])).total_seconds()
            if lag > max_lag_seconds:
                self._notice(row['venue'], row['source_id'], 'stale_on_arrival',
                             f"trade {row['trade_id']} arrived {lag:.6f}s after its event; limit {max_lag_seconds}s",
                             normalized, frame_id)
                return 'stale_trade'
        return 'trade' if ordered else 'out_of_order'

    def ingest(self, venue, raw, received_at, normalized_at, source_id, *, max_lag_seconds=None):
        """Archive one UTF-8 JSON frame. Supply None for the live normalization clock."""
        if max_lag_seconds is not None and (
            type(max_lag_seconds) not in (int, float) or not math.isfinite(max_lag_seconds) or max_lag_seconds < 0
        ):
            raise ValueError('max_lag_seconds must be finite and nonnegative')
        received = _timestamp(_time(received_at, 'received_at'))
        payload = raw.encode('utf-8')
        digest = hashlib.sha256(payload).hexdigest()
        with self._transaction():
            prior = self._db.execute('SELECT status FROM raw_frames WHERE venue=? AND source_id=? '
                                     'AND received_at=? AND payload_sha256=? AND supplied_normalized_at IS ?',
                                     (venue, source_id, received, digest, normalized_at)).fetchone()
            if prior:
                return 'duplicate' if prior['status'] in {'trade', 'stale_trade', 'out_of_order'} else prior['status']
            frame_id = self._db.execute(
                'INSERT INTO raw_frames(venue,source_id,received_at,normalized_at,payload_sha256,payload_zlib,'
                "supplied_normalized_at,status) VALUES (?,?,?,?,?,?,?,'pending')",
                (venue, source_id, received, received, digest, zlib.compress(payload), normalized_at)
            ).lastrowid
            self._db.execute('SAVEPOINT frame_data')
            normalized = None
            try:
                if normalized_at is not None:
                    normalized = _timestamp(_time(normalized_at, 'normalized_at'))
                if normalized is not None and normalized < received:
                    raise _ClockInversion('normalization clock precedes receipt')
                frame = json.loads(raw, parse_float=Decimal, parse_constant=_reject_constant, object_pairs_hook=_object)
                if not isinstance(frame, dict):
                    raise ValueError('frame must be a JSON object')
                rows = decode(venue, frame, received, normalized or received, source_id, f'sqlite:raw_frames:{frame_id}')
                validated = [_trade_fields(parse_record(row).values) for row in rows]
                normalized = normalized or _clock()
                if normalized < received:
                    raise _ClockInversion('normalization clock precedes receipt')
                statuses = {self._put(row, received, normalized, frame_id, max_lag_seconds) for row in validated}
                if venue == 'kraken' and frame.get('channel') == 'status':
                    system = frame['data'][0]['system']
                    status = 'venue_online' if system == 'online' else 'venue_unavailable'
                    self._notice(venue, source_id, status, system, normalized, frame_id)
                elif frame.get('type') == 'snapshot' and venue == 'kraken' and validated:
                    status = 'snapshot'
                else:
                    status = next((s for s in ('trade', 'stale_trade', 'out_of_order', 'duplicate') if s in statuses), 'control')
            except (ValueError, DecimalException, RecursionError) as exc:
                self._db.execute('ROLLBACK TO frame_data')
                status = 'rejected'
                kind = 'conflict' if isinstance(exc, _Conflict) else 'invalid_frame'
                if isinstance(exc, _ClockInversion):
                    kind = 'clock_inversion'
                elif isinstance(exc, SubscriptionError):
                    status = kind = 'subscription_error'
                elif isinstance(exc, ServerShutdown):
                    status = kind = 'server_shutdown'
                normalized = normalized or _clock()
                self._notice(venue, source_id, kind, str(exc), normalized, frame_id)
            self._db.execute('RELEASE frame_data')
            self._db.execute('UPDATE raw_frames SET normalized_at=?, status=? WHERE id=?',
                             (normalized, status, frame_id))
            return status
