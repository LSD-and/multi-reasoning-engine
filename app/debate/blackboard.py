"""共享黑板：所有角色只读写结构化状态，避免把全文反复塞回上下文。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.debate.types import (
    Attachment,
    Claim,
    Divergence,
    Question,
    RejectedOption,
    Revision,
)


@dataclass
class Blackboard:
    question: str
    attachments: list[Attachment] = field(default_factory=list)
    template: Attachment | None = None
    report_md: str = ""
    report_meta: dict = field(default_factory=dict)
    template_slots: list[dict] = field(default_factory=list)
    conclusion: str = ""
    assumptions: list[str] = field(default_factory=list)
    claims: list[Claim] = field(default_factory=list)
    questions: list[Question] = field(default_factory=list)
    revisions: list[Revision] = field(default_factory=list)
    divergences: list[Divergence] = field(default_factory=list)
    rejected: list[RejectedOption] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    conclusion_support: list[str] = field(default_factory=list)
    _claim_seq: int = 0
    _question_seq: int = 0

    # --- 主张 ---

    def add_claim(self, text: str, evidence: list[str], round_no: int = 0) -> Claim:
        self._claim_seq += 1
        claim = Claim(
            key=f"C{self._claim_seq}",
            text=text,
            evidence=list(evidence),
            round_no=round_no,
        )
        self.claims.append(claim)
        return claim

    def get_claim(self, key: str) -> Claim | None:
        return next((claim for claim in self.claims if claim.key == key), None)

    def add_evidence(self, key: str, evidence: str) -> bool:
        claim = self.get_claim(key)
        if claim is None:
            return False
        claim.evidence.append(evidence)
        return True

    @property
    def claim_keys(self) -> list[str]:
        return [claim.key for claim in self.claims]

    # --- 质询 ---

    def add_question(
        self,
        *,
        by: str,
        target: str,
        text: str,
        falsify_if: str,
        claim_ref: str | None = None,
        round_no: int = 0,
        severity: str = "medium",
    ) -> Question:
        self._question_seq += 1
        clean_severity = severity if severity in {"high", "medium", "low"} else "medium"
        question = Question(
            key=f"Q{self._question_seq}",
            by=by,
            target=target,
            text=text,
            falsify_if=falsify_if,
            claim_ref=claim_ref,
            round_no=round_no,
            severity=clean_severity,
        )
        self.questions.append(question)
        return question

    def answer(self, question: Question, text: str, verdict: str = "defend") -> None:
        """写入应答结果。

        defend  -> answered：质询被驳回，不再攻击；
        concede -> conceded：质询成立，攻击保留，直到给出改写后的主张；
        unresolved -> unresolved：无法判定，攻击保留。
        """
        question.answer = text
        question.verdict = verdict
        question.attempts += 1
        if verdict == "unresolved":
            question.status = "unresolved"
        elif verdict == "concede":
            question.status = "conceded"
        else:
            question.status = "answered"

    def resolve_question(self, question: Question) -> None:
        """修订后质询不再适用于新主张，标记为已解决。"""
        question.status = "revised"

    def update_claim_text(self, key: str, text: str) -> bool:
        claim = self.get_claim(key)
        clean = (text or "").strip()
        if claim is None or not clean:
            return False
        claim.text = clean
        return True

    def add_warning(self, text: str) -> None:
        message = (text or "").strip()
        if message and message not in self.warnings:
            self.warnings.append(message)

    def open_questions(self) -> list[Question]:
        return [question for question in self.questions if question.status == "open"]

    def unresolved_questions(self) -> list[Question]:
        # conceded = 接受了质询但还没改写主张，攻击仍然有效，必须算作未解决。
        return [
            question
            for question in self.questions
            if question.status in ("open", "unresolved", "conceded")
        ]

    # --- 修订 / 分歧 / 否决 ---

    def add_revision(
        self,
        *,
        round_no: int,
        actor: str,
        claim_ref: str | None,
        change: str,
        why: str,
    ) -> None:
        self.revisions.append(
            Revision(
                round_no=round_no,
                actor=actor,
                claim_ref=claim_ref,
                change=change,
                why=why,
            )
        )

    def add_divergence(
        self, *, round_no: int, point: str, a_view: str, b_view: str
    ) -> None:
        key = _norm(point)
        for item in self.divergences:
            if _norm(item.point) == key:
                item.a_view = a_view or item.a_view
                item.b_view = b_view or item.b_view
                item.round_no = round_no
                return
        self.divergences.append(
            Divergence(round_no=round_no, point=point, a_view=a_view, b_view=b_view)
        )

    def reject(self, *, round_no: int, option: str, reason: str) -> None:
        key = _norm(option)
        for item in self.rejected:
            if _norm(item.option) == key:
                item.reason = reason or item.reason
                item.round_no = round_no
                return
        self.rejected.append(
            RejectedOption(round_no=round_no, option=option, reason=reason)
        )


def _norm(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text or "").lower()
