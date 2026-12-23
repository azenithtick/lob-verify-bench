from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class Side(str, Enum):
    BID = "BID"
    ASK = "ASK"


QueueState = Dict[Tuple[Side, int], Tuple[Tuple[int, int], ...]]


class EventType(str, Enum):
    ADD = "ADD"
    CANCEL = "CANCEL"
    MODIFY = "MODIFY"
    MARKET = "MARKET"


@dataclass(frozen=True)
class OrderEvent:
    """Single deterministic L3 order book event using fixed-point integer ticks."""

    seq: int
    timestamp_ns: int
    event_type: EventType
    order_id: int
    side: Optional[Side] = None
    price_ticks: Optional[int] = None
    qty: int = 0
    participant_id: int = 0


@dataclass(frozen=True)
class Fill:
    """Exact execution record produced by matching an incoming event against a resting order."""

    seq: int
    timestamp_ns: int
    aggressor_order_id: int
    resting_order_id: int
    aggressor_side: Side
    price_ticks: int
    qty: int
    # Fixed-point fee in micro-ticks (1e-4 of notional ticks): price_ticks * qty * bps
    taker_fee_bps_notional: int
    maker_fee_bps_notional: int


@dataclass(frozen=True)
class BookSnapshot:
    """Deterministic L2 top-of-book and aggregate depth snapshot."""

    seq: int
    best_bid: Optional[int]
    best_ask: Optional[int]
    bid_levels: Tuple[Tuple[int, int], ...]
    ask_levels: Tuple[Tuple[int, int], ...]
    total_resting_qty: int


@dataclass(frozen=True)
class InvariantViolation:
    """Structured failure telemetry entry for deterministic verification."""

    invariant: str
    seq: int
    message: str
    details: Dict[str, Any] = field(default_factory=dict)


@dataclass
class LatencyStats:
    events_processed: int
    total_elapsed_s: float
    events_per_sec: float
    p50_us: float
    p95_us: float
    p99_us: float
    candidate_elapsed_s: float
    candidate_events_per_sec: float
    overhead_s: float
    prefix_elapsed_s: float


@dataclass
class VerificationReport:
    suite: str
    engine_name: str
    seed: int
    events: int
    passed: bool
    invariants: Dict[str, str]
    total_fills: int
    state_hash: str
    latency: LatencyStats
    violations: List[InvariantViolation] = field(default_factory=list)
    audit: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "suite": self.suite,
            "engine_name": self.engine_name,
            "seed": self.seed,
            "events": self.events,
            "passed": self.passed,
            "invariants": self.invariants,
            "total_fills": self.total_fills,
            "state_hash": self.state_hash,
            "latency": asdict(self.latency),
            "audit": self.audit,
            "violations": [asdict(v) for v in self.violations],
        }
