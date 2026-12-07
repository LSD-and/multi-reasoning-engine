"""编排器：两轮质询循环 + 事件发布 + 结果落库。

run_debate_session 不依赖数据库，方便注入内存 emit 做单元测试；
RunExecutor 负责把会话过程写成事件，并在结束时持久化完整结果。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.db.models import (
    ClaimRecord,
    DebateRound,
    DivergenceRecord,
    EventRecord,
    QuestionRecord,
    RejectedOptionRecord,
    RevisionRecord,
    Run,
    utcnow,
)
from app.debate.blackboard import Blackboard
from app.debate.convergence import (
    build_stable_answer,
    evaluate_convergence,
    judge_confidence,
)
from app.debate.roles import Critic, Finalizer, Responder, Solver
from app.debate.types import Attachment, DebateOutcome, RoundRecord
from app.providers.base import LLMProvider, build_provider

EmitFn = Callable[
    [int | None, str, str, str, dict[str, Any]], Awaitable[None]
]


def _load_template(name: str | None, text: str | None) -> Attachment | None:
    clean_name = (name or "").strip()
    clean_text = (text or "").strip()
    if not clean_name or not clean_text:
        return None
    return Attachment(name=clean_name[:120], text=clean_text)


def _load_attachments(raw: str | None) -> list[Attachment]:
    if not raw:
        return []
    try:
        items = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    result: list[Attachment] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        text = str(item.get("text") or "").strip()
        if name and text:
            result.append(Attachment(name=name[:120], text=text))
    return result


async def run_debate_session(
    *,
    question: str,
    provider: LLMProvider,
    max_rounds: int,
    threshold: float = 0.8,
    emit: EmitFn,
    attachments: list[Attachment] | None = None,
    template: Attachment | None = None,
    mode: str = "debate",
    template_data: str | None = None,
) -> DebateOutcome:
    blackboard = Blackboard(
        question=question,
        attachments=list(attachments or []),
        template=template,
    )
    if mode == "report" and template_data:
        from app.core.report import template_slots

        blackboard.template_slots = template_slots(template_data)
    solver = Solver(mode)
    critic_b = Critic("B", "A", mode=mode)
    critic_c = Critic("C", "B", mode=mode)
    responder_a = Responder("A", mode=mode)
    responder_b = Responder("B", mode=mode)
    label = {"paper": "论文论证", "report": "报告补全"}.get(mode, "辩论")

    await emit(
        0,
        "system",
        "run_started",
        f"{label}开始：{question}",
        {
            "question": question,
            "max_rounds": max_rounds,
            "provider": provider.name,
            "attachments": [item.name for item in blackboard.attachments],
            "template": template.name if template else None,
            "mode": mode,
        },
    )

    await solver.solve(provider, blackboard)
    await emit(
        0,
        "A",
        "solve",
        blackboard.conclusion,
        {
            "conclusion": blackboard.conclusion,
            "assumptions": list(blackboard.assumptions),
            "claims": [
                {"key": claim.key, "text": claim.text, "evidence": claim.evidence}
                for claim in blackboard.claims
            ],
        },
    )

    rounds: list[RoundRecord] = []
    convergence: str | None = None
    prev_in: set[str] | None = None

    for round_no in range(1, max_rounds + 1):
        await emit(
            round_no,
            "system",
            "round_started",
            f"第 {round_no} 轮开始",
            {"round": round_no},
        )
        prev_conclusion = blackboard.conclusion
        warning_mark = len(blackboard.warnings)

        # --- B 质询 A（新质询 + 历史未决质询重问） ---
        questions_b = await critic_b.critique(provider, blackboard, round_no)
        await _emit_questions(emit, round_no, critic_b.actor, questions_b)
        retry_b = _retry_questions(blackboard, actor=critic_b.actor)
        await _emit_retry(emit, round_no, retry_b)
        batch_b = questions_b + retry_b
        revision_mark = len(blackboard.revisions)
        divergence_mark = len(blackboard.divergences)
        reject_mark = len(blackboard.rejected)
        if batch_b:
            await responder_a.respond(provider, blackboard, batch_b, round_no)
        await _emit_delta(
            emit,
            round_no,
            "A",
            blackboard,
            batch_b,
            revision_mark,
            divergence_mark,
            reject_mark,
        )

        # --- C 深挖 B（新质询 + 历史未决质询重问） ---
        questions_c = await critic_c.critique(provider, blackboard, round_no)
        await _emit_questions(emit, round_no, critic_c.actor, questions_c)
        retry_c = _retry_questions(blackboard, actor=critic_c.actor)
        await _emit_retry(emit, round_no, retry_c)
        batch_c = questions_c + retry_c
        revision_mark = len(blackboard.revisions)
        divergence_mark = len(blackboard.divergences)
        reject_mark = len(blackboard.rejected)
        if batch_c:
            await responder_b.respond(provider, blackboard, batch_c, round_no)
        await _emit_delta(
            emit,
            round_no,
            "B",
            blackboard,
            batch_c,
            revision_mark,
            divergence_mark,
            reject_mark,
        )

        for message in blackboard.warnings[warning_mark:]:
            await emit(round_no, "system", "warning", message, {"warning": message})

        raised = len(questions_b) + len(questions_c)
        result = evaluate_convergence(
            prev_conclusion=prev_conclusion,
            conclusion=blackboard.conclusion,
            blackboard=blackboard,
            raised_count=raised,
            round_no=round_no,
            max_rounds=max_rounds,
            threshold=threshold,
            prev_in_set=prev_in,
        )
        prev_in = set(result.in_set)

        rounds.append(
            RoundRecord(
                round_no=round_no,
                similarity=result.similarity,
                raised=raised,
                open_count=result.open_count,
                in_set=result.in_set,
                out_set=result.out_set,
                undecided=result.undecided,
                converged=result.converged,
                reason=result.reason,
            )
        )
        await emit(
            round_no,
            "system",
            "round_evaluated",
            result.reason or "未收敛，进入下一轮",
            {
                "round": round_no,
                "similarity": result.similarity,
                "raised": raised,
                "open": result.open_count,
                "low_open": result.low_open_count,
                "in_set": result.in_set,
                "out_set": result.out_set,
                "undecided": result.undecided,
                "survival_jaccard": result.survival_jaccard,
                "converged": result.converged,
                "reason": result.reason,
            },
        )

        if result.converged:
            convergence = result.reason
            break

    if mode == "report":
        finalizer = Finalizer()
        report_meta = await finalizer.finalize(provider, blackboard)
        await emit(
            len(rounds),
            "system",
            "report_ready",
            f"报告已生成：完整度 {report_meta.get('completeness', 0)}%",
            {
                "template_name": template.name if template else None,
                "completeness": report_meta.get("completeness", 0),
                "sections": report_meta.get("sections", []),
                "missing": report_meta.get("missing", []),
            },
        )

    stable = build_stable_answer(blackboard)
    confidence = judge_confidence(convergence, stable)
    convergence = convergence or "未收敛（达到轮数上限）"

    outcome = DebateOutcome(
        blackboard=blackboard,
        rounds=rounds,
        convergence=convergence,
        confidence=confidence,
        stable=stable,
    )

    completed_payload: dict[str, Any] = {
        "conclusion": blackboard.conclusion,
        "confidence": confidence,
        "convergence": convergence,
        "rounds": len(rounds),
        "stable": stable,
    }
    if mode == "report":
        completed_payload["report"] = blackboard.report_meta
    await emit(
        len(rounds),
        "system",
        "run_completed",
        blackboard.conclusion,
        completed_payload,
    )
    return outcome


# ---------------------------------------------------------------------------
# 事件辅助
# ---------------------------------------------------------------------------

def _retry_questions(
    blackboard: Blackboard, *, actor: str, limit: int = 2
) -> list:
    """未决 / 已接受但未修订的质询，在后续轮次重问，最多尝试 3 次。"""
    candidates = [
        question
        for question in blackboard.questions
        if question.by == actor
        and question.status in ("unresolved", "conceded")
        and question.attempts < 3
    ]
    return candidates[:limit]


async def _emit_retry(emit: EmitFn, round_no: int, questions: list) -> None:
    for question in questions:
        await emit(
            round_no,
            question.by,
            "retry",
            f"重问 {question.key} {question.text}",
            {
                "question_id": question.key,
                "text": question.text,
                "severity": question.severity,
                "attempts": question.attempts,
            },
        )


async def _emit_questions(
    emit: EmitFn, round_no: int, actor: str, questions: list
) -> None:
    if not questions:
        await emit(
            round_no,
            actor,
            "critique",
            "未发现新的可证伪问题，本轮质询枯竭",
            {"actor": actor, "questions": [], "exhausted": True},
        )
        return
    for question in questions:
        await emit(
            round_no,
            actor,
            "critique",
            f"{question.key} {question.text}",
            {
                "actor": actor,
                "question_id": question.key,
                "text": question.text,
                "falsify_if": question.falsify_if,
                "claim_ref": question.claim_ref,
            },
        )


async def _emit_delta(
    emit: EmitFn,
    round_no: int,
    actor: str,
    blackboard: Blackboard,
    questions: list,
    revision_mark: int,
    divergence_mark: int,
    reject_mark: int,
) -> None:
    for question in questions:
        await emit(
            round_no,
            actor,
            "answer",
            f"{question.key} {question.answer or '未回答'}",
            {
                "actor": actor,
                "question_id": question.key,
                "answer": question.answer,
                "verdict": question.verdict,
                "status": question.status,
            },
        )

    for revision in blackboard.revisions[revision_mark:]:
        await emit(
            round_no,
            revision.actor,
            "revise",
            f"{revision.claim_ref or '结论'} {revision.change}",
            {
                "actor": revision.actor,
                "claim_ref": revision.claim_ref,
                "change": revision.change,
                "why": revision.why,
            },
        )

    for divergence in blackboard.divergences[divergence_mark:]:
        await emit(
            round_no,
            "system",
            "divergence",
            divergence.point,
            {
                "point": divergence.point,
                "a_view": divergence.a_view,
                "b_view": divergence.b_view,
            },
        )

    for rejected in blackboard.rejected[reject_mark:]:
        await emit(
            round_no,
            "system",
            "reject",
            f"否决 {rejected.option}",
            {"option": rejected.option, "reason": rejected.reason},
        )


# ---------------------------------------------------------------------------
# 数据库执行器
# ---------------------------------------------------------------------------

class RunExecutor:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        run_id: str,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.run_id = run_id
        self._seq = 0
        self._seq_ready = False

    async def execute(self) -> None:
        provider: LLMProvider | None = None
        try:
            async with self.session_factory() as session:
                run = await session.get(Run, self.run_id)
                if run is None:
                    return
                run.status = "running"
                run.started_at = utcnow()
                run.heartbeat_at = utcnow()
                await session.commit()
                question = run.question
                max_rounds = run.max_rounds
                provider_name = run.provider
                attachments = _load_attachments(run.attachments_json)
                template = _load_template(
                    getattr(run, "template_name", None),
                    getattr(run, "template_text", None),
                )
                mode = getattr(run, "mode", "debate") or "debate"
                template_data = run.template_data

            provider = build_provider(provider_name, self.settings)
            outcome = await run_debate_session(
                question=question,
                provider=provider,
                max_rounds=max_rounds,
                threshold=self.settings.convergence_threshold,
                emit=self._emit,
                attachments=attachments,
                template=template,
                mode=mode,
                template_data=template_data,
            )

            async with self.session_factory() as session:
                await self._persist(session, outcome)
                await session.commit()
        except asyncio.CancelledError:
            await self._cancel()
            raise
        except Exception as exc:  # noqa: BLE001 - 后台任务必须兜底
            await self._fail(exc)
        finally:
            if provider is not None:
                await provider.aclose()

    async def _emit(
        self,
        round_no: int | None,
        actor: str,
        kind: str,
        content: str,
        payload: dict[str, Any],
    ) -> None:
        if not self._seq_ready:
            async with self.session_factory() as session:
                current = await session.scalar(
                    select(func.max(EventRecord.seq)).where(
                        EventRecord.run_id == self.run_id
                    )
                )
                self._seq = int(current or 0)
                self._seq_ready = True

        self._seq += 1
        event = EventRecord(
            run_id=self.run_id,
            seq=self._seq,
            round_no=round_no,
            actor=actor,
            kind=kind,
            content=content[:4000],
            payload_json=json.dumps(payload, ensure_ascii=False, default=str),
        )
        async with self.session_factory() as session:
            session.add(event)
            await session.execute(
                update(Run)
                .where(Run.id == self.run_id)
                .values(heartbeat_at=utcnow())
            )
            await session.commit()

    async def _persist(self, session: AsyncSession, outcome: DebateOutcome) -> None:
        run = await session.get(Run, self.run_id)
        if run is None:
            return
        blackboard = outcome.blackboard
        stable = outcome.stable

        run.status = "completed"
        run.rounds_done = len(outcome.rounds)
        run.conclusion = blackboard.conclusion
        run.confidence = outcome.confidence
        run.convergence_reason = outcome.convergence[:255]
        run.stable_json = json.dumps(stable, ensure_ascii=False)
        run.report_md = blackboard.report_md or None
        run.report_json = (
            json.dumps(blackboard.report_meta, ensure_ascii=False)
            if blackboard.report_meta
            else None
        )
        run.finished_at = utcnow()
        run.error = None

        supported = {item["key"] for item in stable.get("supported", [])}
        defeated = {item["key"] for item in stable.get("defeated", [])}

        for claim in blackboard.claims:
            status = (
                "supported"
                if claim.key in supported
                else "defeated"
                if claim.key in defeated
                else "undecided"
            )
            session.add(
                ClaimRecord(
                    run_id=self.run_id,
                    key=claim.key,
                    round_no=claim.round_no,
                    text=claim.text,
                    evidence_json=json.dumps(claim.evidence, ensure_ascii=False),
                    status=status,
                )
            )

        for question in blackboard.questions:
            session.add(
                QuestionRecord(
                    run_id=self.run_id,
                    key=question.key,
                    round_no=question.round_no,
                    by=question.by,
                    target=question.target,
                    text=question.text,
                    falsify_if=question.falsify_if,
                    claim_ref=question.claim_ref,
                    status=question.status,
                    answer=question.answer,
                    verdict=question.verdict,
                )
            )

        for revision in blackboard.revisions:
            session.add(
                RevisionRecord(
                    run_id=self.run_id,
                    round_no=revision.round_no,
                    actor=revision.actor,
                    claim_ref=revision.claim_ref,
                    change=revision.change,
                    why=revision.why,
                )
            )

        for divergence in blackboard.divergences:
            session.add(
                DivergenceRecord(
                    run_id=self.run_id,
                    round_no=divergence.round_no,
                    point=divergence.point,
                    a_view=divergence.a_view,
                    b_view=divergence.b_view,
                )
            )

        for rejected in blackboard.rejected:
            session.add(
                RejectedOptionRecord(
                    run_id=self.run_id,
                    round_no=rejected.round_no,
                    option=rejected.option,
                    reason=rejected.reason,
                )
            )

        for record in outcome.rounds:
            session.add(
                DebateRound(
                    run_id=self.run_id,
                    round_no=record.round_no,
                    similarity=record.similarity,
                    raised=record.raised,
                    open_count=record.open_count,
                    in_set_json=json.dumps(record.in_set, ensure_ascii=False),
                    out_set_json=json.dumps(record.out_set, ensure_ascii=False),
                    undecided_json=json.dumps(record.undecided, ensure_ascii=False),
                    converged=record.converged,
                    reason=record.reason,
                )
            )

    async def _cancel(self) -> None:
        try:
            async with self.session_factory() as session:
                run = await session.get(Run, self.run_id)
                if run is not None and run.status in ("pending", "running"):
                    run.status = "cancelled"
                    run.finished_at = utcnow()
                    await session.commit()
            await self._emit(0, "system", "run_cancelled", "运行已取消", {})
        except Exception:  # noqa: BLE001 - 取消兜底不能再抛
            pass

    async def _fail(self, exc: Exception) -> None:
        message = f"{type(exc).__name__}: {exc}"[:2000]
        try:
            async with self.session_factory() as session:
                run = await session.get(Run, self.run_id)
                if run is not None:
                    run.status = "failed"
                    run.error = message
                    run.finished_at = utcnow()
                    await session.commit()
            await self._emit(0, "system", "run_failed", message, {"error": message})
        except Exception:  # noqa: BLE001 - 失败兜底不能再抛
            pass
