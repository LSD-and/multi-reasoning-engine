"""确定性 Mock 模型：不联网，用固定剧本跑通完整辩论链路。

剧本设计：
- 第 1 轮：A 给方案 → B 从成本/指标视角质询 2 条 → A 修订 → C 深挖执行主体 → B 修订；
- 第 2 轮：质询枯竭，结论不再变化，触发「质询枯竭 + 差分收敛」。
"""

from __future__ import annotations

import json
from typing import Any

from app.providers.base import LLMProvider, ProviderError


class MockProvider(LLMProvider):
    name = "mock"

    async def complete(
        self,
        *,
        system: str,
        user: str,
        role: str,
        context: dict[str, Any],
    ) -> str:
        handlers = {
            "solver": self._solve,
            "critic": self._critique,
            "responder": self._respond,
            "finalizer": self._finalize,
        }
        handler = handlers.get(role)
        if handler is None:
            raise ProviderError(f"Mock 不支持角色：{role}")
        return json.dumps(handler(context), ensure_ascii=False)

    # ------------------------------------------------------------------
    # 角色剧本
    # ------------------------------------------------------------------

    @staticmethod
    def _topic(context: dict[str, Any]) -> str:
        question = str(context.get("question") or "当前问题").strip()
        question = " ".join(question.split())
        return question[:60] + ("…" if len(question) > 60 else "")

    def _solve(self, context: dict[str, Any]) -> dict[str, Any]:
        topic = self._topic(context)
        mode = str(context.get("mode") or "debate")
        if mode == "report":
            return self._solve_report(context)
        if mode == "paper":
            return {
                "conclusion": (
                    f"围绕「{topic}」，中心论点是：现有证据支持一个有条件成立的判断，"
                    "其成立依赖样本代表性与机制解释，而不能仅由相关性推出。"
                ),
                "assumptions": [
                    "核心概念在全文保持同一界定",
                    "所用样本能够代表目标总体",
                    "观察到的关联可由提出的机制解释",
                ],
                "claims": [
                    {
                        "text": "分论点一：现象层面的关联在多个独立样本中稳定出现",
                        "evidence": [
                            "多来源数据呈现同向趋势",
                            "上传资料中的案例可作为初步佐证",
                        ],
                    },
                    {
                        "text": "分论点二：提出的机制能解释该关联，并排除主要竞争性解释",
                        "evidence": [
                            "机制在相近情境中重复出现",
                            "竞争性解释难以解释关键反例",
                        ],
                    },
                    {
                        "text": "分论点三：结论适用范围有限，需要明确边界条件",
                        "evidence": ["不同场景下效应强度存在差异"],
                    },
                ],
            }
        return {
            "conclusion": (
                f"针对「{topic}」，建议按「澄清约束 → 最小可逆路径 → 分阶段验证 → 保留回滚」"
                "四步推进：先用低成本试点获取证据，再按证据扩大范围，任一步不达标即停止。"
            ),
            "assumptions": [
                "存在可观测、可复核的验证指标",
                "允许在受控范围内试错并承担有限成本",
                "决策者事先明确止损授权",
            ],
            "claims": [
                {
                    "text": "方案应拆成可独立验证的最小步骤，避免一次性整体改造",
                    "evidence": [
                        "小步改造失败时可低成本回滚",
                        "工程实践中大爆炸式改造的失败率更高",
                    ],
                },
                {
                    "text": "每一步都必须预先定义可观测的成功判据与证伪条件",
                    "evidence": ["没有判据时无法区分偶然成功与真实收益"],
                },
            ],
        }

    def _solve_report(self, context: dict[str, Any]) -> dict[str, Any]:
        headings = [
            str(item).strip()
            for item in (context.get("template_headings") or [])
            if str(item).strip()
        ] or ["背景与目标", "现状与数据", "分析", "结论与建议"]
        template_name = str(context.get("template_name") or "报告").strip() or "报告"

        sections: list[str] = []
        claims: list[dict[str, Any]] = []
        for index, heading in enumerate(headings):
            if index == len(headings) - 1:
                body = "（本节需要补充可核验的数据与结论。）\n\n【待补充：本节的量化数据与决策依据】"
                status = "待补充"
                evidence = ["资料未覆盖本节所需数据"]
            else:
                body = (
                    "根据上传资料整理：本节围绕模板要求给出事实、判断与依据。"
                    "涉及具体数字与出处的内容需与资料原文核对。"
                )
                status = "已填充"
                evidence = ["上传资料"]
            sections.append(f"## {heading}\n\n{body}")
            claims.append(
                {"text": f"章节「{heading}」：{status}", "evidence": evidence}
            )

        report = (
            f"# {template_name}\n\n"
            "> 本报告由 Mock 确定性引擎生成，仅用于演示补全与完整性审查流程。\n\n"
            + "\n\n".join(sections)
            + "\n\n## 结论\n\n按模板完成主体补全，标出的待补充项需要人工核实后再定稿。"
        )
        return {
            "conclusion": (
                f"报告初稿：已按模板补全 {max(0, len(headings) - 1)} / "
                f"{len(headings)} 节，仍有待补充项。"
            ),
            "assumptions": [
                "上传资料足以支撑各章节的事实性陈述",
                "模板标题与章节顺序保持不变",
            ],
            "claims": claims,
            "report": report,
        }

    def _critique(self, context: dict[str, Any]) -> dict[str, Any]:
        actor = str(context.get("actor") or "B")
        round_no = int(context.get("round") or 1)
        claim_keys = [
            str(item.get("key"))
            for item in context.get("claims", [])
            if item.get("key")
        ]

        if round_no >= 2:
            return {"questions": []}

        if str(context.get("mode") or "debate") == "report":
            first = claim_keys[0] if claim_keys else None
            second = claim_keys[1] if len(claim_keys) > 1 else first
            if actor == "C":
                return {
                    "questions": [
                        {
                            "text": (
                                "报告的章节编号与术语是否前后一致？结论是否被正文数据支撑，"
                                "而不是只在结尾重复？"
                            ),
                            "falsify_if": (
                                "若结论无法由正文数据推出，或术语前后不一致，则报告不完整"
                            ),
                            "claim_ref": first,
                            "severity": "medium",
                        }
                    ]
                }
            return {
                "questions": [
                    {
                        "text": (
                            "对照模板，是否仍有章节缺失或只有占位符？"
                            "【待补充】项是否说明了到底缺什么？"
                        ),
                        "falsify_if": (
                            "若存在缺失章节，或待补充项未说明缺什么，则报告不完整"
                        ),
                        "claim_ref": first,
                        "severity": "high",
                    },
                    {
                        "text": (
                            "报告中的数字与结论是否都能在上传资料中找到依据？"
                            "是否存在没有出处的断言？"
                        ),
                        "falsify_if": (
                            "若关键数字或结论无法追溯到资料，则报告不成立"
                        ),
                        "claim_ref": second,
                        "severity": "high",
                    },
                ]
            }

        if str(context.get("mode") or "debate") == "paper":
            if actor == "C":
                return {
                    "questions": [
                        {
                            "text": (
                                "论证没有说明文献缺口：本文与既有研究的关键差异是什么？"
                                "若差异不成立，中心论点是否仍有增量？"
                            ),
                            "falsify_if": (
                                "若既有文献已给出相同结论且证据更强，则本文的论证增量不成立"
                            ),
                            "claim_ref": claim_keys[0] if claim_keys else None,
                            "severity": "medium",
                        }
                    ]
                }
            first = claim_keys[0] if claim_keys else None
            second = claim_keys[1] if len(claim_keys) > 1 else first
            return {
                "questions": [
                    {
                        "text": (
                            "分论点一的样本是否能代表目标总体？"
                            "若样本来自单一场景，关联的稳定性是否被高估？"
                        ),
                        "falsify_if": "若样本仅覆盖单一场景，则分论点一不能推广",
                        "claim_ref": first,
                        "severity": "high",
                    },
                    {
                        "text": (
                            "分论点二是否把相关误认为因果？"
                            "是否存在能同时解释现象与反例的竞争性机制？"
                        ),
                        "falsify_if": "若竞争性解释同样能解释关键证据，则因果机制不成立",
                        "claim_ref": second,
                        "severity": "high",
                    },
                ]
            }

        if actor == "C":
            target_key = claim_keys[0] if claim_keys else None
            return {
                "questions": [
                    {
                        "text": (
                            "B 的质询只覆盖技术与成本判据，没有覆盖执行主体："
                            "当指标恶化时，谁有权、按什么流程触发回滚？"
                        ),
                        "falsify_if": "若没有明确的回滚责任人与触发流程，方案在异常时会继续推进",
                        "claim_ref": target_key,
                        "severity": "medium",
                    }
                ]
            }

        first = claim_keys[0] if claim_keys else None
        second = claim_keys[1] if len(claim_keys) > 1 else first
        return {
            "questions": [
                {
                    "text": (
                        "你给出的路径缺少成本侧证据：如果试点指标变好，"
                        "但迁移与长期维护成本上升，这个方案是否仍然成立？"
                    ),
                    "falsify_if": "若试点收益无法覆盖迁移与维护成本，则该路径不成立",
                    "claim_ref": first,
                    "severity": "high",
                },
                {
                    "text": (
                        "结论依赖的验证指标是否可能被局部优化？"
                        "由谁复核指标没有被挑选性使用？"
                    ),
                    "falsify_if": "若指标可被局部优化而整体无改善，则判据失效",
                    "claim_ref": second,
                    "severity": "high",
                },
            ]
        }

    def _respond(self, context: dict[str, Any]) -> dict[str, Any]:
        actor = str(context.get("actor") or "A")
        questions = context.get("questions") or []
        conclusion = str(context.get("conclusion") or "")
        mode = str(context.get("mode") or "debate")
        paper = mode == "paper"
        report = mode == "report"

        claim_texts = {
            str(item.get("key")): str(item.get("text") or "")
            for item in (context.get("claims") or [])
        }

        def revised_text(ref: Any, suffix: str) -> str:
            base = claim_texts.get(str(ref or ""), "").strip() or "该主张"
            return f"{base}（{suffix}）"

        answers: list[dict[str, Any]] = []
        for question in questions:
            qid = str(question.get("key"))
            claim_ref = question.get("claim_ref")
            falsify_if = str(question.get("falsify_if") or "未给出证伪条件")

            if actor == "A" and report:
                answers.append(
                    {
                        "question_id": qid,
                        "answer": (
                            "接受该完整性意见。将按资料补充缺失章节的依据，"
                            "并把无法核实的内容明确标为【待补充】，不编造数据。"
                        ),
                        "verdict": "concede",
                        "revision": (
                            {
                                "claim_ref": claim_ref,
                                "change": "补充章节依据并保留待补充标记",
                                "why": "让报告完整度与资料覆盖范围一致",
                                "new_text": revised_text(
                                    claim_ref, "已补充资料依据并保留待补充标记"
                                ),
                            }
                            if claim_ref
                            else None
                        ),
                    }
                )
            elif actor == "A" and paper:
                answers.append(
                    {
                        "question_id": qid,
                        "answer": (
                            f"接受该审稿意见的约束条件「{falsify_if}」。"
                            "补充说明：本文将明确样本边界，并给出竞争性解释的排除标准；"
                            "在补充证据前，收窄结论的适用范围。"
                        ),
                        "verdict": "defend",
                        "revision": (
                            {
                                "claim_ref": claim_ref,
                                "change": "补充样本边界、竞争性解释与证据来源",
                                "why": "让分论点的适用范围与证据强度匹配",
                            }
                            if claim_ref
                            else None
                        ),
                    }
                )
            elif actor == "A":
                answers.append(
                    {
                        "question_id": qid,
                        "answer": (
                            f"回应该质询。按「{falsify_if}」反向设置检查点："
                            "先采集基线数据与成本核算，再设定止损阈值；触发阈值立即回滚，"
                            "并把复核结果写入决策记录。"
                        ),
                        "verdict": "defend",
                        "revision": (
                            {
                                "claim_ref": claim_ref,
                                "change": "补充成本上限、止损阈值与独立复核人",
                                "why": "将成本与指标操纵风险变成可执行的检查点",
                            }
                            if claim_ref
                            else None
                        ),
                    }
                )
            elif paper:
                answers.append(
                    {
                        "question_id": qid,
                        "answer": (
                            "接受该文献缺口质询。补充与既有研究的对比维度，"
                            "并把本文增量限定在可核验的样本与机制范围内。"
                        ),
                        "verdict": "concede",
                        "revision": (
                            {
                                "claim_ref": claim_ref,
                                "change": "补充文献对比与增量边界",
                                "why": "避免把既有结论重复包装为新发现",
                                "new_text": revised_text(
                                    claim_ref, "已限定文献增量与样本边界"
                                ),
                            }
                            if claim_ref
                            else None
                        ),
                    }
                )
            else:
                answers.append(
                    {
                        "question_id": qid,
                        "answer": (
                            "接受该质询。补充组织前置条件：每个阶段指定唯一回滚责任人，"
                            "并预设触发条件与升级路径；责任人不明确则不启动该阶段。"
                        ),
                        "verdict": "concede",
                        "revision": (
                            {
                                "claim_ref": claim_ref,
                                "change": "增加回滚责任人与触发流程",
                                "why": "避免异常时无人决策、方案惯性推进",
                                "new_text": revised_text(
                                    claim_ref, "并预先指定唯一回滚责任人与触发流程"
                                ),
                            }
                            if claim_ref
                            else None
                        ),
                    }
                )

        payload: dict[str, Any] = {"answers": answers}

        if actor == "A" and report:
            payload["conclusion"] = (
                conclusion
                + " 定稿前仍需补齐待补充项，并核对关键数字的出处。"
            )
            payload["rejected_options"] = [
                {
                    "option": "用套话填满缺失章节",
                    "reason": "没有资料支撑的段落会降低报告可信度",
                }
            ]
        elif actor == "A" and paper:
            payload["conclusion"] = (
                conclusion + " 结论收窄为条件性命题：仅在样本边界与机制前提成立时有效。"
            )
            payload["rejected_options"] = [
                {
                    "option": "仅凭相关性直接推出因果结论",
                    "reason": "缺少机制证据与竞争性解释排除",
                }
            ]
        elif actor == "A":
            payload["conclusion"] = (
                conclusion
                + " 同时为每一步设置成本上限、止损阈值与独立复核人，触发即回滚。"
            )
            payload["rejected_options"] = [
                {
                    "option": "一次性全量替换现有方案",
                    "reason": "缺少分批验证与回滚点，失败成本不可控",
                }
            ]
        elif report:
            payload["divergences"] = [
                {
                    "point": "待补充项的取舍",
                    "a_view": "保留【待补充】标记，交由业务方补齐",
                    "b_view": "先按现有资料给出估计值，并标注假设",
                }
            ]
        elif paper:
            payload["divergences"] = [
                {
                    "point": "结论边界",
                    "a_view": "结论在单一样本情境内成立即可",
                    "b_view": "至少需要两个独立情境复制后才可推广",
                }
            ]
        else:
            payload["divergences"] = [
                {
                    "point": "试点范围",
                    "a_view": "先在单一业务线试点 2 周，聚焦验证判据",
                    "b_view": "至少在两条业务线并行试点，以排除样本偏差",
                }
            ]

        return payload

    def _finalize(self, context: dict[str, Any]) -> dict[str, Any]:
        headings = [
            str(item).strip()
            for item in (context.get("template_headings") or [])
            if str(item).strip()
        ] or ["背景与目标", "现状与数据", "分析", "结论与建议"]
        template_name = str(context.get("template_name") or "报告").strip() or "报告"
        draft = str(context.get("draft_report") or "").strip()
        if not draft:
            draft = f"# {template_name}\n\n（初稿为空，以下按模板生成骨架。）"

        unresolved = [
            str(item.get("text") or "").strip()
            for item in (context.get("questions") or [])
            if item.get("status") in ("open", "unresolved")
        ]
        missing = ["关键指标的量化数据与口径", "结论的适用范围与反例"]
        missing.extend([text[:60] for text in unresolved if text][:2])

        sections: list[dict[str, str]] = []
        for index, heading in enumerate(headings):
            if index == len(headings) - 1:
                sections.append(
                    {
                        "name": heading,
                        "status": "partial",
                        "note": "结论已给出，但缺量化依据与适用边界",
                    }
                )
            else:
                sections.append(
                    {"name": heading, "status": "filled", "note": "已按资料补全"}
                )

        appendix = "\n\n## 完整性说明（自动生成）\n\n" + "\n".join(
            f"- 待补充：{item}" for item in missing
        )
        return {
            "completeness": 82,
            "sections": sections,
            "missing": missing,
            "conclusion": (
                "报告已按模板补全，完整度 82%：仍需补充量化数据与结论适用范围。"
            ),
            "report": draft + appendix,
            "template_fills": [
                {"id": slot["id"], "text": "【待补充：Mock 模式仅验证模板填充，请使用真实模型生成正文】"}
                for slot in context.get("template_slots", [])
                if not slot["text"].strip() or "待补充" in slot["text"] or "{{" in slot["text"]
            ],
        }
