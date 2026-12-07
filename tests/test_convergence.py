"""收敛判定与论证图的核心单测（不依赖数据库）。"""

from __future__ import annotations

from app.debate.blackboard import Blackboard
from app.debate.types import Attachment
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
    board = Blackboard(
        question="测试问题",
        attachments=[
            Attachment(
                name="资料.md",
                text="迁移成本可由试点收益覆盖，运维成本按月核算，并由独立复核人确认。",
            )
        ],
    )
    confirmed = board.add_claim(
        "有两条可核验证据的主张",
        ["迁移成本可由试点收益覆盖", "运维成本按月核算"],
    )
    suspected = board.add_claim("只有一条证据的主张", ["迁移成本可由试点收益覆盖"])
    defeated = board.add_claim("被未决质询攻击的主张", ["迁移成本可由试点收益覆盖"])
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
        "root_status": "supported",
        "supported": [{"key": "C1"}],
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


def test_unverified_evidence_cannot_be_confirmed():
    """模型自述的证据无法在资料中核验时，最高只能是「疑似」。"""
    board = Blackboard(question="测试问题")
    board.add_claim("有两条模型自述证据的主张", ["模型自述证据甲", "模型自述证据乙"])

    stable = build_stable_answer(board)
    view = stable["supported"][0]
    assert view["verified_count"] == 0
    assert view["grade"] == "疑似"
    assert stable["evidence_summary"]["confirmed"] == 0


def test_concede_without_revision_keeps_attack():
    """接受质询但未改写主张，攻击边保留，主张应被判 defeated。"""
    board = Blackboard(question="测试问题")
    claim = board.add_claim("原主张", ["模型自述证据"])
    question = board.add_question(
        by="B",
        target="A",
        text="成本是否可以被覆盖？",
        falsify_if="若成本无法覆盖则不成立",
        claim_ref=claim.key,
    )
    board.answer(question, "接受，后续补充", "concede")

    _, attacks = build_attack_graph(board)
    assert (question.key, claim.key) in attacks
    stable = build_stable_answer(board)
    assert claim.key in {item["key"] for item in stable["defeated"]}


def test_concede_with_rewrite_resolves_question():
    board = Blackboard(question="测试问题")
    claim = board.add_claim("原主张", ["模型自述证据"])
    question = board.add_question(
        by="B",
        target="A",
        text="成本是否可以被覆盖？",
        falsify_if="若成本无法覆盖则不成立",
        claim_ref=claim.key,
    )
    board.answer(question, "接受并修订", "concede")
    board.update_claim_text(claim.key, "修订后主张：先小规模试点并设定成本上限")
    board.resolve_question(question)

    _, attacks = build_attack_graph(board)
    assert attacks == set()
    stable = build_stable_answer(board)
    assert claim.key in {item["key"] for item in stable["supported"]}


def test_low_severity_question_is_residual_not_lethal():
    board = Blackboard(question="测试问题")
    board.add_claim("主张", ["模型自述证据"])
    board.add_question(
        by="B",
        target="A",
        text="是否有长期维护成本的担忧？",
        falsify_if="若维护成本持续上升则需重估",
        severity="low",
    )
    board.conclusion = "稳定结论"

    _, attacks = build_attack_graph(board)
    assert attacks == set()

    result = evaluate_convergence(
        prev_conclusion="稳定结论",
        conclusion="稳定结论",
        blackboard=board,
        raised_count=0,
        round_no=1,
        max_rounds=2,
        threshold=0.8,
    )
    assert result.open_count == 0
    assert result.low_open_count == 1
    assert result.converged is True


def test_exhausted_questions_do_not_converge_if_conclusion_changed():
    """质询枯竭但结论仍在变化时，不应宣告收敛，应继续下一轮。"""
    board = Blackboard(question="测试问题")
    board.add_claim("主张一", [])
    board.conclusion = "新结论"

    result = evaluate_convergence(
        prev_conclusion="完全不同的旧结论表述",
        conclusion="新结论",
        blackboard=board,
        raised_count=0,
        round_no=1,
        max_rounds=3,
        threshold=0.8,
    )
    assert result.converged is False
    assert result.reason is None


def test_conceded_question_counts_as_blocking():
    board = Blackboard(question="测试问题")
    claim = board.add_claim("主张一", ["模型自述证据"])
    question = board.add_question(
        by="B",
        target="A",
        text="成本是否可覆盖？",
        falsify_if="若无法覆盖则不成立",
        claim_ref=claim.key,
    )
    board.answer(question, "接受但暂未修订", "concede")
    board.conclusion = "稳定结论"
    board.conclusion_support = [claim.key]

    stable = build_stable_answer(board)
    assert [item["key"] for item in stable["open_questions"]] == [question.key]
    assert stable["open_questions"][0]["blocking"] is True

    result = evaluate_convergence(
        prev_conclusion="稳定结论",
        conclusion="稳定结论",
        blackboard=board,
        raised_count=0,
        round_no=1,
        max_rounds=3,
        threshold=0.8,
    )
    assert result.open_count == 1
    assert result.converged is False
    assert judge_confidence("质询枯竭 + 差分收敛（相似度 1.00）", stable).startswith("低")


def test_first_round_cannot_claim_graph_stability():
    """第 1 轮没有上一轮存活集，即使结论相同也不能判定「论证图稳定」。"""
    board = Blackboard(question="测试问题")
    board.add_claim("主张一", [])
    board.conclusion = "稳定结论"

    result = evaluate_convergence(
        prev_conclusion="稳定结论",
        conclusion="稳定结论",
        blackboard=board,
        raised_count=2,
        round_no=1,
        max_rounds=3,
        threshold=0.8,
        prev_in_set=None,
    )
    assert result.converged is False
    assert result.reason is None


def test_confidence_not_high_when_root_defeated():
    stable = {
        "root_status": "defeated",
        "open_questions": [],
        "defeated": [],
        "divergences": [],
        "conclusion_backed": True,
    }
    assert judge_confidence("质询枯竭 + 差分收敛（相似度 1.00）", stable).startswith("中")


def test_confidence_not_high_without_supported_claims():
    stable = {
        "root_status": "supported",
        "supported": [],
        "open_questions": [],
        "defeated": [],
        "divergences": [],
        "conclusion_backed": None,
    }
    assert judge_confidence("质询枯竭 + 差分收敛（相似度 1.00）", stable).startswith("中")
