"""Bounded read-only collection from public BTC/USD WebSocket trade feeds."""

import asyncio
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import partial
import json
import math
import random

from fastbot.config import require_grants


_ENDPOINTS = {
    "kraken": "wss://ws.kraken.com/v2",
    "binance_us": "wss://stream.binance.us:9443/ws/btcusd@trade",
}
_KRAKEN_SUBSCRIPTION = json.dumps({
    "method": "subscribe",
    "params": {"channel": "trade", "symbol": ["BTC/USD"], "snapshot": False},
    "req_id": 1,
})
_CLOSE_TIMEOUT = 1.0


@dataclass
class _FeedReport:
    status: str = "unavailable"
    attempts: int = 0
    connections: int = 0
    reconnects: int = 0
    messages: int = 0
    trade_frames: int = 0
    stale_trade_frames: int = 0
    rejected_messages: int = 0
    gaps: int = 0
    gap_open: bool = False
    venue_unavailable: bool = False
    last_failure: str | None = None


class _WindowElapsed(Exception):
    pass


class _FeedFailure(Exception):
    def __init__(self, kind, detail, *, terminal=False):
        super().__init__(detail)
        self.kind = kind
        self.terminal = terminal


def _utc_now():
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _public_connector():
    try:
        from websockets.asyncio.client import connect
        from websockets.exceptions import InvalidStatus, WebSocketException
    except ImportError as exc:
        raise ValueError("Live collection requires the dependencies in requirements-stream.txt") from exc

    class DirectConnection(connect):
        # Keep every opening handshake on the configured public endpoint.
        def process_redirect(self, exc):
            return exc

    async def open_socket(endpoint):
        try:
            return await DirectConnection(
                endpoint, proxy=None, compression=None, open_timeout=None,
                ping_interval=15, ping_timeout=5, close_timeout=_CLOSE_TIMEOUT / 2,
                max_queue=16, max_size=256 * 1024,
            )
        except InvalidStatus as exc:
            status = exc.response.status_code
            raise _FeedFailure(
                "connect_error", f"WebSocket handshake returned HTTP {status}",
                terminal=status < 500 and status != 408,
            ) from exc

    return open_socket, (OSError, WebSocketException)


async def _bounded(awaitable, until, deadline, errors, kind, *, watching_trades=False):
    timer = asyncio.timeout_at(until)
    try:
        async with timer:
            return await awaitable
    except errors as exc:
        if timer.expired():
            if until == deadline:
                raise _WindowElapsed from exc
            if watching_trades:
                raise _FeedFailure("stale", "No new eligible trade frame within the stale interval") from exc
        raise _FeedFailure(kind, type(exc).__name__) from exc


def _mark_gap(notice, report, reason, at):
    report.last_failure = reason
    if not report.gap_open:
        notice("gap", f"Possible trade coverage loss after {reason}", at)
        report.gap_open = True
        report.gaps += 1


async def _receive(socket, ingest, notice, report, deadline, stale_after, errors):
    loop = asyncio.get_running_loop()
    stale_at = loop.time() + stale_after
    while loop.time() < deadline:
        if loop.time() >= stale_at:
            raise _FeedFailure("stale", "No new eligible trade frame within the stale interval")
        raw = await _bounded(
            socket.recv(), min(deadline, stale_at), deadline, errors,
            "receive_error", watching_trades=True,
        )
        received_at, received_tick = _utc_now(), loop.time()
        if received_tick >= deadline:
            break
        report.messages += 1
        if isinstance(raw, str):
            kind = ingest(raw, received_at)
            if kind == "trade" and not report.venue_unavailable:
                report.trade_frames += 1
                stale_at = received_tick + stale_after
                if report.gap_open:
                    notice("resumed", "Eligible trade delivery resumed", _utc_now())
                    report.gap_open = False
            elif kind == "rejected":
                report.rejected_messages += 1
                _mark_gap(notice, report, "rejected_frame", received_at)
            elif kind == "stale_trade":
                report.stale_trade_frames += 1
                _mark_gap(notice, report, "stale_trade", received_at)
            elif kind == "venue_unavailable":
                report.venue_unavailable = True
                _mark_gap(notice, report, "venue_unavailable", received_at)
            elif kind == "venue_online":
                report.venue_unavailable = False
            elif kind == "subscription_error":
                report.rejected_messages += 1
                raise _FeedFailure("subscription_error", "Public trade subscription rejected", terminal=True)
            elif kind == "server_shutdown":
                raise _FeedFailure("server_shutdown", "Venue announced a server shutdown")
        else:
            report.rejected_messages += 1
            notice("unexpected_frame", "Expected a WebSocket text message", received_at)
            _mark_gap(notice, report, "unexpected_frame", received_at)
        # A busy socket can have another message already queued. Give peers a turn.
        await asyncio.sleep(0)


