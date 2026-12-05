# Capacity, retention and cost

**Decision.** An always-on worker capturing two permitted BTC spot trade feeds plus the relevant prediction-market quotes could fit the $10–$30 monthly infrastructure target. The light scenario below costs about $10/month on Railway. A busier scenario with spot depth costs about $38/month before paid data or oracle access. Commercial data rights could dominate either estimate. Use local fixtures in F1. Reprice after a rights-cleared capture in F2. F0 incurred no hosting or subscription charges.

## How much data arrives?

**Observed on December 4, 2026, US Central time.** Three small, unauthenticated REST responses provided scale examples. The two recent-trade responses carried HTTP dates of December 5, 02:38:08 UTC. Kraken returned 100 XBT/USD trades spanning 19.148 seconds and Coinbase Exchange returned 100 BTC-USD trades spanning 0.285 seconds. Counting the 99 intervals gives approximately 5.17 and 348 trades/s respectively, over very different windows. At 02:38:20 UTC, Kraken's ticker returned 478,803 trades in the trailing 24 hours, or 5.54/s averaged across that day. These observations establish variability. They cannot establish the two-feed steady rate, the WebSocket frame rate, measured network latency or downstream usage rights. A new request returns a different window. Only aggregate counts and times appear here. [Kraken ticker schema](https://docs.kraken.com/api-reference/market-data/get-ticker-information) · [Kraken ticker request](https://api.kraken.com/0/public/Ticker?pair=XBTUSD) · [Kraken recent trades](https://docs.kraken.com/api-reference/market-data/get-recent-trades) · [Coinbase recent trades](https://docs.cdp.coinbase.com/api-reference/exchange-api/rest-api/products/get-product-trades)

**Sizing assumptions.** Combined rates below apply across permitted venues. A record means one logical trade, quote/book update or changed price level. A wire frame may contain many records. Prorate the frame envelope across records. The middle column models *uncompressed application input* before transport overhead. Compressed raw bytes include the original frame and local timing/provenance envelope apportioned across its records. The Parquet estimate includes numeric values, IDs, source, event time, receipt time and validity fields. Dictionary encoding and batch size will affect both storage estimates.

| Record class | Input bytes/record | Compressed raw bytes/record | Compressed Parquet bytes/record |
|---|---:|---:|---:|
| Spot trade | 300 | 90 | 48 |
| Prediction-market quote/book update | 400 | 120 | 80 |
| Optional spot L2 price-level change | 160 | 48 | 32 |

| Scenario assuming continuous operation | Light | Busy with spot depth |
|---|---:|---:|
| Spot trades/s across two feeds | 25 | 100 |
| Prediction-market updates/s across subscribed assets | 10 | 50 |
| Additional spot L2 changes/s | 0 | 150 |
| Spot transactions/day | 2,160,000 | 8,640,000 |
| All records/day | 3,024,000 | 25,920,000 |
| Uncompressed input GB/day | 0.994 | 6.394 |
| Input Mbit/s before transport overhead | 0.092 | 0.592 |
| Compressed raw GB/day | 0.298 | 1.918 |
| Normalized Parquet GB/day | 0.173 | 1.175 |
| Raw + normalized GB produced per 30 days | 14.13 | 92.79 |
| Seven days raw + 90 days normalized, steady-state GB | 17.64 | 119.18 |

Calculate daily GB by summing records/s × bytes/record × 86,400 / 1,000,000,000 across classes. Rates, compression ratios and record sizes are assumptions. Price precision, token-ID length, full book snapshots on reconnect, frequent contract rollovers, TLS and retransmission could materially change the result. A fee/reference feed, discovery, heartbeats, feature tables and audit logs need separate metering. Limit discovery by interval and subscription by eligible contract assets. Deduplicate requests, rate-limit reconnects and respect endpoint-specific limits. [Spot source limits](SPOT_DATA.md) · [Prediction-market discovery and data](PREDICTION_MARKETS.md)

## Retention and replay

| Data class | Proposed handling, conditional on rights |
|---|---|
| Raw trades, oracle and market frames | Write segmented compressed original messages with receipt times, sequences and reconnect/checkpoint events. Acknowledge archived segments only after verifying size and hash. Keep a seven-day rolling diagnostic copy. Pin the raw inputs for evaluated experiments before expiry where permitted. |
| Normalized transactions, book events and snapshots | Partition Parquet by source, instrument and UTC date, close files in bounded batches, and compact off the live ingest path. Start with a 90-day rolling window. Replay from a validated book snapshot across a contiguous series of deltas. |
| Prediction definitions, rule versions, quotes and outcomes | Preserve observed rule revisions, side/token maps, official result and publication/retrieval times, and the book covering scored decisions. Pin these with the dataset manifest. An exchange print cannot restore a missing quote or oracle source. |
| Features, forecasts and scientific records | Keep versioned feature definitions and vectors, decision-time input references, model/config hashes, train/test splits, exclusions, results and negative runs for the life of the finding, subject to rights. Recompute incidental caches. |
| Operational state, logs and backups | Use SQLite for checkpoints, decisions and paper journals. Keep routine diagnostics on a short rotation, e.g. 14 days, and pin incident and gap records to affected runs. Schedule consistent backups and test a restore including journal integrity and dataset hashes. Provider volume snapshots cover only that volume. |

Notify before a retention change. Keep the dataset, permitted subset, or exact coverage and reason for expiry in the manifest. A hash establishes identity but cannot recreate deleted data. A normalized-only archive supports replay of stored schema and receipt times. Revalidating the raw parser needs the original input or a legally re-obtainable, identical copy. When rights prohibit retaining a necessary input, record that experiment's reproducibility limit and exclude it from claims that require raw replay. Permanent pins accumulate above the rolling estimate. Recalculate storage per admitted study.

