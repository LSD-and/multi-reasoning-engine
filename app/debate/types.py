"""辩论领域数据结构：与存储层解耦，可单独测试。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Attachment:
    name: str
    text: str


@dataclass
class Claim:
    key: str
    text: str
    evidence: list[str] = field(default_factory=list)
    round_no: int = 0


@dataclass
class Question:
    key: str
    by: str
    target: str
    text: str
    falsify_if: str
    claim_ref: str | None = None
    # open / answered / conceded / revised / unresolved
    status: str = "open"
    answer: str | None = None
    verdict: str | None = None
    round_no: int = 0
    severity: str = "medium"  # high / medium / low
    attempts: int = 0


@dataclass
class Revision:
    round_no: int
    actor: str
    claim_ref: str | None
    change: str
    why: str


@dataclass
class Divergence:
    round_no: int
    point: str
    a_view: str
    b_view: str


@dataclass
class RejectedOption:
    round_no: int
    option: str
    reason: str


@dataclass
class RoundRecord:
    round_no: int
    similarity: float
    raised: int
    open_count: int
    in_set: list[str]
    out_set: list[str]
    undecided: list[str]
    converged: bool
    reason: str | None = None


@dataclass
class DebateOutcome:
    blackboard: object
    rounds: list[RoundRecord]
    convergence: str
    confidence: str
    stable: dict