async def _run_feed(store, venue, source_id, deadline, stale_after, connect_timeout, max_retries,
                    backoff_initial, backoff_cap, connector, errors):
    loop = asyncio.get_running_loop()
    report = _FeedReport()
    initial_counts = store.gap_counts(venue, source_id)
    notice = partial(store.notice, venue, source_id=source_id)
    ingest = partial(store.ingest, venue, normalized_at=None, source_id=source_id, max_lag_seconds=stale_after)
    backoff = backoff_initial
    while loop.time() < deadline:
        socket = None
        report.attempts += 1
        try:
            socket = await _bounded(
                connector(_ENDPOINTS[venue]), min(deadline, loop.time() + connect_timeout),
                deadline, errors, "connect_error",
            )
            report.connections += 1
            report.reconnects = report.connections - 1
            notice("connected", f"Public WebSocket opened on attempt {report.attempts}", _utc_now())
            if loop.time() >= deadline:
                break
            if venue == "kraken":
                await _bounded(
                    socket.send(_KRAKEN_SUBSCRIPTION), min(deadline, loop.time() + connect_timeout),
                    deadline, errors, "send_error",
                )
            await _receive(socket, ingest, notice, report, deadline, stale_after, errors)
        except _FeedFailure as exc:
            now = _utc_now()
            notice(exc.kind, str(exc), now)
            _mark_gap(notice, report, exc.kind, now)
            if exc.terminal:
                report.status = "failed"
                break
            if report.attempts > max_retries:
                report.status = "retries_exhausted"
                break
        except _WindowElapsed:
            break
        else:
            break
        finally:
            if socket is not None:
                try:
                    async with asyncio.timeout(_CLOSE_TIMEOUT):
                        await socket.close()
                except errors as exc:
                    notice("close_error", type(exc).__name__, _utc_now())
        delay = min(backoff_cap, backoff * random.uniform(1, 1.1))
        await asyncio.sleep(min(delay, max(0, deadline - loop.time())))
        backoff = min(backoff_cap, backoff * 2)

    if report.trade_frames == 0:
        notice("no_trades", "No eligible live trade frame before collection stopped", _utc_now())
    elif report.status == "unavailable":
        report.status = "ended_unhealthy" if report.gap_open else "completed"
    final_counts = store.gap_counts(venue, source_id)
    return asdict(report) | {kind: count - initial_counts[kind] for kind, count in final_counts.items()}


async def collect(store, venues, *, duration=30.0, stale_after=5.0, max_retries=2,
                  connect_timeout=10.0, backoff_initial=1.0, backoff_cap=8.0,
                  permissions=None, connector=None):
    """Collect from the selected public feeds for one bounded time window.

    The default connector requires capture grants. An injected async connector
    takes an endpoint and returns a socket with async send, recv and close
    methods. Deliveries from injected sockets have synthetic provenance. The
    caller owns the store.
    """
    names = tuple(venues)
    if (not names or any(type(name) is not str or name not in _ENDPOINTS for name in names)
            or len(set(names)) != len(names)):
        raise ValueError("Select one or both supported venues without duplicates")
    for name, value in (
        ("duration", duration), ("stale_after", stale_after), ("connect_timeout", connect_timeout),
        ("backoff_initial", backoff_initial), ("backoff_cap", backoff_cap),
    ):
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be a positive finite number")
    if backoff_initial > backoff_cap:
        raise ValueError("backoff_initial cannot exceed backoff_cap")
    if type(max_retries) is not int or max_retries < 0:
        raise ValueError("max_retries must be a nonnegative integer")
    errors = (OSError,)
    public = connector is None
    if public:
        require_grants(permissions, names)
        connector, errors = _public_connector()
    deadline = asyncio.get_running_loop().time() + duration
    tasks = [asyncio.create_task(_run_feed(
        store, name, name if public else "synthetic", deadline, stale_after, connect_timeout, max_retries,
        backoff_initial, backoff_cap, connector, errors,
    )) for name in names]
    try:
        return dict(zip(names, await asyncio.gather(*tasks)))
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
