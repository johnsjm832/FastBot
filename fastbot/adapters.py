"""Public BTC/USD spot trade frames, decoded without network or clock access."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .records import _time, parse_record


class SubscriptionError(ValueError):
    """The exchange refused the request or acknowledged the wrong subscription."""


class ServerShutdown(ValueError):
    """The exchange requested that the client reconnect."""


def _unsigned(value, name):
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a nonnegative JSON integer")
    return value


def _kraken_amount(value, name):
    # json.loads(..., parse_float=Decimal) preserves the wire value exactly.
    if type(value) not in (int, Decimal):
        raise ValueError(f"Kraken {name} must be an exact JSON number")
    amount = Decimal(value)
    if not amount.is_finite() or amount <= 0:
        raise ValueError(f"Kraken {name} must be finite and positive")
    # Bound the expansion of exponent-form numbers before formatting to fixed point.
    if amount.adjusted() >= 80 or amount.as_tuple().exponent < -78:
        raise ValueError(f"Kraken {name} exceeds v1 decimal precision")
    return format(amount, "f")


def _kraken(frame):
    if "method" in frame and "channel" in frame:
        raise ValueError("ambiguous Kraken method and channel envelope")
    if "error" in frame or frame.get("success") is False:
        raise SubscriptionError("Kraken reported a request error")
    if frame.get("method") == "subscribe":
        result = frame.get("result")
        if (frame.get("success") is not True or not isinstance(result, dict)
                or result.get("channel") != "trade" or result.get("symbol") != "BTC/USD"):
            raise SubscriptionError("Kraken did not acknowledge the BTC/USD trade subscription")
        return []
    if frame.get("channel") == "heartbeat":
        if set(frame) != {"channel"}:
            raise ValueError("malformed Kraken heartbeat")
        return []
    if frame.get("channel") == "status":
        data = frame.get("data")
        if (frame.get("type") != "update" or not isinstance(data, list) or len(data) != 1
                or not isinstance(data[0], dict)
                or data[0].get("system") not in ("online", "maintenance", "cancel_only", "post_only")):
            raise ValueError("invalid Kraken status update")
        return []
    if frame.get("method") == "pong":
        return []
    if frame.get("channel") != "trade" or frame.get("type") not in ("snapshot", "update"):
        raise ValueError("expected a Kraken trade snapshot or update")
    batch = frame.get("data")
    if not isinstance(batch, list) or (not batch and frame["type"] == "update"):
        raise ValueError("invalid Kraken trade batch")

    trades = []
    for item in batch:
        if not isinstance(item, dict) or item.get("symbol") != "BTC/USD":
            raise ValueError("expected a Kraken BTC/USD trade")
        number = _unsigned(item.get("trade_id"), "trade_id")
        side = item.get("side")
        if side not in (None, "buy", "sell"):
            raise ValueError("invalid Kraken taker side")
        trades.append({
            "source_schema": "kraken.ws.v2.trade",
            "event_at": item.get("timestamp"),
            "trade_id": str(number),
            "sequence": number,
            "price": _kraken_amount(item.get("price"), "price"),
            "quantity": _kraken_amount(item.get("qty"), "qty"),
            "side_convention": "taker_side",
            "raw_side": side,
        })
    return trades


def _binance(frame, received_at):
    if "code" in frame or "error" in frame:
        raise SubscriptionError("Binance.US reported a request error")
    if "result" in frame:
        if frame["result"] is not None or type(frame.get("id")) is not int or frame["id"] < 0:
            raise SubscriptionError("invalid Binance.US subscription acknowledgement")
        return []
    if "stream" in frame:
        data = frame.get("data")
        if not isinstance(data, dict):
            raise ValueError("invalid Binance.US combined payload")
        if frame["stream"] == "!serverShutdown" and data.get("e") == "serverShutdown":
            raise ServerShutdown("Binance.US announced a server shutdown")
        if frame["stream"] != "btcusd@trade":
            raise ValueError("expected the Binance.US btcusd@trade stream")
        frame = data
    if frame.get("e") == "serverShutdown":
        raise ServerShutdown("Binance.US announced a server shutdown")
    if frame.get("e") != "trade" or frame.get("s") != "BTCUSD":
        raise ValueError("expected a Binance.US BTCUSD raw trade")
    # T is the trade clock; E is the exchange's message creation clock.
    millis = _unsigned(frame.get("T"), "T")
    try:
        instant = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=millis)
    except OverflowError as exc:
        raise ValueError("Binance.US trade time exceeds the v1 timestamp range") from exc
    if "E" in frame:
        published = _unsigned(frame["E"], "E")
        receipt = _time(received_at, "received_at")
        delta = receipt - datetime(1970, 1, 1, tzinfo=timezone.utc)
        receipt_ms = delta // timedelta(milliseconds=1)
        if not millis <= published <= receipt_ms:
            raise ValueError("expected event_at <= publication time <= received_at")
    return [{
        "source_schema": "binance_us.ws.trade",
        "event_at": instant.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "trade_id": str(_unsigned(frame.get("t"), "t")),
        "sequence": None,
        "price": frame.get("p"),
        "quantity": frame.get("q"),
        "side_convention": "buyer_is_maker",
        "raw_side": frame.get("m"),
    }]


def decode(venue: str, frame: dict, received_at: str, normalized_at: str,
           source_id: str, raw_ref: str) -> list[dict]:
    """Return F1 input rows, preserving deliveries for the store's duplicate checks.

    Pass raw JSON decoded with parse_float=Decimal. Control frames yield an empty
    list. A malformed trade or invalid clock rejects the entire frame.
    """
    if not isinstance(frame, dict):
        raise ValueError("expected a JSON object")
    if venue == "kraken":
        trades = _kraken(frame)
    elif venue == "binance_us":
        trades = _binance(frame, received_at)
    else:
        raise ValueError("unsupported trade venue")
    for row in trades:
        row.update(schema_version=1, kind="trade", venue=venue, instrument="BTC/USD",
                   source_id=source_id, raw_ref=raw_ref, received_at=received_at,
                   normalized_at=normalized_at,
                   quality_flags=["unknown_aggressor_side"] if row["raw_side"] is None else [])
        parse_record(row)
    return trades
