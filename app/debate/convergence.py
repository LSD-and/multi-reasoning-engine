"""收敛判定与论证图。

两个独立信号：
1. 文本差分：本轮结论与上一轮结论的相似度；
2. 论证图：用 Dung grounded semantics 计算「攻击存活集」。
   未被回答 / 明确未解决的质询视为攻击边，存活下来的主张才进入稳定答案。

收敛 = 结论不再变化（相似度达标）+ 论证图稳定（存活集 Jaccard 高）+ 无未决质询。
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Iterable

from app.debate.blackboard import Blackboard
from app.debate.types import Claim

ROOT = "ROOT"


# ---------------------------------------------------------------------------
# 文本相似度
# ---------------------------------------------------------------------------

def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def text_similarity(left: str, right: str) -> float:
    a, b = normalize_text(left), normalize_text(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    a, b = set(left), set(right)
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


# ---------------------------------------------------------------------------
# 论证图
# ---------------------------------------------------------------------------

def build_attack_graph(blackboard: Blackboard) -> tuple[set[str], set[tuple[str, str]]]:
    """返回 (论证节点, 攻击边)。

    节点 = 全部主张 + 全部质询 + ROOT（结论本身）。
    未决质询是攻击者；未指定 claim_ref 的质询攻击 ROOT。
    """
    nodes: set[str] = {claim.key for claim in blackboard.claims}
    nodes.add(ROOT)
    nodes.update(question.key for question in blackboard.questions)

    attacks: set[tuple[str, str]] = set()
    for question in blackboard.questions:
        if question.status not in ("open", "unresolved"):
            continue
        target = question.claim_ref if question.claim_ref in nodes else ROOT
        attacks.add((question.key, target))
    return nodes, attacks


def grounded_extension(
    nodes: Iterable[str], attacks: Iterable[tuple[str, str]]
) -> tuple[set[str], set[str], set[str]]:
    """Dung grounded semantics 的三值标记：IN / OUT / UNDECIDED。"""
    arguments = set(nodes)
    edges = {(a, b) for a, b in attacks if a in arguments and b in arguments}

    accepted: set[str] = set()
    rejected: set[str] = set()
    undecided: set[str] = set(arguments)

    changed = True
    while changed:
        changed = False
        for argument in list(undecided):
            attackers = {source for source, target in edges if target == argument}
            if all(attacker in rejected for attacker in attackers):
                accepted.add(argument)
                undecided.discard(argument)
                changed = True
            elif any(attacker in accepted for attacker in attackers):
                rejected.add(argument)
                undecided.discard(argument)
                changed = True
    return accepted, rejected, undecided


# ---------------------------------------------------------------------------
# 收敛判定
# ---------------------------------------------------------------------------

@dataclass
class ConvergenceResult:
    converged: bool
    reason: str | None
    similarity: float
    in_set: list[str] = field(default_factory=list)
    out_set: list[str] = field(default_factory=list)
    undecided: list[str] = field(default_factory=list)
    survival_jaccard: float = 1.0
    open_count: int = 0


def evaluate_convergence(
    *,
    prev_conclusion: str,
    conclusion: str,
    blackboard: Blackboard,
    raised_count: int,
    round_no: int,
    max_rounds: int,
    threshold: float = 0.95,
    prev_in_set: Iterable[str] = (),
) -> ConvergenceResult:
    similarity = text_similarity(prev_conclusion, conclusion)

    nodes, attacks = build_attack_graph(blackboard)
    accepted, rejected, undecided = grounded_extension(nodes, attacks)

    claim_keys = {claim.key for claim in blackboard.claims}
    current_in = accepted & claim_keys
    survival = jaccard(current_in, set(prev_in_set))
    open_count = len(blackboard.unresolved_questions())

    reason: str | None = None
    if raised_count == 0 and open_count == 0:
        if similarity >= 0.9:
            reason = f"质询枯竭 + 差分收敛（相似度 {similarity:.2f}）"
        else:
            reason = f"质询枯竭，但结论仍有变化（相似度 {similarity:.2f}）"
    elif (
        similarity >= threshold
        and open_count == 0
        and survival >= 0.9
    ):
        reason = f"论证图稳定 + 差分收敛（相似度 {similarity:.2f}）"
    elif round_no >= max_rounds:
        reason = f"达到最大轮数上限（{max_rounds} 轮）"

    return ConvergenceResult(
        converged=reason is not None,
        reason=reason,
        similarity=round(similarity, 4),
        in_set=sorted(current_in),
        out_set=sorted(rejected & claim_keys),
        undecided=sorted(undecided & claim_keys),
        survival_jaccard=round(survival, 4),
        open_count=open_count,
    )


# ---------------------------------------------------------------------------
# 稳定答案：攻击存活集 + 证据分级
# ---------------------------------------------------------------------------

def _grade(claim: Claim) -> str:
    if len(claim.evidence) >= 2:
        return "确认"
    if len(claim.evidence) == 1:
        return "疑似"
    return "推测"


def _claim_view(claim: Claim) -> dict:
    return {
        "key": claim.key,
        "text": claim.text,
        "evidence": list(claim.evidence),
        "grade": _grade(claim),
        "round_no": claim.round_no,
    }


def build_stable_answer(blackboard: Blackboard) -> dict:
    nodes, attacks = build_attack_graph(blackboard)
    accepted, rejected, undecided = grounded_extension(nodes, attacks)
    claim_keys = {claim.key for claim in blackboard.claims}

    supported = [_claim_view(c) for c in blackboard.claims if c.key in accepted]
    defeated = [_claim_view(c) for c in blackboard.claims if c.key in rejected]
    unknown = [_claim_view(c) for c in blackboard.claims if c.key in undecided]

    open_questions = [
        {
            "key": question.key,
            "by": question.by,
            "text": question.text,
            "falsify_if": question.falsify_if,
            "claim_ref": question.claim_ref,
            "status": question.status,
        }
        for question in blackboard.unresolved_questions()
    ]

    root_status = (
        "supported"
        if ROOT in accepted
        else ("defeated" if ROOT in rejected else "undecided")
    )

    return {
        "root_status": root_status,
        "supported": supported,
        "defeated": defeated,
        "undecided": unknown,
        "open_questions": open_questions,
        "divergences": [
            {
                "point": item.point,
                "a_view": item.a_view,
                "b_view": item.b_view,
                "round_no": item.round_no,
            }
            for item in blackboard.divergences
        ],
        "rejected_options": [
            {
                "option": item.option,
                "reason": item.reason,
                "round_no": item.round_no,
            }
            for item in blackboard.rejected
        ],
        "evidence_summary": {
            "confirmed": sum(1 for item in supported if item["grade"] == "确认"),
            "suspected": sum(1 for item in supported if item["grade"] == "疑似"),
            "speculative": sum(1 for item in supported if item["grade"] == "推测"),
            "defeated": len(defeated),
            "open_questions": len(open_questions),
        },
        "grade_legend": {
            "确认": "至少两条独立证据，且在攻击存活集中",
            "疑似": "仅一条证据，仍需外部校验",
            "推测": "暂无外部证据，仅逻辑自洽",
        },
        "assumptions": list(blackboard.assumptions),
    }


def judge_confidence(reason: str | None, stable: dict) -> str:
    open_count = len(stable.get("open_questions", []))
    defeated = len(stable.get("defeated", []))
    divergences = len(stable.get("divergences", []))

    if not reason:
        return "低：未收敛，需要更多轮次或外部证据"
    if "质询枯竭 + 差分收敛" in reason and open_count == 0 and defeated == 0 and divergences <= 1:
        return "高：质询闭环，主张均在论证图中存活，残余分歧不超过 1 项"
    if "差分收敛" in reason and open_count == 0:
        return (
            f"中：结论稳定，但仍有 {defeated} 条主张被证伪、"
            f"{divergences} 项残余分歧需要人工裁决"
        )
    return f"低：达到轮数上限或存在 {open_count} 条未决质询，结论仅作参考"
