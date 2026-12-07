"""三个角色：求解者 A、质询者 B、深挖者 C。

角色只负责：构造提示词 → 调用 provider → 解析 JSON → 写黑板。
所有判断逻辑（收敛、存活集）都在 convergence.py 中，便于单测。
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

from app.debate.blackboard import Blackboard
from app.debate.convergence import text_similarity
from app.debate.types import Question
from app.providers.base import LLMProvider


class RoleOutputError(RuntimeError):
    """模型输出不符合角色契约。"""


SYSTEM_BASE = (
    "你是「Multi 论证引擎」中的角色。系统的目标不是让某个模型赢，"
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


def _reference_block(blackboard: Blackboard) -> str:
    """把用户上传的资料整理成提示词片段；没有资料时返回空串。"""
    if not blackboard.attachments:
        return ""
    blocks = [f"【{item.name}】\n{item.text}" for item in blackboard.attachments]
    return (
        "\n\n用户上传的参考资料（只在相关时引用，引用时注明文件名；"
        "不得编造资料中没有的内容）：\n" + "\n\n".join(blocks)
    )


def _template_block(blackboard: Blackboard) -> str:
    """报告模板片段；report 模式下每个角色都能看到原始章节结构。"""
    if blackboard.template is None:
        return ""
    return (
        "\n\n报告模板（必须保留原有章节标题、编号与顺序，不得删减章节）：\n"
        + blackboard.template.text
    )


def _template_headings(text: str) -> list[str]:
    """从模板中抽取章节标题，供 mock 剧本按模板结构生成报告。"""
    headings: list[str] = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            name = stripped.lstrip("#").strip()
        elif re.match(
            r"^(第[一二三四五六七八九十\d]+[章节部分]|[一二三四五六七八九十]+、|\d+[.、])",
            stripped,
        ):
            name = stripped
        else:
            continue
        name = name.strip("：: ")
        if name and name not in headings:
            headings.append(name)
    return headings


# ---------------------------------------------------------------------------
# 求解者 A
# ---------------------------------------------------------------------------

class Solver:
    name = "A"

    def __init__(self, mode: str = "debate") -> None:
        self.mode = mode

    def _system(self) -> str:
        if self.mode == "report":
            return (
                SYSTEM_BASE
                + "\n你是「报告撰写者 A」。用户会给出报告模板和资料，你要逐节把模板补全成一份完整报告。"
                "\n硬性规则："
                "\n- 保留模板的章节标题、编号和顺序，不得删除、合并或改变章节；"
                "\n- 只使用用户提供的资料与问题中明确给出的事实，不得编造数据、引用或结论；"
                "\n- 资料没有覆盖的内容，写「【待补充：需要什么信息】」，不要用套话填充；"
                "\n- 每一节都要具体、可核验，避免空泛表述。"
                "\n输出 JSON，字段："
                '{"conclusion": "补全情况概述（已填 X 节 / 待补 Y 节）", '
                '"assumptions": ["报告依赖的前提或口径"], '
                '"claims": [{"text": "章节「标题」：填写状态与依据", "evidence": ["引用的资料名或缺失说明"]}], '
                '"report": "按模板补全后的完整 Markdown 报告"}'
                "\nclaims 每个章节一条，不限条数；审查须覆盖报告全部章节；report 必须非空。"
            )
        if self.mode == "paper":
            return (
                SYSTEM_BASE
                + "\n你是「论文论证构建者 A」。任务不是写整篇论文，而是搭建可经受同行质询的论证骨架："
                "中心论点清晰、分论点相互独立、证据可核验，并主动暴露可被反驳之处。"
                "\n输出 JSON，字段："
                '{"conclusion": "中心论点（一句完整、可被反驳的命题）", '
                '"assumptions": ["论证前提或概念界定"], '
                '"claims": [{"text": "分论点", "evidence": ["可核验依据；引用上传资料时注明文件名"]}]}'
                "\n分论点控制在 2~4 条，彼此独立，每条都能被单独证伪；不要写摘要、引言或文献综述。"
            )
        return (
            SYSTEM_BASE
            + "\n你是「求解者 A」。你需要给出第一版可执行方案，并主动暴露前提假设。"
            "\n输出 JSON，字段："
            '{"conclusion": "完整结论", "assumptions": ["前提假设"], '
            '"claims": [{"text": "可被质询的主张", "evidence": ["证据或推理依据"]}]}'
            "\n主张控制在 2~4 条；每条主张都必须能被质询。"
        )

    def _user(self, blackboard: Blackboard) -> str:
        if self.mode == "report":
            return (
                f"报告主题与补充要求：\n{blackboard.question}\n"
                + _template_block(blackboard)
                + _reference_block(blackboard)
                + "\n请逐节补全模板并输出完整报告。资料未覆盖处标注【待补充：……】，不要编造。"
            )
        if self.mode == "paper":
            return (
                f"研究问题：\n{blackboard.question}\n"
                + _reference_block(blackboard)
                + "\n请搭建论证骨架：中心论点清晰、分论点独立、证据可核验；不要写成论文正文。"
            )
        return (
            f"待解决问题：\n{blackboard.question}\n"
            + _reference_block(blackboard)
            + "\n请给出第一版方案。要求：结论具体可执行，主张可被证伪，假设显式写出。"
        )

    async def solve(
        self, provider: LLMProvider, blackboard: Blackboard, round_no: int = 0
    ) -> None:
        raw = await provider.complete(
            system=self._system(),
            user=self._user(blackboard),
            role="solver",
            context={
                "question": blackboard.question,
                "round": round_no,
                "mode": self.mode,
                "template_name": blackboard.template.name if blackboard.template else "",
                "template_headings": (
                    _template_headings(blackboard.template.text)
                    if blackboard.template
                    else []
                ),
            },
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

        if self.mode == "report":
            report = str(data.get("report") or "").strip()
            if not report:
                raise RoleOutputError("报告撰写者未返回 report 内容")
            blackboard.report_md = report

        for item in (claims_data if self.mode == "report" else claims_data[:6]):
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
        blackboard.conclusion_support = list(blackboard.claim_keys)


# ---------------------------------------------------------------------------
# 质询者 B / 深挖者 C
# ---------------------------------------------------------------------------

class Critic:
    def __init__(self, actor: str, target: str, mode: str = "debate") -> None:
        self.actor = actor
        self.target = target
        self.mode = mode

    def _system(self) -> str:
        if self.mode == "report":
            if self.actor == "C":
                focus = (
                    "你是「报告审稿人 C」。检查格式、结构与一致性：章节是否完整、"
                    "术语与口径是否统一、结论是否被正文支撑、引用是否真实存在，"
                    "不要重复 B 已提的问题。"
                )
            else:
                focus = (
                    f"你是「完整性审查员 {self.actor}」。逐节对照模板检查：哪些章节缺失、"
                    "哪些内容只是占位或空话、哪些数字/结论与上传资料矛盾、"
                    "哪些断言没有依据。"
                )
            return (
                SYSTEM_BASE
                + "\n" + focus
                + "\n规则：质询必须指向具体章节；falsify_if 必须可判定；"
                "不要提泛泛的“是否完整”问题；检查全部章节，不受 claims 数量限制，未绑定主张时 claim_ref=null。"
                "\n输出 JSON："
                '{"questions": [{"text": "质询", "falsify_if": "若……则该章节不完整或不成立", '
                '"claim_ref": "C1", "severity": "high|medium|low"}]}'
                '\n最多 2 条；若没有新的可证伪问题，返回 {"questions": []}。'
            )
        if self.mode == "paper":
            if self.actor == "C":
                focus = (
                    "你是「审稿人 C」。攻击前面质询本身的盲区：文献缺口、方法局限、"
                    "外部效度、可复现性、伦理与数据可得性，不要重复 B 已提的问题。"
                )
            else:
                focus = (
                    f"你是「同行评审 {self.actor}」。指出论证中可能推翻中心论点的漏洞："
                    "论据不足以支撑分论点、样本或数据代表性、相关与因果混淆、"
                    "概念滑移、反例、竞争性解释。"
                )
            return (
                SYSTEM_BASE
                + "\n" + focus
                + "\n规则：质询必须指向具体分论点；falsify_if 必须可判定；不要问泛泛的问题。"
                "\n输出 JSON："
                '{"questions": [{"text": "质询", "falsify_if": "若……则分论点或中心论点不成立", '
                '"claim_ref": "C1", "severity": "high|medium|low"}]}'
                '\n最多 2 条；若没有新的可证伪问题，返回 {"questions": []}。'
            )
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
        if self.mode == "report":
            if self.actor == "C":
                focus = (
                    "请以审稿人视角做第二轮检查：格式与结构、术语一致性、数据口径、"
                    f"结论是否有正文支撑，不要重复 {self.target} 已经提过的问题。"
                )
            else:
                focus = (
                    "请逐节对照模板与资料，质询仍然缺失、自相矛盾或没有依据的内容，"
                    "每条质询都要能指出一个具体章节的问题。"
                )
        elif self.mode == "paper":
            if self.actor == "C":
                focus = (
                    "请以审稿人视角做第二轮深挖：文献缺口、方法局限、外部效度与可复现性，"
                    f"不要重复 {self.target} 已经提过的问题。"
                )
            else:
                focus = (
                    "请从逻辑与证据出发质询：分论点的论据是否充分、"
                    "是否存在反例或竞争性解释，每条质询都要能推翻一条具体分论点。"
                )
        elif self.actor == "C":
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
            f"已经提出的质询：\n{asked}\n"
            + ("\n\n当前报告正文：\n" + blackboard.report_md if self.mode == "report" else "")
            + _template_block(blackboard)
            + _reference_block(blackboard)
            + f"\n当前是第 {round_no} 轮。{focus}"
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
                "mode": self.mode,
            },
        )
        data = parse_json_object(raw)
        items = data.get("questions")
        if not isinstance(items, list):
            raise RoleOutputError("质询者未返回 questions 列表")

        if len(items) > 2:
            blackboard.add_warning(
                f"{self.actor} 第 {round_no} 轮返回 {len(items)} 条质询，已保留前 2 条"
            )
        created: list[Question] = []

        for item in items[:2]:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            falsify_if = str(item.get("falsify_if") or "").strip()
            if not text or not falsify_if:
                continue
            # 语义去重：模型换个说法重复提问也视为重复
            if any(
                text_similarity(text, question.text) >= 0.8
                for question in blackboard.questions
            ):
                continue
            claim_ref = item.get("claim_ref")
            if not isinstance(claim_ref, str) or blackboard.get_claim(claim_ref) is None:
                claim_ref = None
            if claim_ref and sum(
                1 for question in blackboard.questions if question.claim_ref == claim_ref
            ) >= 3:
                blackboard.add_warning(
                    f"主张 {claim_ref} 的质询已达上限，已跳过一条新质询"
                )
                continue
            severity = str(item.get("severity") or "medium").lower()
            created.append(
                blackboard.add_question(
                    by=self.actor,
                    target=self.target,
                    text=text,
                    falsify_if=falsify_if,
                    claim_ref=claim_ref,
                    round_no=round_no,
                    severity=severity,
                )
            )
        return created


# ---------------------------------------------------------------------------
# 应答者 A / B
# ---------------------------------------------------------------------------

class Responder:
    def __init__(self, actor: str, mode: str = "debate") -> None:
        self.actor = actor
        self.mode = mode

    def _system(self) -> str:
        if self.mode == "report":
            return (
                SYSTEM_BASE
                + f"\n你是报告补全中的「{self.actor}」。逐条回应完整性质询，必须直面 falsify_if。"
                "\n- 质询成立：verdict=concede，说明将补哪一节、补什么；"
                "\n- 质询不成立：verdict=defend，引用资料中的原文或位置；"
                "\n- 无法判定：verdict=unresolved，写清缺什么信息。"
                "\n输出 JSON："
                '{"answers": [{"question_id": "Q1", "answer": "回答", '
                '"verdict": "defend|concede|unresolved", '
                '"revision": {"claim_ref": "C1", "change": "改了什么", "why": "为什么", '
                '"new_text": "改写后的完整主张；接受质询时必须给出"} }], '
                '"conclusion": "若完整性结论变化，给出新的完整性概述；否则省略", '
                '"conclusion_supports": ["C1"], '
                '"rejected_options": [{"option": "被否决的写法", "reason": "理由"}], '
                '"divergences": [{"point": "分歧点", "a_view": "A 主张", "b_view": "B 主张"}]}'
                "\n不得漏答任何质询，也不得编造资料中不存在的数据。"
                "\nrevision 只是修订记录，不会计入证据；verdict=concede 时必须用 new_text 给出改写后的主张，"
                "否则该质询会继续攻击原主张。"
            )
        if self.mode == "paper":
            return (
                SYSTEM_BASE
                + f"\n你是论文论证中的「{self.actor}」。逐条回应审稿意见，必须直面 falsify_if。"
                "\n- 质询成立：verdict=concede，并修订分论点或收窄中心论点的适用范围；"
                "\n- 质询不成立：verdict=defend，给出可核验证据；"
                "\n- 无法判定：verdict=unresolved，写清缺什么数据、文献或实验。"
                "\n输出 JSON："
                '{"answers": [{"question_id": "Q1", "answer": "回答", '
                '"verdict": "defend|concede|unresolved", '
                '"revision": {"claim_ref": "C1", "change": "改了什么", "why": "为什么", '
                '"new_text": "改写后的完整主张；接受质询时必须给出"} }], '
                '"conclusion": "若中心论点变化，给出完整新结论；否则省略", '
                '"conclusion_supports": ["C1"], '
                '"rejected_options": [{"option": "被否决的论证路径", "reason": "理由"}], '
                '"divergences": [{"point": "分歧点", "a_view": "A 主张", "b_view": "B 主张"}]}'
                "\n不得漏答任何质询。"
                "\nrevision 只是修订记录，不会计入证据；verdict=concede 时必须用 new_text 给出改写后的主张，"
                "否则该质询会继续攻击原主张。"
            )
        return (
            SYSTEM_BASE
            + f"\n你是「{self.actor}」。你需要逐条回答质询，必须直面 falsify_if。"
            "\n- 质询成立：verdict=concede，并给出对主张的修订；"
            "\n- 质询不成立：verdict=defend，说明证据；"
            "\n- 无法判定：verdict=unresolved，明确写出缺什么证据。"
            "\n输出 JSON："
            '{"answers": [{"question_id": "Q1", "answer": "回答", '
            '"verdict": "defend|concede|unresolved", '
            '"revision": {"claim_ref": "C1", "change": "改了什么", "why": "为什么", '
            '"new_text": "改写后的完整主张；接受质询时必须给出"} }], '
            '"conclusion": "若结论变化，给出完整新结论；否则省略", '
            '"conclusion_supports": ["C1"], '
            '"rejected_options": [{"option": "被否决的方案", "reason": "理由"}], '
            '"divergences": [{"point": "分歧点", "a_view": "A 主张", "b_view": "B 主张"}]}'
            "\n不得漏答任何质询。"
            "\nrevision 只是修订记录，不会计入证据；verdict=concede 时必须用 new_text 给出改写后的主张，"
            "否则该质询会继续攻击原主张。"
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
            f"当前结论：{blackboard.conclusion}\n"
            + ("\n\n当前报告正文：\n" + blackboard.report_md if self.mode == "report" else "")
            + _template_block(blackboard)
            + _reference_block(blackboard)
            + "\n\n需要逐条回答的质询：\n" + "\n".join(blocks)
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
                "mode": self.mode,
            },
        )
        data = parse_json_object(raw)
        answers = data.get("answers")
        if not isinstance(answers, list):
            raise RoleOutputError("应答者未返回 answers 列表")

        by_key = {question.key: question for question in questions}
        if len(answers) < len(questions):
            blackboard.add_warning(
                f"{self.actor} 第 {round_no} 轮漏答 "
                f"{len(questions) - len(answers)} 条质询，未答项保持未决"
            )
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
                new_text = str(revision.get("new_text") or "").strip()
                if isinstance(claim_ref, str) and (change or new_text):
                    # 修订必须改写主张，或至少留下修订记录；修订说明不会计入证据。
                    updated = blackboard.update_claim_text(claim_ref, new_text)
                    if updated and verdict == "concede":
                        # 接受质询并给出改写：原质询对改写后的主张不再成立。
                        blackboard.resolve_question(question)
                    blackboard.add_revision(
                        round_no=round_no,
                        actor=self.actor,
                        claim_ref=claim_ref,
                        change=change or new_text,
                        why=why,
                    )

        conclusion = data.get("conclusion")
        if isinstance(conclusion, str) and conclusion.strip():
            blackboard.conclusion = conclusion.strip()
            supports = data.get("conclusion_supports")
            if isinstance(supports, list):
                valid = [
                    key
                    for key in supports
                    if isinstance(key, str) and blackboard.get_claim(key) is not None
                ]
                if valid:
                    blackboard.conclusion_support = valid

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

# ---------------------------------------------------------------------------
# 报告定稿人 F
# ---------------------------------------------------------------------------

class Finalizer:
    """把模板、初稿、质询与应答汇总成最终报告，并给出逐节完整性清单。"""

    name = "F"

    def _system(self) -> str:
        return (
            SYSTEM_BASE
            + "\n你是「报告定稿人」。基于模板、初稿、质询与应答，输出最终报告。"
            "\n硬性规则："
            "\n- 保留模板的章节标题、编号和顺序；"
            "\n- 吸收已接受（concede）的修订与已 defend 的证据；"
            "\n- 未解决或缺少资料的内容，用「【待补充：……】」明确标注；"
            "\n- 不得编造数据、引用、结论或参考文献。"
            "\n输出 JSON，字段："
            '{"completeness": 0 到 100 的整数, '
            '"sections": [{"name": "章节标题", "status": "filled|partial|missing", "note": "说明"}], '
            '"missing": ["仍需补充的具体信息"], '
            '"conclusion": "一句话完整性结论（含完整度与主要缺口）", '
            '"report": "最终 Markdown 报告"}'
        )

    def _user(self, blackboard: Blackboard) -> str:
        qa = []
        for question in blackboard.questions:
            qa.append(
                f"- {question.key}（{question.by} 质询 {question.target}，"
                f"{question.status}，verdict={question.verdict}）\n"
                f"  质询：{question.text}\n"
                f"  证伪条件：{question.falsify_if}\n"
                f"  应答：{question.answer or '未回答'}"
            )
        qa_text = "\n".join(qa) or "- （本轮没有质询）"
        return (
            f"报告主题与要求：\n{blackboard.question}\n"
            + _template_block(blackboard)
            + _reference_block(blackboard)
            + "\n\n报告初稿：\n"
            + (blackboard.report_md or "（初稿为空，请直接按模板生成）")
            + "\n\n完整性质询与应答：\n" + qa_text
            + "\n\n修订记录（revisions）：\n"
            + json.dumps([vars(item) for item in blackboard.revisions], ensure_ascii=False)
            + ("\n\nWord 原模板段落定位：\n"
               + json.dumps(blackboard.template_slots, ensure_ascii=False)
               + '\n必须额外输出 template_fills: [{"id":"p序号","text":"该段落的最终纯文本"}]。'
               '逐一填写所有需要更新的正文和表格值；同一段落只能出现一次。'
               '保留标题、编号、表头、标签和固定说明，仅填写空白、占位符或更新正文。'
               '每项 text 是该段落完整文本，包含应保留的标签。'
               '表格必须按单元格中已有段落分别填写，不可输出 Markdown 表格替代。'
               '禁止创建新段落、新表格或追加正文；全部报告内容放入已有对应位置。'
               '段落不足时在对应正文段落中用换行组织内容。缺少资料标注【待补充：具体信息】。'
               if blackboard.template_slots else "")
            + "\n\n请输出定稿报告与逐节完整性清单。"
        )

    async def finalize(
        self, provider: LLMProvider, blackboard: Blackboard
    ) -> dict[str, Any]:
        raw = await provider.complete(
            system=self._system(),
            user=self._user(blackboard),
            role="finalizer",
            context={
                "question": blackboard.question,
                "mode": "report",
                "template_name": (
                    blackboard.template.name if blackboard.template else ""
                ),
                "template_headings": (
                    _template_headings(blackboard.template.text)
                    if blackboard.template
                    else []
                ),
                "draft_report": blackboard.report_md,
                "template_slots": blackboard.template_slots,
                "questions": [
                    {
                        "key": question.key,
                        "text": question.text,
                        "status": question.status,
                        "answer": question.answer,
                        "verdict": question.verdict,
                    }
                    for question in blackboard.questions
                ],
            },
        )
        data = parse_json_object(raw)
        report = data.get("report")
        if not isinstance(report, str) or not report.strip():
            raise RoleOutputError("定稿人 report 必须为非空字符串")
        report = report.strip()

        sections = data.get("sections")
        if not isinstance(sections, list) or not sections:
            raise RoleOutputError("定稿人 sections 必须为非空章节列表")
        for item in sections:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("name"), str)
                or not item["name"].strip()
                or item.get("status") not in ("filled", "partial", "missing")
                or not isinstance(item.get("note"), str)
            ):
                raise RoleOutputError("定稿人 sections 含非法章节")

        completeness = data.get("completeness")
        if (
            isinstance(completeness, bool)
            or not isinstance(completeness, (int, float))
            or not 0 <= completeness <= 100
            or not math.isfinite(completeness)
        ):
            raise RoleOutputError("定稿人 completeness 必须为 0 到 100 的有限数值")

        missing = data.get("missing")
        if not isinstance(missing, list) or any(not isinstance(item, str) for item in missing):
            raise RoleOutputError("定稿人 missing 必须为字符串列表")

        fills = None
        if blackboard.template_slots:
            from app.core.report import validate_template_fills

            try:
                fills = validate_template_fills(blackboard.template_slots, data.get("template_fills"))
            except ValueError as exc:
                raise RoleOutputError(str(exc)) from exc

        blackboard.report_md = report
        blackboard.report_meta = {
            "completeness": completeness,
            "sections": sections,
            "missing": missing,
        }
        if fills is not None:
            blackboard.report_meta["template_fills"] = fills
        conclusion = str(data.get("conclusion") or "").strip()
        if conclusion:
            blackboard.conclusion = conclusion
        return blackboard.report_meta
