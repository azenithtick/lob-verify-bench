"""lob-verify-bench: Deterministic L3 Limit Order Book verification harness."""

from lob_verify.generator import generate_order_flow
from lob_verify.indexed_engine import IndexedHeapLOBEngine
from lob_verify.oracle import ReferenceLOBOracle
from lob_verify.types import (
    BookSnapshot,
    EventType,
    Fill,
    InvariantViolation,
    OrderEvent,
    Side,
    VerificationReport,
)
from lob_verify.verifier import verify_engine, verify_strategy_causality

__all__ = [
    "BookSnapshot",
    "EventType",
    "Fill",
    "IndexedHeapLOBEngine",
    "InvariantViolation",
    "OrderEvent",
    "ReferenceLOBOracle",
    "Side",
    "VerificationReport",
    "generate_order_flow",
    "verify_engine",
    "verify_strategy_causality",
]
__version__ = "0.1.0"
