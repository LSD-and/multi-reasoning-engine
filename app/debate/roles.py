"""三个角色：求解者 A、质询者 B、深挖者 C。

角色只负责：构造提示词 → 调用 provider → 解析 JSON → 写黑板。
所有判断逻辑（收敛、存活集）都在 convergence.py 中，便于单测。
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.debate.blackboard import Blackboard
from app.debate.types import Question
from app.providers.base import LLMProvider


class RoleOutputError(RuntimeError):
    """模型输出不符合角色契约。"""


SYSTEM_BASE = (
    "你是多 AI 辩论系统 AGON 中的角色。系统的目标不是让某个模型赢，"
    "而是产出一个可被证伪、可被审计、带有证据分级的结论。"
    "严禁空话、套话和无法验证的断言。只输出 JSON，不要 Markdown 代码块，不要额外解释。"
)


def parse_json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    if start < 0:
        preview = text[:300].replace("\n", " ")
        raise RoleOutputError(
            f"模型输出中没有 JSON 对象；原始输出预览：{preview or '（空响应）'}"
        )
    try:
        value, _ = json.JSONDecoder().raw_decode(text[start:])
    except json.JSONDecodeError as exc:
        preview = text[start : start + 300].replace("\n", " ")
        raise RoleOutputError(
            f"模型输出 JSON 解析失败：{exc}；预览：{preview}"
        ) from exc
    if not isinstance(value, dict):
        raise RoleOutputError("模型输出必须是 JSON 对象")
    return value


def _string_list(value: Any, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value[:limit]:
        text = str(item).strip()
        if text:
            result.append(text)
    return result


# ---------------------------------------------------------------------------
# 求解者 A
# ---------------------------------------------------------------------------

class Solver:
    name = "A"

    def _system(self) -> str:
        return (
            SYSTEM_BASE
            + "\n你是「求解者 A」。你需要给出第一版可执行方案，并主动暴露前提假设。"
            "\n输出 JSON，字段："
            '{"conclusion": "完整结论", "assumptions": ["前提假设"], '
            '"claims": [{"text": "可被质询的主张", "evidence": ["证据或推理依据"]}]}'
            "\n主张控制在 2~4 条；每条主张都必须能被质询。"
        )

    def _user(self, blackboard: Blackboard) -> str:
        return (
            f"待解决问题：\n{blackboard.question}\n\n"
            "请给出第一版方案。要求：结论具体可执行，主张可被证伪，假设显式写出。"
        )

    async def solve(
        self, provider: LLMProvider, blackboard: Blackboard, round_no: int = 0
    ) -> None:
        raw = await provider.complete(
            system=self._system(),
            user=self._user(blackboard),
            role="solver",
            context={"question": blackboard.question, "round": round_no},
        )
        data = parse_json_object(raw)

        conclusion = str(data.get("conclusion") or "").strip()
        claims_data = data.get("claims")
        if not conclusion:
            raise RoleOutputError("求解者未返回 conclusion")
        if not isinstance(claims_data, list) or not claims_data:
            raise RoleOutputError("求解者未返回 claims")

        blackboard.conclusion = conclusion
        blackboard.assumptions = _string_list(data.get("assumptions"), 8)

        for item in claims_data[:6]:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            blackboard.add_claim(
                text,
                _string_list(item.get("evidence"), 6),
                round_no=round_no,
            )

        if not blackboard.claims:
            raise RoleOutputError("求解者返回的主张为空")


# ---------------------------------------------------------------------------
# 质询者 B / 深挖者 C
# ---------------------------------------------------------------------------

class Critic:
    def __init__(self, actor: str, target: str) -> None:
        self.actor = actor
        self.target = target

    def _system(self) -> str:
        return (
            SYSTEM_BASE
            + f"\n你是「质询者 {self.actor}」。你不提出替代方案，只做一件事："
            "找出能让对方结论翻转的证伪条件。"
            "\n规则：问题必须指向具体主张；falsify_if 必须可观测、可判定；"
            "不要问“风险如何”这类泛泛的问题。"
            "\n输出 JSON："
            '{"questions": [{"text": "质询", "falsify_if": "若……则结论不成立", '
            '"claim_ref": "C1", "severity": "high|medium|low"}]}'
            "\n最多 2 条；若没有新的可证伪问题，返回 {\"questions\": []}。"
        )

    def _user(self, blackboard: Blackboard, round_no: int) -> str:
        claims = "\n".join(
            f"- {claim.key}：{claim.text}" for claim in blackboard.claims
        ) or "- （暂无主张）"
        asked = "\n".join(
            f"- {question.key}（{question.by}→{question.target}）：{question.text}"
            for question in blackboard.questions
        ) or "- （暂无）"
        if self.actor == "C":
            focus = (
                "请做第二轮深挖：重点质询前面的质询本身的盲区"
                "（例如组织、执行主体、时间窗口、二阶后果），"
                f"而不是重复 {self.target} 已经提过的问题。"
            )
        else:
            focus = (
                "请质询对方方案中成本、证据、可观测判据与失败路径的漏洞，"
                "每条质询都要能推翻一条具体主张。"
            )
        return (
            f"问题：{blackboard.question}\n\n"
            f"当前结论：{blackboard.conclusion}\n\n"
            f"对方主张：\n{claims}\n\n"
            f"已经提出的质询：\n{asked}\n\n"
            f"当前是第 {round_no} 轮。{focus}"
        )

    async def critique(
        self,
        provider: LLMProvider,
        blackboard: Blackboard,
        round_no: int,
    ) -> list[Question]:
        raw = await provider.complete(
            system=self._system(),
            user=self._user(blackboard, round_no),
            role="critic",
            context={
                "actor": self.actor,
                "target": self.target,
                "round": round_no,
                "question": blackboard.question,
                "conclusion": blackboard.conclusion,
                "claims": [
                    {"key": claim.key, "text": claim.text}
                    for claim in blackboard.claims
                ],
                "question_count": len(blackboard.questions),
            },
        )
        data = parse_json_object(raw)
        items = data.get("questions")
        if not isinstance(items, list):
            raise RoleOutputError("质询者未返回 questions 列表")

        existing = {question.text.strip() for question in blackboard.questions}
        created: list[Question] = []

        for item in items[:2]:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            falsify_if = str(item.get("falsify_if") or "").strip()
            if not text or not falsify_if or text in existing:
                continue
            claim_ref = item.get("claim_ref")
            if not isinstance(claim_ref, str) or blackboard.get_claim(claim_ref) is None:
                claim_ref = None
            created.append(
                blackboard.add_question(
                    by=self.actor,
                    target=self.target,
                    text=text,
                    falsify_if=falsify_if,
                    claim_ref=claim_ref,
                    round_no=round_no,
                )
            )
            existing.add(text)
        return created


# ---------------------------------------------------------------------------
# 应答者 A / B
# ---------------------------------------------------------------------------

class Responder:
    def __init__(self, actor: str) -> None:
        self.actor = actor

    def _system(self) -> str:
        return (
            SYSTEM_BASE
            + f"\n你是「{self.actor}」。你需要逐条回答质询，必须直面 falsify_if。"
            "\n- 质询成立：verdict=concede，并给出对主张的修订；"
            "\n- 质询不成立：verdict=defend，说明证据；"
            "\n- 无法判定：verdict=unresolved，明确写出缺什么证据。"
            "\n输出 JSON："
            '{"answers": [{"question_id": "Q1", "answer": "回答", '
            '"verdict": "defend|concede|unresolved", '
            '"revision": {"claim_ref": "C1", "change": "改了什么", "why": "为什么"} }], '
            '"conclusion": "若结论变化，给出完整新结论；否则省略", '
            '"rejected_options": [{"option": "被否决的方案", "reason": "理由"}], '
            '"divergences": [{"point": "分歧点", "a_view": "A 主张", "b_view": "B 主张"}]}'
            "\n不得漏答任何质询。"
        )

    def _user(self, blackboard: Blackboard, questions: list[Question]) -> str:
        blocks = []
        for question in questions:
            claim = blackboard.get_claim(question.claim_ref) if question.claim_ref else None
            claim_text = f"{claim.key}：{claim.text}" if claim else "（未绑定具体主张）"
            blocks.append(
                f"- {question.key}（{question.by} 质询 {question.target}）\n"
                f"  质询：{question.text}\n"
                f"  证伪条件：{question.falsify_if}\n"
                f"  被质询主张：{claim_text}"
            )
        return (
            f"问题：{blackboard.question}\n\n"
            f"当前结论：{blackboard.conclusion}\n\n"
            f"需要逐条回答的质询：\n" + "\n".join(blocks)
        )

    async def respond(
        self,
        provider: LLMProvider,
        blackboard: Blackboard,
        questions: list[Question],
        round_no: int,
    ) -> None:
        if not questions:
            return

        raw = await provider.complete(
            system=self._system(),
            user=self._user(blackboard, questions),
            role="responder",
            context={
                "actor": self.actor,
                "round": round_no,
                "question": blackboard.question,
                "conclusion": blackboard.conclusion,
                "claims": [
                    {"key": claim.key, "text": claim.text}
                    for claim in blackboard.claims
                ],
                "questions": [
                    {
                        "key": question.key,
                        "text": question.text,
                        "falsify_if": question.falsify_if,
                        "claim_ref": question.claim_ref,
                    }
                    for question in questions
                ],
            },
        )
        data = parse_json_object(raw)
        answers = data.get("answers")
        if not isinstance(answers, list):
            raise RoleOutputError("应答者未返回 answers 列表")

        by_key = {question.key: question for question in questions}
        for item in answers[:8]:
            if not isinstance(item, dict):
                continue
            question = by_key.get(str(item.get("question_id") or ""))
            if question is None:
                continue
            answer = str(item.get("answer") or "").strip()
            verdict = str(item.get("verdict") or "defend").lower()
            if verdict not in {"defend", "concede", "unresolved"}:
                verdict = "defend"
            if not answer:
                answer = "未给出可判定的回答"
                verdict = "unresolved"
            blackboard.answer(question, answer, verdict)

            revision = item.get("revision")
            if isinstance(revision, dict):
                claim_ref = revision.get("claim_ref")
                change = str(revision.get("change") or "").strip()
                why = str(revision.get("why") or "").strip()
                if isinstance(claim_ref, str) and change:
                    evidence = f"{change}（{why}）" if why else change
                    if blackboard.add_evidence(claim_ref, evidence):
                        blackboard.add_revision(
                            round_no=round_no,
                            actor=self.actor,
                            claim_ref=claim_ref,
                            change=change,
                            why=why,
                        )

        conclusion = data.get("conclusion")
        if isinstance(conclusion, str) and conclusion.strip():
            blackboard.conclusion = conclusion.strip()

        for item in data.get("rejected_options") or []:
            if not isinstance(item, dict):
                continue
            option = str(item.get("option") or "").strip()
            reason = str(item.get("reason") or "").strip()
            if option:
                blackboard.reject(round_no=round_no, option=option, reason=reason)

        for item in data.get("divergences") or []:
            if not isinstance(item, dict):
                continue
            point = str(item.get("point") or "").strip()
            if not point:
                continue
            blackboard.add_divergence(
                round_no=round_no,
                point=point,
                a_view=str(item.get("a_view") or "").strip(),
                b_view=str(item.get("b_view") or "").strip(),
            )
