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
    assert all(q.status == "answered" for q in outcome.blackboard.questions)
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
