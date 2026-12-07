"""API 契约：请求体与响应体。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class RunCreate(BaseModel):
    question: str = Field(min_length=4, max_length=4000, description="要辩论的问题")
    max_rounds: int = Field(default=2, ge=1, le=5, description="最大质询轮数")
    provider: str = Field(default="mock", description="模型提供方：mock / openai")


class ClaimOut(BaseModel):
    key: str
    text: str
    evidence: list[str] = Field(default_factory=list)
    grade: str = "推测"
    round_no: int = 0
    status: str = "active"


class QuestionOut(BaseModel):
    key: str
    round_no: int = 0
    by: str
    target: str
    text: str
    falsify_if: str = ""
    claim_ref: str | None = None
    status: str = "open"
    answer: str | None = None
    verdict: str | None = None


class RevisionOut(BaseModel):
    round_no: int
    actor: str
    claim_ref: str | None = None
    change: str
    why: str = ""


class DivergenceOut(BaseModel):
    round_no: int = 0
    point: str
    a_view: str = ""
    b_view: str = ""


class RejectedOut(BaseModel):
    round_no: int = 0
    option: str
    reason: str = ""


class RoundOut(BaseModel):
    round_no: int
    similarity: float
    raised: int
    open_count: int
    in_set: list[str] = Field(default_factory=list)
    out_set: list[str] = Field(default_factory=list)
    undecided: list[str] = Field(default_factory=list)
    converged: bool
    reason: str | None = None


class StableClaim(BaseModel):
    model_config = ConfigDict(extra="ignore")

    key: str
    text: str
    evidence: list[str] = Field(default_factory=list)
    grade: str = "推测"


class OpenQuestionOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    key: str
    by: str
    text: str
    falsify_if: str = ""
    claim_ref: str | None = None
    status: str = "open"


class StableOut(BaseModel):
    model_config = ConfigDict(extra="ignore")

    root_status: str = "undecided"
    supported: list[StableClaim] = Field(default_factory=list)
    defeated: list[StableClaim] = Field(default_factory=list)
    undecided: list[StableClaim] = Field(default_factory=list)
    open_questions: list[OpenQuestionOut] = Field(default_factory=list)
    divergences: list[DivergenceOut] = Field(default_factory=list)
    rejected_options: list[RejectedOut] = Field(default_factory=list)
    evidence_summary: dict[str, int] = Field(default_factory=dict)
    grade_legend: dict[str, str] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)


class RunSummary(BaseModel):
    id: str
    question: str
    status: str
    provider: str
    max_rounds: int
    rounds_done: int
    conclusion: str | None = None
    confidence: str | None = None
    convergence_reason: str | None = None
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class RunDetail(RunSummary):
    stable: StableOut | None = None
    claims: list[ClaimOut] = Field(default_factory=list)
    questions: list[QuestionOut] = Field(default_factory=list)
    revisions: list[RevisionOut] = Field(default_factory=list)
    divergences: list[DivergenceOut] = Field(default_factory=list)
    rejected: list[RejectedOut] = Field(default_factory=list)
    rounds: list[RoundOut] = Field(default_factory=list)


class EventOut(BaseModel):
    seq: int
    round_no: int | None = None
    actor: str
    kind: str
    content: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ProviderMeta(BaseModel):
    name: str
    label: str
    available: bool
    description: str


class MetaOut(BaseModel):
    app_name: str
    env: str
    default_provider: str
    max_rounds_default: int
    max_rounds_limit: int
    convergence_threshold: float
    providers: list[ProviderMeta]
    sample_questions: list[str] = Field(default_factory=list)


class HealthOut(BaseModel):
    status: str
    database: str
    version: str
    time: datetime
