"""共享黑板：所有角色只读写结构化状态，避免把全文反复塞回上下文。"""

from __future__ import annotations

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
    ) -> Question:
        self._question_seq += 1
        question = Question(
            key=f"Q{self._question_seq}",
            by=by,
            target=target,
            text=text,
            falsify_if=falsify_if,
            claim_ref=claim_ref,
            round_no=round_no,
        )
        self.questions.append(question)
        return question

    def answer(self, question: Question, text: str, verdict: str = "defend") -> None:
        question.answer = text
        question.verdict = verdict
        question.status = "unresolved" if verdict == "unresolved" else "answered"

    def open_questions(self) -> list[Question]:
        return [question for question in self.questions if question.status == "open"]

    def unresolved_questions(self) -> list[Question]:
        return [
            question
            for question in self.questions
            if question.status in ("open", "unresolved")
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
        self.divergences.append(
            Divergence(round_no=round_no, point=point, a_view=a_view, b_view=b_view)
        )

    def reject(self, *, round_no: int, option: str, reason: str) -> None:
        self.rejected.append(
            RejectedOption(round_no=round_no, option=option, reason=reason)
        )
