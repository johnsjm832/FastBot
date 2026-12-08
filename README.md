# FastBot

FastBot is a research project for short-duration Bitcoin prediction markets. The offline foundation provides a local replay of synthetic trades, quotes, contract rules and outcomes. It tracks when each observation became available so that later phases can test forecasts against official settlements.

Phase F2 adds a bounded BTC/USD trade collector with separate Kraken and Binance.US adapters, a local SQLite archive and an offline wire-format replay. [Streaming and validation](docs/STREAMING.md)

## Run the offline foundation

From the repository root, use Python 3.11 or newer. Offline replay and the core tests use the standard library, including `tomllib`, `decimal` and `unittest`. There are no packages to install.

```sh
python3 -m fastbot
python3 -m unittest discover -s tests -v
```

Use `python3 -m fastbot --help` for local file options and the point-in-time cutoff. The command checks the offline configuration and each record's declared source permission, validates the fixture, and prints a JSON summary. A source ID identifies a declared fixture origin. A real source will need independent licensing and provenance verification before ingestion.

- [Synthetic fixture and replay example](docs/FIXTURES.md)
- [Phase plan and long-term requirements](docs/MASTER_SPECIFICATION.md)
- [Research protocol](docs/RESEARCH_PROTOCOL.md)
- [Capacity and cost](docs/CAPACITY_AND_COST.md)
- [Feasibility, architecture and security](docs/FEASIBILITY.md)
- [Independent F0–F2 review](docs/F0-F2_REVIEW.md)
- [Peer review cadence](AGENTS.md)

For development assignments, start with the [agent instructions](AGENTS.md) and [current project state](development/STATE.md).
