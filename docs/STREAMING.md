# Phase F2 • BTC/USD spot trades

The collector accepts trade messages from the Kraken v2 BTC/USD channel and the Binance.US BTCUSD raw trade stream. Each adapter emits the versioned F1 spot schema. Kraken publishes taker side; Binance.US publishes whether the buyer was the maker. On Binance.US, `m=true` maps to an aggressive sell. BTC/USD excludes BTC/USDT. See the [Kraken trade specification](https://docs.kraken.com/api/docs/websocket-v2/trade/) and [Binance.US stream specification](https://github.com/binance-us/binance-us-api-docs/blob/master/web-socket-streams.md#trade-streams).

## Verify locally

From the repository root, run the commands below. The JSONL fixture uses invented observations from both venues. It includes an overlapping snapshot and update and a jump in Kraken trade IDs. Repeating the replay exercises restart deduplication.

```sh
python3 -m unittest discover -s tests -v
python3 -m fastbot.capture replay --db local.sqlite
python3 -m fastbot.capture replay --db local.sqlite
```

The database keeps compressed wire payloads, normalized trade rows, per-source cursors and diagnostic notices. Use a fresh database for an independent run. Inspect the archive from Python, for example:

```python
import sqlite3

with sqlite3.connect("local.sqlite") as db:
    print(db.execute("SELECT venue, COUNT(*) FROM trades GROUP BY venue").fetchall())
    print(db.execute("SELECT venue, kind, COUNT(*) FROM notices GROUP BY venue, kind").fetchall())
```

The storage format is SQLite for this single-writer pilot. One transaction couples the frame and its disposition with accepted trades and cursor changes. Preserve the database, using SQLite's consistent backup interface, when auditing a run. A new receipt of the same payload consumes archive space. Replaying the identical timestamped delivery is idempotent. No automatic retention policy has been chosen. A recorded gap marks incomplete coverage; a subsequent connection cannot establish recovery of missing observations.

Journal version 2 includes the supplied normalization timestamp in each replay delivery key. Distinct supplied times are validated independently, including inverted and malformed times. A live delivery records a null supplied timestamp and samples its own clock after normalization. The canonical trade retains the earliest valid observation.

The earlier pilot journal (SQLite `PRAGMA user_version=1`) omitted the supplied clock, so its rows cannot identify every omitted replay delivery. Keep this archive available for SQL inspection. For a corrected replay, pass a new path to `--db` and reingest the original JSONL envelopes. Use a new path for future live captures as well.

## Operator-run public-feed validation

Collecting and retaining observations requires source-specific rights for the operator, intended use and region. Record references to those rights in a local copy of `config/capture.example.toml`. An entry is an operator attestation. It cannot establish licensing, trading eligibility, or rights for model training. The example grants no access. The F1 synthetic replay manifest is separate.

For an authorized local session, the optional transport dependency is `websockets==16.0` (BSD-3-Clause, no declared runtime dependencies). The installed distribution was inspected for version, license and dependency metadata. Offline ingestion uses Python's standard library. [Upstream library](https://github.com/python-websockets/websockets)

```sh
python3 -m pip install -r requirements-stream.txt
python3 -m fastbot.capture live --permissions capture.local.toml --db observations.sqlite --seconds 30
```

Check the per-venue status, rejected frames, feed silence, disconnects, gaps and duplicates. Verify both aggressor directions against permitted representative messages. Measure arrival lag and normalization lag separately. Future source timestamps are rejected under the F1 clock policy; repeated rejections warrant investigation of clock synchronization. A quiet market may have no trades even with a healthy connection. Duration and a clean exit alone do not certify completeness or latency. Validate the capture region, terms, disk growth and restart behavior before any continuous collection.

## Interpreting diagnostics

The receipt timestamp is when the application dequeues a complete WebSocket message. OS, library and scheduling delays precede it. The live normalization clock is taken after decoding and validation. UTC clocks support comparison across processes; monotonic deadlines bound connection attempts and trade silence. Retries use capped backoff and jitter. Each venue reconnects independently, while a SQLite failure stops the run. SQLite writes are synchronous, so disk stalls can delay both feeds. A load test is necessary before setting production timing budgets.

Kraken supplies a per-book sequence number. A jump is recorded as a sequence gap. Binance.US supplies a trade ID; an ID jump is recorded separately because its continuity is unverified. A duplicate delivery, heartbeat or historical snapshot cannot demonstrate new trade activity. A resumed feed does not erase earlier gap notices. Check source IDs when querying the archive: synthetic replay and authorized capture use different provenance.

In one local synthetic check on the pre-review v1 journal, 1,000 distinct single-trade Binance.US frames were written sequentially to a new SQLite file with full synchronous commits. Time inside ingest totaled 1.52 seconds, with median 1.38 ms, p95 2.05 ms and p99 4.60 ms. The file occupied 794,624 bytes, contained 1,000 trades and passed SQLite integrity checking. This single Codex workspace run excluded WebSocket transport and used repeated frame shapes and fixed clocks. Disk latency, burst rates, compression and contention must be measured again on the intended host.

The report separates current feed health from historical coverage. A Kraken sequence gap is evidence of missing sequence values during capture. A Binance.US trade-ID discontinuity is a diagnostic whose meaning requires venue confirmation. Delayed trades are kept for audit; a stale delivery does not show that a live feed caught up. A Kraken non-online status is archived by its announced state. Monitor the status stream and a timely new trade before treating the venue as recovered. [Kraken system status](https://docs.kraken.com/api/docs/websocket-v2/status/)

A completed run measures transport and qualifying activity over a bounded window. The last trade can age between ingestion and a later decision. Any future consumer must recheck event age at its own decision timestamp, along with gap coverage for its feature window.