## Railway costs and operational limits

**Published rates reviewed December 4, 2026.** Railway lists RAM at $10/GB-month, CPU at $20/vCPU-month, service egress at $0.05/GB, and volumes at $0.15/GB-month of used storage. Hobby's $5 and Pro's $20 monthly base count toward metered usage. Volumes default to 5 GB on Hobby and 50 GB on Pro. A service with a volume supports one mounted volume and a single active deployment. Redeployments create a collection gap. Persistent volumes are needed for the local ledger and upload spool. [Pricing and included usage](https://docs.railway.com/pricing) · [Plan details](https://docs.railway.com/pricing/plans) · [Volume limits and redeployments](https://docs.railway.com/volumes/reference)

Railway bills incremental volume backups at the volume rate. Daily, weekly and monthly backup schedules retain copies for 6, 27 and 89 days respectively. Private buckets cost $0.015/GB-month with free operations and bucket egress. Uploading from the worker to a bucket counts as **service** egress. Railway rounds fractional average bucket GB-months up. These scenarios reserve integer GB-months for the bucket. A provider-held backup shares the provider and account failure domain. For important releases also maintain a rights-permitted, tested independent copy and price its transfer and destination separately. [Volume backups](https://docs.railway.com/volumes/backups) · [Bucket billing](https://docs.railway.com/storage-buckets/billing)

| Monthly assumption and USD estimate | Light capture, Hobby | Busier capture with L2, Pro |
|---|---:|---:|
| Mean resident RAM | 0.60 GB → $6.00 | 2.00 GB → $20.00 |
| Mean consumed CPU | 0.12 vCPU → $2.40 | 0.50 vCPU → $10.00 |
| Average used hot volume incl. spool and SQLite | 2 GB → $0.30 | 10 GB → $1.50 |
| Incremental volume backups | 0.5 GB → $0.075 | 2 GB → $0.30 |
| Archive incl. rolling data and modest pin/metadata allowance | 20 GB → $0.30 | 125 GB → $1.875 |
| Monthly outbound uploads plus control/other traffic | 16 GB → $0.80 | 96 GB → $4.80 |
| **Estimated metered monthly total, rounded** | **$9.88** | **$38.48** |

Use the greater of the applicable plan floor and total usage under these assumptions. The scenarios assume 30 days, one continuous worker, a private archive at steady state, and a local or on-demand research client. Upload volumes include raw and normalized batches once. Partial months ramp disk occupancy. Added users, retransmits, long-lived study pins, and off-provider backup can increase the bill. A separate dashboard averaging 0.25 GB and 0.05 vCPU adds about $3.50/month before egress. A 10-hour offline research job averaging 2 GB and 2 vCPU would use about $0.83 at the listed monthly rates over 720 hours. Budget $0 for LLM inference, optional monitoring subscriptions, Simmer and paid market data in this **infrastructure-only design** because those services are excluded from the worker. Obtain written terms, access and pricing before adding a licensed feed, a benchmark service or oracle history. The full research budget remains open. Taxes and operator time are excluded.

## Capacity test for a later phase

1. Start locally with two authorized spot feeds and one eligible contract family. Collect a full 24-hour profile, then repeat across a week including a volatile period. Measure by source and second/minute the number of trades, frames, changed levels, snapshot bytes, incoming/outgoing bytes, compression ratio, CPU, RSS, queue high-water marks, flush latency, disk growth and sequence gaps. Separately count rejected/late records and contract turnover. Do not replace absent busy periods with synthetic traffic in reported live percentiles.
2. Trial one core with 1 GB RAM for the light collector and 2 cores with 3 GB for the busy profile. These are **test allocations**. Billed means above are separate hypotheses. Give the writer bounded queues measured in bytes as well as items. Replay a 60-second, 10× light-rate burst and a separate 500 spot trades/s burst with reconnect snapshots. Measure queue recovery and I/O during concurrent archive flush. Provision initial network headroom of at least 10× the assumed mean (roughly 1 or 6 Mbit/s), then size from measured burst traffic and archive uploads.
3. Record p50/p95/p99 of socket receipt to durable journal, valid book, feature completion and forecast write, plus final decision age. Track clock uncertainty. Exchange-event-to-local-receipt lag also includes upstream buffering and clock differences. Reject stale or incomplete inputs by a predeclared maximum age. An outage or a restarted collector must produce explicit gap markers and suppress affected forecasts. Original decision-time availability cannot be recovered by historical downloads.
4. Verify that the hot volume survives a plausible archive outage with room for compaction, SQLite WAL and resynchronization. Reserve at least 25% free space. At the light write rate, 3 GB of usable spool alone would cover approximately 6.4 days; competing data, overhead and higher traffic reduce that window. Alert well before exhaustion, suspend affected collection or pricing decisions explicitly, and preserve committed data. Reconcile object counts and manifest hashes after restart. Run at least one restore before claiming recoverability.
5. Before any authorized cloud trial, select a permitted region, check outbound TLS/WebSocket reachability, heartbeat and reconnect behavior, disable worker sleep, and test 24-hour continuous operation including redeployment. Retain prior measurements, set a spending alert below the approved budget and record the observation gap if a hard cap shuts the worker down. Reprice each feed and storage tier from the measured run. [Railway regions](https://docs.railway.com/deployments/regions) · [Railway cost controls](https://docs.railway.com/pricing/cost-control)
