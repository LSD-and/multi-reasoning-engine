"""收敛判定与论证图的核心单测（不依赖数据库）。"""

from __future__ import annotations

from app.debate.blackboard import Blackboard
from app.debate.convergence import (
    build_attack_graph,
    build_stable_answer,
    evaluate_convergence,
    grounded_extension,
    judge_confidence,
    text_similarity,
)


def test_text_similarity_identical_and_empty():
    assert text_similarity("同一个结论", "同一个结论") == 1.0
    assert text_similarity("", "任何结论") == 0.0
    assert 0.0 < text_similarity("分阶段迁移方案", "分阶段迁移的方案") < 1.0


def test_grounded_extension_chain():
    # C -> B -> A：C 无攻击者，B 被 C 击败，A 因攻击者 B 被击败而存活
    accepted, rejected, undecided = grounded_extension(
        {"A", "B", "C"}, {("B", "A"), ("C", "B")}
    )
    assert accepted == {"A", "C"}
    assert rejected == {"B"}
    assert undecided == set()


def test_grounded_extension_cycle_is_undecided():
    accepted, rejected, undecided = grounded_extension({"A", "B"}, {("A", "B"), ("B", "A")})
    assert accepted == set()
    assert rejected == set()
    assert undecided == {"A", "B"}


def test_attack_graph_marks_open_question_as_attacker():
    board = Blackboard(question="测试问题")
    claim = board.add_claim("主张一", ["证据"])
    board.add_question(
        by="B",
        target="A",
        text="该主张是否成立？",
        falsify_if="若证据可被伪造则不成立",
        claim_ref=claim.key,
    )
    nodes, attacks = build_attack_graph(board)
    assert claim.key in nodes
    assert "ROOT" in nodes
    assert attacks == {("Q1", claim.key)}

    accepted, rejected, _ = grounded_extension(nodes, attacks)
    assert "Q1" in accepted
    assert claim.key in rejected


def test_convergence_with_exhausted_questions():
    board = Blackboard(question="测试问题")
    board.add_claim("主张一", ["证据一", "证据二"])
    board.conclusion = "稳定结论"

    result = evaluate_convergence(
        prev_conclusion="稳定结论",
        conclusion="稳定结论",
        blackboard=board,
        raised_count=0,
        round_no=1,
        max_rounds=2,
    )
    assert result.converged is True
    assert result.similarity == 1.0
    assert "质询枯竭" in result.reason


def test_convergence_stops_at_max_rounds():
    board = Blackboard(question="测试问题")
    board.add_claim("主张一", [])
    board.add_question(
        by="B",
        target="A",
        text="未回答的质询",
        falsify_if="若无法回答则不成立",
        claim_ref="C1",
    )
    board.conclusion = "新结论"

    result = evaluate_convergence(
        prev_conclusion="旧结论",
        conclusion="新结论",
        blackboard=board,
        raised_count=1,
        round_no=2,
        max_rounds=2,
    )
    assert result.converged is True
    assert "最大轮数" in result.reason
    assert result.out_set == ["C1"]


def test_stable_answer_grades_and_defeats():
    board = Blackboard(question="测试问题")
    confirmed = board.add_claim("有两条证据的主张", ["证据一", "证据二"])
    suspected = board.add_claim("只有一条证据的主张", ["证据一"])
    defeated = board.add_claim("被未决质询攻击的主张", ["证据一"])
    board.add_question(
        by="B",
        target="A",
        text="这条主张的成本如何覆盖？",
        falsify_if="若成本无法覆盖则不成立",
        claim_ref=defeated.key,
    )

    stable = build_stable_answer(board)
    grades = {item["key"]: item["grade"] for item in stable["supported"]}

    assert grades[confirmed.key] == "确认"
    assert grades[suspected.key] == "疑似"
    assert defeated.key in {item["key"] for item in stable["defeated"]}
    assert stable["evidence_summary"]["confirmed"] == 1
    assert stable["evidence_summary"]["defeated"] == 1
    assert stable["open_questions"][0]["key"] == "Q1"


def test_judge_confidence_levels():
    stable = {
        "open_questions": [],
        "defeated": [],
        "divergences": [],
    }
    assert judge_confidence("质询枯竭 + 差分收敛（相似度 1.00）", stable).startswith("高")

    stable_with_issues = {
        "open_questions": [{"key": "Q1"}],
        "defeated": [],
        "divergences": [],
    }
    assert judge_confidence("达到最大轮数上限（2 轮）", stable_with_issues).startswith("低")
