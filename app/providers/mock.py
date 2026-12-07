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

        answers: list[dict[str, Any]] = []
        for question in questions:
            qid = str(question.get("key"))
            claim_ref = question.get("claim_ref")
            falsify_if = str(question.get("falsify_if") or "未给出证伪条件")

            if actor == "A":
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
                            }
                            if claim_ref
                            else None
                        ),
                    }
                )

        payload: dict[str, Any] = {"answers": answers}

        if actor == "A":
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
        else:
            payload["divergences"] = [
                {
                    "point": "试点范围",
                    "a_view": "先在单一业务线试点 2 周，聚焦验证判据",
                    "b_view": "至少在两条业务线并行试点，以排除样本偏差",
                }
            ]

        return payload
