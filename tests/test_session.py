"""会话级测试：使用 Mock Provider 跑完整两轮辩论，不依赖数据库。"""

from __future__ import annotations

from typing import Any

from app.debate.orchestrator import run_debate_session
from app.debate.roles import RoleOutputError, parse_json_object
from app.providers.mock import MockProvider


async def test_mock_debate_converges_in_two_rounds() -> None:
    events: list[str] = []

    async def emit(
        round_no: int | None,
        actor: str,
        kind: str,
        content: str,
        payload: dict[str, Any],
    ) -> None:
        events.append(kind)

    outcome = await run_debate_session(
        question="是否应该重构核心结算系统？请给出可落地的推进方案。",
        provider=MockProvider(),
        max_rounds=2,
        threshold=0.95,
        emit=emit,
    )

    assert len(outcome.rounds) == 2
    assert outcome.rounds[0].converged is False
    assert outcome.rounds[1].converged is True
    assert "质询枯竭" in outcome.convergence
    assert outcome.confidence.startswith("高")
    assert outcome.stable["root_status"] == "supported"
    assert len(outcome.blackboard.claims) == 2
    assert len(outcome.blackboard.questions) == 3
    assert all(
        q.status in {"answered", "revised"} for q in outcome.blackboard.questions
    )
    assert outcome.blackboard.revisions
    assert outcome.stable["supported"]
    assert "run_started" in events
    assert "run_completed" in events
    assert events.count("critique") >= 3


async def test_max_rounds_one_stops_early() -> None:
    async def emit(*args: Any, **kwargs: Any) -> None:
        return None

    outcome = await run_debate_session(
        question="一个用于测试最大轮数边界的问题。",
        provider=MockProvider(),
        max_rounds=1,
        threshold=0.95,
        emit=emit,
    )

    assert len(outcome.rounds) == 1
    assert "最大轮数" in outcome.convergence
    assert outcome.confidence.startswith("低")


async def test_paper_mode_builds_thesis_and_argument_chain() -> None:
    events: list[tuple[str, dict[str, Any]]] = []

    async def emit(
        round_no: int | None,
        actor: str,
        kind: str,
        content: str,
        payload: dict[str, Any],
    ) -> None:
        events.append((kind, payload))

    outcome = await run_debate_session(
        question="社区团购对本地零售业态的影响是什么？",
        provider=MockProvider(),
        max_rounds=2,
        threshold=0.95,
        emit=emit,
        mode="paper",
    )

    assert outcome.stable["root_status"] == "supported"
    assert "中心论点" in outcome.blackboard.conclusion
    assert len(outcome.blackboard.claims) == 3
    started = next(payload for kind, payload in events if kind == "run_started")
    assert started["mode"] == "paper"


def test_parse_json_object_handles_code_fence() -> None:
    raw = '```json\n{"questions": []}\n```'
    assert parse_json_object(raw) == {"questions": []}


def test_parse_json_object_rejects_non_json() -> None:
    try:
        parse_json_object("抱歉，我无法完成。")
    except RoleOutputError:
        return
    raise AssertionError("应当抛出 RoleOutputError")


class _RetryProvider:
    """第 1 轮把质询判为未决，第 2 轮重问时给出可判定回答。"""

    name = "retry"

    async def complete(self, *, system, user, role, context):
        import json

        if role == "solver":
            return json.dumps(
                {
                    "conclusion": "先做小规模试点，再按证据扩大范围。",
                    "assumptions": ["存在可观测指标"],
                    "claims": [
                        {"text": "应先做小规模试点", "evidence": ["试点成本可控"]}
                    ],
                },
                ensure_ascii=False,
            )
        if role == "critic":
            if context.get("actor") == "B" and context.get("round") == 1:
                return json.dumps(
                    {
                        "questions": [
                            {
                                "text": "试点的成功判据是什么？",
                                "falsify_if": "若无法给出判据则试点无意义",
                                "claim_ref": "C1",
                                "severity": "high",
                            }
                        ]
                    },
                    ensure_ascii=False,
                )
            return json.dumps({"questions": []})
        if role == "responder":
            questions = context.get("questions") or []
            if not questions:
                return json.dumps({"answers": []})
            qid = questions[0]["key"]
            if context.get("round") == 1:
                return json.dumps(
                    {
                        "answers": [
                            {
                                "question_id": qid,
                                "answer": "暂时缺少基线数据。",
                                "verdict": "unresolved",
                            }
                        ]
                    },
                    ensure_ascii=False,
                )
            return json.dumps(
                {
                    "answers": [
                        {
                            "question_id": qid,
                            "answer": "判据是转化率提升且成本不超过上限。",
                            "verdict": "defend",
                        }
                    ]
                },
                ensure_ascii=False,
            )
        return json.dumps({})

    async def aclose(self) -> None:
        return None


async def test_unresolved_question_is_retried_next_round() -> None:
    events: list[str] = []

    async def emit(round_no, actor, kind, content, payload):
        events.append(kind)

    outcome = await run_debate_session(
        question="是否应该先做小规模试点？",
        provider=_RetryProvider(),
        max_rounds=2,
        threshold=0.8,
        emit=emit,
    )

    assert "retry" in events
    assert outcome.blackboard.questions[0].status == "answered"
    assert outcome.blackboard.questions[0].attempts == 2
    assert outcome.stable["open_questions"] == []
    assert outcome.rounds[-1].converged is True
