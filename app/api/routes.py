"""REST + SSE 接口。"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.db.models import (
    ClaimRecord,
    DebateRound,
    DivergenceRecord,
    EventRecord,
    QuestionRecord,
    RejectedOptionRecord,
    RevisionRecord,
    Run,
)
from app.debate.orchestrator import RunExecutor
from app.providers.base import provider_catalog
from app.schemas.debate import (
    ClaimOut,
    DivergenceOut,
    EventOut,
    MetaOut,
    QuestionOut,
    RejectedOut,
    RevisionOut,
    RoundOut,
    RunCreate,
    RunDetail,
    RunSummary,
    StableOut,
)

router = APIRouter(prefix="/api", tags=["debate"])

SAMPLE_QUESTIONS = [
    "把一个日活 10 万的单体服务拆成微服务，给出可落地的迁移方案。",
    "我们是否应该把自研客服工单系统迁移到 SaaS？请给出可被证伪的判断。",
    "如何设计一条能在 6 个月内验证的 AI 编程助手产品路线？",
]


def _loads(raw: str | None, default):
    if not raw:
        return default
    try:
        value = json.loads(raw)
        return value if isinstance(value, type(default)) else default
    except (json.JSONDecodeError, TypeError):
        return default


def _aware(value: datetime | None) -> datetime | None:
    """SQLite 不保存时区，输出时统一补成 UTC，避免前端按本地时区误读。"""
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _summary(run: Run) -> RunSummary:
    return RunSummary(
        id=run.id,
        question=run.question,
        status=run.status,
        provider=run.provider,
        max_rounds=run.max_rounds,
        rounds_done=run.rounds_done,
        conclusion=run.conclusion,
        confidence=run.confidence,
        convergence_reason=run.convergence_reason,
        error=run.error,
        created_at=_aware(run.created_at),
        started_at=_aware(run.started_at),
        finished_at=_aware(run.finished_at),
    )


def _grade(evidence: list[str]) -> str:
    if len(evidence) >= 2:
        return "确认"
    if len(evidence) == 1:
        return "疑似"
    return "推测"


async def _build_detail(session: AsyncSession, run: Run) -> RunDetail:
    claims = (
        await session.scalars(
            select(ClaimRecord)
            .where(ClaimRecord.run_id == run.id)
            .order_by(ClaimRecord.id)
        )
    ).all()
    questions = (
        await session.scalars(
            select(QuestionRecord)
            .where(QuestionRecord.run_id == run.id)
            .order_by(QuestionRecord.id)
        )
    ).all()
    revisions = (
        await session.scalars(
            select(RevisionRecord)
            .where(RevisionRecord.run_id == run.id)
            .order_by(RevisionRecord.id)
        )
    ).all()
    divergences = (
        await session.scalars(
            select(DivergenceRecord)
            .where(DivergenceRecord.run_id == run.id)
            .order_by(DivergenceRecord.id)
        )
    ).all()
    rejected = (
        await session.scalars(
            select(RejectedOptionRecord)
            .where(RejectedOptionRecord.run_id == run.id)
            .order_by(RejectedOptionRecord.id)
        )
    ).all()
    rounds = (
        await session.scalars(
            select(DebateRound)
            .where(DebateRound.run_id == run.id)
            .order_by(DebateRound.round_no)
        )
    ).all()

    stable_data = _loads(run.stable_json, {})
    stable = StableOut(**stable_data) if stable_data else None
    grade_map: dict[str, str] = {}
    if stable:
        for item in [*stable.supported, *stable.defeated, *stable.undecided]:
            grade_map[item.key] = item.grade

    detail = RunDetail(**_summary(run).model_dump())
    detail.stable = stable
    detail.claims = [
        ClaimOut(
            key=record.key,
            text=record.text,
            evidence=_loads(record.evidence_json, []),
            grade=grade_map.get(record.key)
            or _grade(_loads(record.evidence_json, [])),
            round_no=record.round_no,
            status=record.status,
        )
        for record in claims
    ]
    detail.questions = [
        QuestionOut(
            key=record.key,
            round_no=record.round_no,
            by=record.by,
            target=record.target,
            text=record.text,
            falsify_if=record.falsify_if,
            claim_ref=record.claim_ref,
            status=record.status,
            answer=record.answer,
            verdict=record.verdict,
        )
        for record in questions
    ]
    detail.revisions = [
        RevisionOut(
            round_no=record.round_no,
            actor=record.actor,
            claim_ref=record.claim_ref,
            change=record.change,
            why=record.why,
        )
        for record in revisions
    ]
    detail.divergences = [
        DivergenceOut(
            round_no=record.round_no,
            point=record.point,
            a_view=record.a_view,
            b_view=record.b_view,
        )
        for record in divergences
    ]
    detail.rejected = [
        RejectedOut(
            round_no=record.round_no,
            option=record.option,
            reason=record.reason,
        )
        for record in rejected
    ]
    detail.rounds = [
        RoundOut(
            round_no=record.round_no,
            similarity=record.similarity,
            raised=record.raised,
            open_count=record.open_count,
            in_set=_loads(record.in_set_json, []),
            out_set=_loads(record.out_set_json, []),
            undecided=_loads(record.undecided_json, []),
            converged=record.converged,
            reason=record.reason,
        )
        for record in rounds
    ]
    return detail


# ---------------------------------------------------------------------------
# 元信息
# ---------------------------------------------------------------------------

@router.get("/meta", response_model=MetaOut)
async def get_meta(request: Request) -> MetaOut:
    settings = request.app.state.settings
    return MetaOut(
        app_name=settings.app_name,
        env=settings.env,
        default_provider=settings.default_provider,
        max_rounds_default=settings.max_rounds_default,
        max_rounds_limit=settings.max_rounds_limit,
        convergence_threshold=settings.convergence_threshold,
        providers=provider_catalog(settings),
        sample_questions=SAMPLE_QUESTIONS,
    )


# ---------------------------------------------------------------------------
# 运行
# ---------------------------------------------------------------------------

@router.post("/runs", response_model=RunSummary, status_code=202)
async def create_run(
    payload: RunCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> RunSummary:
    settings = request.app.state.settings
    provider_name = (payload.provider or settings.default_provider).strip().lower()
    available = {
        item["name"] for item in provider_catalog(settings) if item["available"]
    }
    if provider_name not in available:
        raise HTTPException(
            status_code=400,
            detail=f"提供方 {provider_name} 不可用，请检查 DEBATE_LLM_* 配置",
        )

    run = Run(
        id=str(uuid.uuid4()),
        question=payload.question.strip(),
        status="pending",
        provider=provider_name,
        max_rounds=min(payload.max_rounds, settings.max_rounds_limit),
    )
    session.add(run)
    await session.commit()
    await session.refresh(run)

    executor = RunExecutor(
        session_factory=request.app.state.db.session_factory,
        settings=settings,
        run_id=run.id,
    )
    task = asyncio.create_task(executor.execute(), name=f"debate-{run.id}")
    tasks: set[asyncio.Task] = request.app.state.tasks
    tasks.add(task)
    task.add_done_callback(tasks.discard)

    return _summary(run)


@router.get("/runs", response_model=list[RunSummary])
async def list_runs(
    limit: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_session),
) -> list[RunSummary]:
    runs = (
        await session.scalars(
            select(Run).order_by(Run.created_at.desc()).limit(limit)
        )
    ).all()
    return [_summary(run) for run in runs]


@router.get("/runs/{run_id}", response_model=RunDetail)
async def get_run(
    run_id: str,
    session: AsyncSession = Depends(get_session),
) -> RunDetail:
    run = await session.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="运行不存在")
    return await _build_detail(session, run)


@router.get("/runs/{run_id}/events/history", response_model=list[EventOut])
async def list_events(
    run_id: str,
    after: int = Query(0, ge=0),
    session: AsyncSession = Depends(get_session),
) -> list[EventOut]:
    run = await session.get(Run, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="运行不存在")
    events = (
        await session.scalars(
            select(EventRecord)
            .where(EventRecord.run_id == run_id, EventRecord.seq > after)
            .order_by(EventRecord.seq)
        )
    ).all()
    return [
        EventOut(
            seq=event.seq,
            round_no=event.round_no,
            actor=event.actor,
            kind=event.kind,
            content=event.content,
            payload=_loads(event.payload_json, {}),
            created_at=_aware(event.created_at),
        )
        for event in events
    ]


@router.get("/runs/{run_id}/events")
async def stream_events(
    run_id: str,
    request: Request,
    after: int = Query(0, ge=0),
) -> StreamingResponse:
    factory = request.app.state.db.session_factory
    settings = request.app.state.settings

    async with factory() as session:
        if await session.get(Run, run_id) is None:
            raise HTTPException(status_code=404, detail="运行不存在")

    async def generator():
        last = after
        heartbeat = 0
        while True:
            if await request.is_disconnected():
                break

            async with factory() as session:
                run = await session.get(Run, run_id)
                if run is None:
                    yield _sse("stream_error", {"error": "运行已被删除"})
                    break
                events = (
                    await session.scalars(
                        select(EventRecord)
                        .where(
                            EventRecord.run_id == run_id,
                            EventRecord.seq > last,
                        )
                        .order_by(EventRecord.seq)
                        .limit(200)
                    )
                ).all()
                status = run.status

            if events:
                for event in events:
                    last = event.seq
                    yield _sse(
                        event.kind,
                        {
                            "seq": event.seq,
                            "round_no": event.round_no,
                            "actor": event.actor,
                            "kind": event.kind,
                            "content": event.content,
                            "payload": _loads(event.payload_json, {}),
                            "created_at": _aware(event.created_at).isoformat(),
                        },
                    )
                heartbeat = 0
                continue

            if status in ("completed", "failed"):
                yield _sse("stream_end", {"status": status, "last_seq": last})
                break

            heartbeat += 1
            if heartbeat >= 20:
                heartbeat = 0
                yield ": keep-alive\n\n"
            await asyncio.sleep(settings.sse_poll_interval)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"
