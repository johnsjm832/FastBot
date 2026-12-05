"""Strict v1 synthetic market records and deterministic, point-in-time replay."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
import re
from types import MappingProxyType
from typing import Mapping


_COMMON = frozenset(
    "schema_version kind source_id venue source_schema raw_ref event_at received_at normalized_at".split()
)
_FIELDS = {
    "trade": "instrument trade_id price quantity sequence side_convention raw_side quality_flags",
    "quote": "contract_id token_id quote_id bid ask bid_size ask_size synchronized",
    "contract": "contract_id title rule_version benchmark start_at end_at trading_cutoff_at up_token down_token tie_side",
    "outcome": "contract_id revision status official_side open_reference close_reference finalized_at",
}
_IDENTIFIERS = {
    "trade": ("instrument", "trade_id"),
    "quote": ("contract_id", "token_id", "quote_id"),
    "contract": ("contract_id",),
    "outcome": ("contract_id", "revision"),
}
_CONVENTIONS = {"kraken": "taker_side", "coinbase": "maker_side", "binance_us": "buyer_is_maker"}
_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z")
_DECIMAL = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")
_KIND_ORDER = {"contract": 0, "trade": 1, "quote": 2, "outcome": 3}
_DELIVERY_FIELDS = {"received_at", "normalized_at", "raw_ref"}


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{name} must be a nonempty string without surrounding whitespace")
    return value


def _time(value, name):
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        raise ValueError(f"{name} must be a UTC timestamp ending in Z with at most microsecond precision")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{name} is an invalid UTC timestamp") from exc


def _decimal(value, name, *, positive=False, probability=False):
    if not isinstance(value, str) or len(value) > 80 or not _DECIMAL.fullmatch(value):
        raise ValueError(f"{name} must be an unsigned fixed-point decimal string of at most 80 characters")
    number = Decimal(value)
    if (positive and number == 0) or (probability and number > 1):
        raise ValueError(f"{name} is out of range")
    return number


def _choice(value, name, choices):
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{name} must be one of {', '.join(sorted(choices))}")
    return value


def _trade(v):
    if v["instrument"] != "BTC/USD":
        raise ValueError("v1 trade instrument must be BTC/USD")
    _text(v["trade_id"], "trade_id")
    expected = _CONVENTIONS.get(v["venue"])
    if expected is None or v["side_convention"] != expected:
        raise ValueError("unsupported venue or incompatible side_convention")
    sequence = v["sequence"]
    if sequence is not None and (type(sequence) is not int or sequence < 0):
        raise ValueError("sequence must be a nonnegative integer or null")
    flags = v["quality_flags"]
    if not isinstance(flags, list):
        raise ValueError("quality_flags must be a list of strings")
    flags = {_text(flag, "quality flag") for flag in flags}
    raw = v["raw_side"]
    if raw is None:
        side = "unknown"
        flags.add("unknown_aggressor_side")
    elif expected == "buyer_is_maker":
        if type(raw) is not bool:
            raise ValueError("buyer_is_maker requires a boolean or null")
        side = "sell" if raw else "buy"
    else:
        _text(raw, "raw_side")
        side = _choice(raw.lower(), "raw_side", {"buy", "sell"})
        if expected == "maker_side":
            side = {"buy": "sell", "sell": "buy"}[side]
    v["quality_flags"] = tuple(sorted(flags))
    v["aggressor_side"] = side
    v["price"] = _decimal(v["price"], "price", positive=True)
    v["quantity"] = _decimal(v["quantity"], "quantity", positive=True)
    with localcontext() as context:
        context.prec = 160
        v["notional"] = v["price"] * v["quantity"]
    v.update(market_type="spot", base_unit="BTC", quote_unit="USD")


def _quote(v):
    for name in ("contract_id", "token_id", "quote_id"):
        _text(v[name], name)
    if type(v["synchronized"]) is not bool:
        raise ValueError("synchronized must be boolean")
    for name in ("bid", "ask"):
        v[name] = _decimal(v[name], name, probability=True)
    for name in ("bid_size", "ask_size"):
        v[name] = _decimal(v[name], name, positive=True)
    if v["bid"] > v["ask"]:
        raise ValueError("bid exceeds ask")


def _contract(v):
    for name in ("contract_id", "title", "rule_version", "benchmark", "up_token", "down_token"):
        _text(v[name], name)
    for name in ("start_at", "end_at", "trading_cutoff_at"):
        v[name] = _time(v[name], name)
    if v["end_at"] - v["start_at"] not in (timedelta(minutes=5), timedelta(minutes=15)):
        raise ValueError("contract interval must be five or fifteen minutes")
    if not v["start_at"] < v["trading_cutoff_at"] <= v["end_at"]:
        raise ValueError("trading_cutoff_at is outside the contract interval")
    if v["up_token"] == v["down_token"]:
        raise ValueError("contract tokens must be distinct")
    _choice(v["tie_side"], "tie_side", {"up", "down"})


def _outcome(v):
    _text(v["contract_id"], "contract_id")
    if type(v["revision"]) is not int or v["revision"] < 1:
        raise ValueError("revision must be a positive integer")
    status = _choice(v["status"], "status", {"pending", "disputed", "void", "fractional", "final"})
    if status == "final":
        _choice(v["official_side"], "official_side", {"up", "down"})
    elif v["official_side"] is not None:
        raise ValueError("only a final binary outcome has an official_side")
    if status in {"pending", "disputed"}:
        if v["finalized_at"] is not None:
            raise ValueError("pending and disputed outcomes require null finalized_at")
    else:
        v["finalized_at"] = _time(v["finalized_at"], "finalized_at")
        if v["finalized_at"] > v["event_at"]:
            raise ValueError("finalized_at cannot follow outcome event_at")
    for name in ("open_reference", "close_reference"):
        if v[name] is not None:
            v[name] = _decimal(v[name], name, positive=True)


@dataclass(frozen=True)
class Record:
    kind: str
    values: Mapping

    @property
    def identity(self):
        return (self.kind, self.values["venue"], *(self.values[k] for k in _IDENTIFIERS[self.kind]))

    @property
    def contract_key(self):
        return (self.values["venue"], self.values["contract_id"])


def parse_record(row: dict) -> Record:
    """Validate a single JSON object. Joins and duplicate checks occur during replay."""
    if not isinstance(row, dict):
        raise ValueError("record must be an object")
    if type(row.get("schema_version")) is not int or row["schema_version"] != 1:
        raise ValueError("schema_version must be integer 1")
    kind = _choice(row.get("kind"), "kind", _FIELDS)
    expected = _COMMON.union(_FIELDS[kind].split())
    if set(row) != expected:
        extra, missing = set(row) - expected, expected - set(row)
        raise ValueError(f"{kind} fields differ: extra={sorted(map(str, extra))}, missing={sorted(missing)}")
    values = dict(row)
    for name in ("source_id", "venue", "source_schema", "raw_ref"):
        _text(values[name], name)
    for name in ("event_at", "received_at", "normalized_at"):
        values[name] = _time(values[name], name)
    if not values["event_at"] <= values["received_at"] <= values["normalized_at"]:
        raise ValueError("expected event_at <= received_at <= normalized_at")
    {"trade": _trade, "quote": _quote, "contract": _contract, "outcome": _outcome}[kind](values)
    return Record(kind, MappingProxyType(values))


def reference_side(contract: Record, outcome: Record):
    """Diagnostic implied by the recorded references. Official labels use official_side."""
    if contract.kind != "contract" or outcome.kind != "outcome" or contract.contract_key != outcome.contract_key:
        raise ValueError("reference comparison requires a matching contract and outcome")
    opening, closing = outcome.values["open_reference"], outcome.values["close_reference"]
    if opening is None or closing is None:
        return None
    if closing == opening:
        return contract.values["tie_side"]
    return "up" if closing > opening else "down"


@dataclass(frozen=True)
class Replay:
    records: tuple[Record, ...]
    duplicate_count: int

    def as_of(self, cutoff: str) -> tuple[Record, ...]:
        """Records normalized by the inclusive UTC cutoff, in deterministic availability order."""
        instant = _time(cutoff, "cutoff")
        return tuple(event for event in self.records if event.values["normalized_at"] <= instant)

    def inputs_as_of(self, cutoff: str) -> tuple[Record, ...]:
        """Observed contracts, trades, and synchronized quotes on known contract tokens."""
        observed = self.as_of(cutoff)
        known = {event.contract_key for event in observed if event.kind == "contract"}
        return tuple(
            event for event in observed if event.kind in {"contract", "trade"}
            or (event.kind == "quote" and event.contract_key in known and event.values["synchronized"])
        )

    def labels_as_of(self, cutoff: str) -> dict[tuple[str, str], str]:
        observed = self.as_of(cutoff)
        known = {event.contract_key for event in observed if event.kind == "contract"}
        latest = {}
        for event in observed:
            if event.kind == "outcome" and event.contract_key in known:
                prior = latest.get(event.contract_key)
                if prior is None or prior.values["revision"] < event.values["revision"]:
                    latest[event.contract_key] = event
        return {key: row.values["official_side"] for key, row in latest.items() if row.values["status"] == "final"}


def _order(event):
    v = event.values
    return v["normalized_at"], v["received_at"], _KIND_ORDER[event.kind], event.identity, v["raw_ref"]


def replay_records(rows: list[dict]) -> Replay:
    if not isinstance(rows, list):
        raise ValueError("replay requires a list of records")
    unique = {}
    duplicates = 0
    for row in rows:
        event = parse_record(row)
        prior = unique.get(event.identity)
        if prior is not None:
            if any(event.values[k] != prior.values[k] for k in event.values if k not in _DELIVERY_FIELDS):
                raise ValueError(f"conflicting duplicate record {event.identity!r}")
            duplicates += 1
            if _order(prior) <= _order(event):
                continue
        unique[event.identity] = event
    records = tuple(sorted(unique.values(), key=_order))
    contracts = {r.contract_key: r for r in records if r.kind == "contract"}
    for event in records:
        if event.kind not in {"quote", "outcome"}:
            continue
        contract = contracts.get(event.contract_key)
        if contract is None:
            raise ValueError(f"unknown contract {event.contract_key!r}")
        v, c = event.values, contract.values
        if event.kind == "quote" and v["token_id"] not in (c["up_token"], c["down_token"]):
            raise ValueError("quote token does not belong to its contract")
        if event.kind == "outcome" and v["status"] in {"final", "fractional"} and v["finalized_at"] < c["end_at"]:
            raise ValueError("payout finalized before contract end")
    return Replay(records, duplicates)
