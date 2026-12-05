# Offline replay fixture

[synthetic.json](../fixtures/synthetic.json) contains a fictional five-minute BTC/USD contract, two distinct spot trades, one quote, and the final outcome. All records use the `synthetic` source permission. The venue names exercise different field conventions with invented prices, identifiers, and timestamps.

Run the replay from the project root.

```sh
python3 -m fastbot
```

The replay reports one duplicate and five distinct records. The repeated Kraken trade collapses to one aggressive buy. The Coinbase trade reports a maker buy, which maps to an aggressive sell. The quote references the Up token and was normalized before trading closed. The opening and closing benchmark values are equal, and the fictional rule assigns equality to Up.

Replay at times just before and at the outcome's normalization time.

```sh
python3 -m fastbot --as-of 2025-01-01T12:05:20Z
python3 -m fastbot --as-of 2025-01-01T12:05:21Z
```

The final outcome first appears in the second replay. The source finalized it at `12:05:02Z`, local receipt occurred at `12:05:20Z`, and normalization completed at `12:05:21Z`.

## Schema v1

A replay file is a JSON array. Each object carries its kind, integer schema version, declared source, venue, source schema, raw record reference, and three UTC timestamps. The fixture assumes synchronized clocks and enforces event time ≤ receipt time ≤ normalization time. Strings ending in `Z` support up to six fractional-second digits. Future adapters need explicit clock-skew handling before using this rule with exchange data. Prices and sizes use fixed-point decimal strings.

| Kind | Identity within venue | What replay checks |
| --- | --- | --- |
| Trade | Instrument and venue trade ID | BTC/USD units, positive price and quantity, and venue-specific side convention. A missing side stays unknown. |
| Quote | Contract, token and quote ID | Two-sided prices, positive displayed sizes, book synchronization flag and token membership. |
| Contract | Contract ID | Named benchmark, rule version, distinct tokens, tie rule, trading cutoff and five- or fifteen-minute window. |
| Outcome | Contract ID and revision | Final binary outcomes have an official side. Pending, disputed, void and fractional outcomes are recorded separately. |

The CLI counts all validated observations available at the requested instant. For research code, `Replay.inputs_as_of` separates input records from labels and filters unsynchronized quotes. `Replay.labels_as_of` selects the latest observed revision for each known contract and returns only final binary labels. `reference_side` computes a diagnostic from the recorded benchmark values and tie rule. The venue's official side supplies the label.

Repeated deliveries of one identity retain the earliest normalized observation. Conflicting payloads under one identity invalidate the fixture. Validation covers the complete local file before a cutoff view is produced. This small in-memory replay is intended for schema and timing tests.
