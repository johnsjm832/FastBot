# Python runtime modules

- [__init__.py](__init__.py) — Package entry.
- [__main__.py](__main__.py) — Offline replay CLI using configuration and records.
- [config.py](config.py) — Offline settings and source-specific grants.
- [records.py](records.py) — Versioned records, as-of inputs and revised official labels.
- [adapters.py](adapters.py) — Venue frames to normalized trade records.
- [store.py](store.py) — Transactional SQLite raw frames, trades, cursors and notices.
- [stream.py](stream.py) — Concurrent feed connections, reconnects and transport health.
- [capture.py](capture.py) — Local fixture ingestion and authorized public capture CLI.
