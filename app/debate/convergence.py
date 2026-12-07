"""收敛判定与论证图。

两个独立信号：
1. 文本差分：本轮结论与上一轮结论的相似度；
2. 论证图：用 Dung grounded semantics 计算「攻击存活集」。
   未被回答 / 明确未解决的质询视为攻击边，存活下来的主张才进入稳定答案。

收敛 = 结论不再变化（相似度达标）+ 论证图稳定（存活集 Jaccard 高）+ 无未决质询。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from app.debate.blackboard import Blackboard
from app.debate.types import Claim

ROOT = "ROOT"
# low 级质询视为残余风险，不进入攻击图；high / medium 才会否决主张。
LETHAL_SEVERITIES = {"high", "medium"}


# ---------------------------------------------------------------------------
# 文本相似度
# ---------------------------------------------------------------------------

def normalize_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def _shingles(text: str, size: int = 2) -> set[str]:
    if not text:
        return set()
    if len(text) <= size:
        return {text}
    return {text[index : index + size] for index in range(len(text) - size + 1)}


def text_similarity(left: str, right: str) -> float:
    """字符二元组 Dice 系数：比 difflib 对中文改写更鲁棒。"""
    a, b = normalize_text(left), normalize_text(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    left_grams, right_grams = _shingles(a), _shingles(b)
    total = len(left_grams) + len(right_grams)
    if not total:
        return 0.0
    return 2 * len(left_grams & right_grams) / total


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
        # conceded 表示质询成立但尚未给出修订，攻击保留；
        # revised / answered 才表示质询已被解除。
        if question.status not in ("open", "unresolved", "conceded"):
            continue
        if question.severity not in LETHAL_SEVERITIES:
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
    low_open_count: int = 0


def evaluate_convergence(
    *,
    prev_conclusion: str,
    conclusion: str,
    blackboard: Blackboard,
    raised_count: int,
    round_no: int,
    max_rounds: int,
    threshold: float = 0.8,
    prev_in_set: Iterable[str] | None = None,
) -> ConvergenceResult:
    similarity = text_similarity(prev_conclusion, conclusion)

    nodes, attacks = build_attack_graph(blackboard)
    accepted, rejected, undecided = grounded_extension(nodes, attacks)

    claim_keys = {claim.key for claim in blackboard.claims}
    current_in = accepted & claim_keys
    # 第 1 轮没有「上一轮存活集」，不能据此宣称论证图稳定。
    stability_known = prev_in_set is not None
    survival = jaccard(current_in, set(prev_in_set)) if stability_known else 1.0
    unresolved = blackboard.unresolved_questions()
    open_count = sum(
        1 for question in unresolved if question.severity in LETHAL_SEVERITIES
    )
    low_open_count = len(unresolved) - open_count

    reason: str | None = None
    if raised_count == 0 and open_count == 0 and similarity >= threshold:
        reason = f"质询枯竭 + 差分收敛（相似度 {similarity:.2f}）"
    elif (
        stability_known
        and similarity >= threshold
        and open_count == 0
        and survival >= 0.9
    ):
        reason = f"论证图稳定 + 差分收敛（相似度 {similarity:.2f}）"
    elif round_no >= max_rounds:
        if raised_count == 0 and open_count == 0:
            reason = f"质询枯竭，但结论仍有变化（达到 {max_rounds} 轮上限）"
        else:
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
        low_open_count=low_open_count,
    )


# ---------------------------------------------------------------------------
# 稳定答案：攻击存活集 + 证据分级
# ---------------------------------------------------------------------------

def _attachment_shingles(blackboard: Blackboard) -> set[str]:
    text = normalize_text("\n".join(item.text for item in blackboard.attachments))
    return _shingles(text, 8) if text else set()


def _evidence_verified(evidence: str, shingles: set[str]) -> bool:
    """一条证据能否在上传资料中找到足够高的字符重合（近似核验）。"""
    text = normalize_text(evidence)
    if not shingles or len(text) < 8:
        return False
    grams = _shingles(text, 8)
    if not grams:
        return False
    hits = sum(1 for gram in grams if gram in shingles)
    return hits / len(grams) >= 0.5


def _grade(evidence_count: int, verified_count: int) -> str:
    # 确认需要「至少两条证据」且「至少一条能在资料中核验」，避免模型自述凑数。
    if evidence_count >= 2 and verified_count >= 1:
        return "确认"
    if evidence_count >= 1:
        return "疑似"
    return "推测"


def _claim_view(claim: Claim, shingles: set[str]) -> dict:
    verified = [_evidence_verified(item, shingles) for item in claim.evidence]
    verified_count = sum(1 for flag in verified if flag)
    return {
        "key": claim.key,
        "text": claim.text,
        "evidence": list(claim.evidence),
        "verified": verified,
        "verified_count": verified_count,
        "grade": _grade(len(claim.evidence), verified_count),
        "round_no": claim.round_no,
    }


def build_stable_answer(blackboard: Blackboard) -> dict:
    nodes, attacks = build_attack_graph(blackboard)
    accepted, rejected, undecided = grounded_extension(nodes, attacks)
    claim_keys = {claim.key for claim in blackboard.claims}
    shingles = _attachment_shingles(blackboard)

    supported = [
        _claim_view(claim, shingles) for claim in blackboard.claims if claim.key in accepted
    ]
    defeated = [
        _claim_view(claim, shingles) for claim in blackboard.claims if claim.key in rejected
    ]
    unknown = [
        _claim_view(claim, shingles) for claim in blackboard.claims if claim.key in undecided
    ]

    open_questions = [
        {
            "key": question.key,
            "by": question.by,
            "text": question.text,
            "falsify_if": question.falsify_if,
            "claim_ref": question.claim_ref,
            "status": question.status,
            "severity": question.severity,
            "blocking": question.severity in LETHAL_SEVERITIES,
        }
        for question in blackboard.unresolved_questions()
    ]

    root_status = (
        "supported"
        if ROOT in accepted
        else ("defeated" if ROOT in rejected else "undecided")
    )

    support = [key for key in blackboard.conclusion_support if key in claim_keys]
    # None = 模型未声明结论依赖哪些主张，不做判定；True/False = 声明后是否有存活主张支撑。
    conclusion_backed: bool | None = (
        bool(set(support) & accepted) if support else None
    )

    return {
        "root_status": root_status,
        "supported": supported,
        "defeated": defeated,
        "undecided": unknown,
        "open_questions": open_questions,
        "conclusion_support": support,
        "conclusion_backed": conclusion_backed,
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
            "verified_evidence": sum(item["verified_count"] for item in supported),
            "defeated": len(defeated),
            "open_questions": len(open_questions),
            "blocking_questions": sum(1 for item in open_questions if item["blocking"]),
        },
        "grade_legend": {
            "确认": "至少两条证据，且至少一条能在上传资料中核验，并在攻击存活集中",
            "疑似": "有证据但无法核验来源，需要外部校验",
            "推测": "暂无外部证据，仅逻辑自洽",
        },
        "assumptions": list(blackboard.assumptions),
    }


def judge_confidence(reason: str | None, stable: dict) -> str:
    open_count = len(
        [item for item in stable.get("open_questions", []) if item.get("blocking", True)]
    )
    defeated = len(stable.get("defeated", []))
    divergences = len(stable.get("divergences", []))
    backed = stable.get("conclusion_backed")
    root_status = stable.get("root_status", "supported")
    supported_count = len(stable.get("supported", []))

    if not reason:
        return "低：未收敛，需要更多轮次或外部证据"
    if (
        "质询枯竭 + 差分收敛" in reason
        and open_count == 0
        and defeated == 0
        and divergences <= 1
        and root_status == "supported"
        and supported_count > 0
    ):
        if backed is False:
            return "中：质询已闭环，但结论未被存活主张支撑，需要人工核对论证链"
        return "高：质询闭环，主张均在论证图中存活，残余分歧不超过 1 项"
    if "差分收敛" in reason and open_count == 0:
        if root_status == "defeated":
            return "中：结论本身被未解质询击败，只能作为反例或待验证假设"
        if backed is False:
            return "中：结论稳定，但未被存活主张支撑，且仍有分歧需要人工裁决"
        return (
            f"中：结论稳定，但仍有 {defeated} 条主张被证伪、"
            f"{divergences} 项残余分歧需要人工裁决"
        )
    if open_count:
        return f"低：仍有 {open_count} 条未决质询，结论仅作参考"
    return "低：未在轮数上限内收敛，结论仅作参考"
