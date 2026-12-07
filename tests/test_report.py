from __future__ import annotations

import asyncio
import io
import json

import httpx
import pytest
from docx import Document
from fastapi import FastAPI
from starlette.requests import Request

from app.api.routes import router
from app.core.auth import current_username
from app.core.config import Settings
from app.core.db import Database
from app.core.report import markdown_to_docx
from app.debate.blackboard import Blackboard
from app.debate.orchestrator import run_debate_session
from app.debate.roles import Critic, Finalizer, RoleOutputError
from app.debate.types import Attachment
from app.providers.mock import MockProvider

HEADINGS = [f"{i}. 章节{i}" for i in range(1, 26)]
TEMPLATE = "\n".join(f"## {name}" for name in HEADINGS)


class RecordingProvider(MockProvider):
    def __init__(self):
        self.calls = []

    async def complete(self, **kwargs):
        self.calls.append(kwargs)
        return await super().complete(**kwargs)


async def test_report_session_preserves_sections_and_review_context():
    provider = RecordingProvider()
    events = []

    async def emit(*args):
        events.append(args[2])

    outcome = await run_debate_session(
        question="补全年度报告", provider=provider, max_rounds=2,
        emit=emit, mode="report", template=Attachment("年度报告.md", TEMPLATE),
    )
    board = outcome.blackboard
    assert len(board.claims) == 25
    assert [s["name"] for s in board.report_meta["sections"]] == HEADINGS
    assert all(f"## {name}" in board.report_md for name in HEADINGS)
    for call in provider.calls:
        if call["role"] in {"critic", "responder"}:
            assert "当前报告正文" in call["user"]
            assert "## 25. 章节25" in call["user"]
        if call["role"] == "finalizer":
            assert "verdict=concede" in call["user"]
            assert "修订记录（revisions）" in call["user"]
            assert board.revisions[0].change in call["user"]
    assert events[-2:] == ["report_ready", "run_completed"]


class OutputProvider(MockProvider):
    def __init__(self, output):
        self.output = output

    async def complete(self, **kwargs):
        if kwargs["role"] == "finalizer":
            return json.dumps(self.output)
        return await super().complete(**kwargs)


def valid_output():
    return {"report": "# 完整报告", "completeness": 82,
            "sections": [{"name": "背景", "status": "filled", "note": "已完成"}],
            "missing": []}


@pytest.mark.parametrize("field,value", [
    ("report", None), ("report", {}), ("report", ["报告"]), ("report", "  "),
    ("missing", "缺少数据"), ("missing", [1]), ("missing", None),
    ("completeness", float("nan")), ("completeness", float("inf")),
    ("completeness", -1), ("completeness", 101), ("completeness", True),
    ("completeness", "82"), ("completeness", None),
    ("sections", None), ("sections", []), ("sections", ["章节"]),
    ("sections", [{"name": "背景", "status": "invalid", "note": ""}]),
    ("sections", [{"name": "", "status": "filled", "note": ""}]),
    ("sections", [{"name": "背景", "status": "filled", "note": 1}]),
])
async def test_finalizer_rejects_invalid_output_atomically(field, value):
    output = valid_output()
    output[field] = value
    board = Blackboard(question="报告", report_md="初稿")
    with pytest.raises(RoleOutputError):
        await Finalizer().finalize(OutputProvider(output), board)
    assert board.report_md == "初稿"
    assert board.report_meta == {}


@pytest.mark.parametrize("score", [0, 100, 82.5])
async def test_finalizer_accepts_finite_scores(score):
    output = valid_output()
    output["completeness"] = score
    meta = await Finalizer().finalize(OutputProvider(output), Blackboard(question="报告"))
    assert meta["completeness"] == score


def test_docx_preserves_h1_numbers_and_all_metadata():
    data = markdown_to_docx(
        title="封面", markdown="# 正文章节\n\n3. 第三项\n\n8) 第八项\n\n# 封面",
        sections=[{"name": n, "status": "filled", "note": "完整"} for n in HEADINGS],
        missing=[f"缺口{i}" for i in range(25)],
    )
    doc = Document(io.BytesIO(data))
    texts = [p.text for p in doc.paragraphs]
    assert "正文章节" in texts
    assert texts.count("封面") == 2
    assert "3. 第三项" in texts and "8) 第八项" in texts
    assert "缺口24" in texts
    assert len(doc.tables[0].rows) == 26
    same = Document(io.BytesIO(markdown_to_docx(title="相同", markdown="# 相同\n\n正文")))
    assert [p.text for p in same.paragraphs].count("相同") == 1


@pytest.fixture
async def api(tmp_path):
    db = Database(f"sqlite+aiosqlite:///{tmp_path / 'report.db'}")
    await db.create_all()
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, default_provider="mock")
    app.state.db = db
    app.state.tasks = set()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, app
    if app.state.tasks:
        await asyncio.gather(*app.state.tasks)
    await db.dispose()


async def create_and_finish(client, app):
    response = await client.post("/api/runs", json={
        "question": "请按模板补全年度工作报告", "mode": "report", "provider": "mock",
        "max_rounds": 2, "template": {"name": "年度报告.md", "text": TEMPLATE},
    })
    assert response.status_code == 202, response.text
    run_id = response.json()["id"]
    await asyncio.gather(*list(app.state.tasks))
    return run_id, (await client.get(f"/api/runs/{run_id}")).json()


async def test_report_api_persists_and_downloads(api):
    client, app = api
    run_id, detail = await create_and_finish(client, app)
    assert detail["status"] == "completed", detail
    report = detail["report"]
    assert [s["name"] for s in report["sections"]] == HEADINGS
    assert len(detail["claims"]) == 25
    md = await client.get(report["download_markdown"])
    assert md.status_code == 200 and md.text == report["markdown"]
    assert "filename*=UTF-8" in md.headers["content-disposition"]
    word = await client.get(report["download_docx"])
    assert word.status_code == 200
    doc = Document(io.BytesIO(word.content))
    assert any("25. 章节25" == p.text for p in doc.paragraphs)
    assert len(doc.tables[0].rows) == 26
    events = (await client.get(f"/api/runs/{run_id}/events/history")).json()
    assert events[-1]["kind"] == "run_completed"
    assert any(e["kind"] == "report_ready" for e in events)
    missing = await client.post("/api/runs", json={"question": "缺少模板的报告请求", "mode": "report"})
    assert missing.status_code == 400
    assert (await client.get("/api/runs/missing/report")).status_code == 404


async def test_invalid_report_fails_executor_and_blocks_download(api, monkeypatch):
    import app.debate.orchestrator as orchestrator

    client, app = api
    output = valid_output()
    output["missing"] = "不合法"
    monkeypatch.setattr(orchestrator, "build_provider", lambda *args: OutputProvider(output))
    run_id, detail = await create_and_finish(client, app)
    assert detail["status"] == "failed"
    assert "RoleOutputError" in detail["error"]
    assert detail["report"] is None
    assert (await client.get(f"/api/runs/{run_id}/report")).status_code == 409
    assert (await client.get(f"/api/runs/{run_id}/report.docx")).status_code == 409
    events = (await client.get(f"/api/runs/{run_id}/events/history")).json()
    assert events[-1]["kind"] == "run_failed"
    assert not any(e["kind"] in {"report_ready", "run_completed"} for e in events)


def test_auth_disabled_is_explicit_and_default_remains_enabled():
    request = Request({"type": "http", "headers": []})
    enabled = Settings(_env_file=None, auth_enabled=True)
    disabled = Settings(_env_file=None, auth_enabled=False)
    assert Settings.model_fields["auth_enabled"].default is True
    assert current_username(request, enabled) is None
    assert current_username(request, disabled) == disabled.auth_username


async def test_images_survive_upload_run_and_exports(api):
    from PIL import Image
    from app.core.files import extract_images

    client, app = api
    buffer = io.BytesIO()
    Image.new("RGB", (320, 160), "blue").save(buffer, "PNG")
    uploaded = await client.post("/api/uploads?name=chart.png&provider=mock", content=buffer.getvalue())
    assert uploaded.status_code == 200, uploaded.text
    data = uploaded.json()
    assert len(data["images"]) == 1
    assert "未识别" in data["text"]
    response = await client.post("/api/runs", json={
        "question": "按图片资料补全测试报告", "mode": "report", "provider": "mock",
        "template": {"name": "template.md", "text": "## 图片分析", "images": data["images"]},
        "attachments": [{"name": data["name"], "text": data["text"], "images": data["images"]}],
    })
    assert response.status_code == 202, response.text
    await asyncio.gather(*list(app.state.tasks))
    run_id = response.json()["id"]
    detail = (await client.get(f"/api/runs/{run_id}")).json()
    assert detail["status"] == "completed", detail
    assert len(detail["report"]["images"]) == 2
    word = await client.get(f"/api/runs/{run_id}/report.docx")
    assert word.status_code == 200, word.text
    doc = Document(io.BytesIO(word.content))
    assert len(doc.inline_shapes) == 2
    assert len(extract_images("report.docx", word.content)) == 1
    md = await client.get(f"/api/runs/{run_id}/report")
    assert "data:image/jpeg;base64," in md.text
    bad = await client.post("/api/uploads?name=bad.png", content=b"not an image")
    assert bad.status_code == 400


async def test_upload_uses_visual_recognition(api, monkeypatch):
    from PIL import Image
    import app.api.routes as routes
    from app.providers.base import ProviderError

    client, app = api
    buffer = io.BytesIO()
    Image.new("RGB", (80, 40), "red").save(buffer, "PNG")
    class VisionProvider(MockProvider):
        async def complete(self, **kwargs):
            assert kwargs["context"]["images"][0]["data_url"].startswith("data:image/")
            return "图片内容：收入增长 25%"
    monkeypatch.setattr(routes, "build_provider", lambda *args: VisionProvider())
    response = await client.post("/api/uploads?name=chart.png&provider=openai", content=buffer.getvalue())
    assert response.status_code == 200, response.text
    assert "25%" in response.json()["text"]
    assert "25%" in response.json()["images"][0]["description"]
    class UnsupportedProvider(MockProvider):
        async def complete(self, **kwargs):
            raise ProviderError("image input unsupported")
    monkeypatch.setattr(routes, "build_provider", lambda *args: UnsupportedProvider())
    response = await client.post("/api/uploads?name=chart.png&provider=openai", content=buffer.getvalue())
    assert response.status_code == 422
    assert "支持视觉" in response.json()["detail"]


async def test_vision_provider_sends_image_parts():
    from app.providers.openai_compatible import OpenAICompatibleProvider

    captured = []
    def respond(request):
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "图表显示增长"}}]})

    provider = OpenAICompatibleProvider(base_url="http://model/v1", api_key="", model="vision")
    await provider._client.aclose()
    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    try:
        result = await provider.complete(system="识别", user="请识别", role="vision", context={
            "images": [{"name": "chart", "data_url": "data:image/png;base64,AAAA"}],
        })
        assert result == "图表显示增长"
        parts = captured[0]["messages"][1]["content"]
        assert parts[-1]["type"] == "image_url"
        assert parts[-1]["image_url"]["url"].startswith("data:image/png")
    finally:
        await provider.aclose()


async def test_report_review_can_target_section_without_claim():
    class LateSectionProvider(MockProvider):
        async def complete(self, **kwargs):
            return json.dumps({"questions": [{
                "text": "第25节缺少数据", "falsify_if": "第25节无来源则不成立",
                "claim_ref": None,
            }]})

    board = Blackboard(question="报告", report_md="## 第25节\n缺少数据")
    board.add_claim("第一节", [], round_no=0)
    questions = await Critic("B", "A", mode="report").critique(LateSectionProvider(), board, 1)
    assert len(questions) == 1
    assert questions[0].claim_ref is None
    assert "第25节" in questions[0].text


def word_template():
    import base64
    from docx.shared import Pt
    from PIL import Image

    doc = Document()
    doc.add_heading("固定标题", level=1)
    paragraph = doc.add_paragraph()
    paragraph.add_run("项目：").bold = True
    value = paragraph.add_run("{{项目}}")
    value.font.name = "宋体"
    value.font.size = Pt(12)
    table = doc.add_table(rows=2, cols=2)
    table.style = "Table Grid"
    table.cell(0, 0).merge(table.cell(0, 1)).text = "合并表头"
    table.cell(1, 0).text = "分析结论"
    table.cell(1, 1).text = "{{结论}}"
    doc.sections[0].header.paragraphs[0].text = "固定页眉"
    doc.sections[0].footer.paragraphs[0].text = "固定页脚"
    image = io.BytesIO()
    Image.new("RGB", (20, 20), "blue").save(image, "PNG")
    doc.add_picture(io.BytesIO(image.getvalue()))
    buf = io.BytesIO()
    doc.save(buf)
    return doc, base64.b64encode(buf.getvalue()).decode()


def test_docx_template_fills_in_place_preserving_structure():
    from app.core.report import template_slots

    original, encoded = word_template()
    slots = template_slots(encoded)
    fills = [{"id": s["id"], "text": "项目：真实项目" if "项目" in s["text"] else "分析完成\n依据已核对"}
             for s in slots if "{{" in s["text"]]
    result = Document(io.BytesIO(markdown_to_docx(
        title="不能追加", markdown="不应追加的正文", template_data=encoded,
        template_fills=fills, sections=[{"name": "额外审核表"}],
    )))
    assert len(result.paragraphs) == len(original.paragraphs)
    assert len(result.tables) == 1
    assert len(result.inline_shapes) == 1
    assert result.paragraphs[1].text == "项目：真实项目"
    assert result.paragraphs[1].runs[0].bold is True
    assert result.paragraphs[1].runs[1].font.name == "宋体"
    assert result.paragraphs[1].runs[1].font.size == original.paragraphs[1].runs[1].font.size
    assert result.tables[0].cell(1, 1).text == "分析完成\n依据已核对"
    assert result.tables[0].cell(0, 0)._tc is result.tables[0].cell(0, 1)._tc
    assert result.tables[0]._tbl.tblPr.xml == original.tables[0]._tbl.tblPr.xml
    assert result.sections[0]._sectPr.xml == original.sections[0]._sectPr.xml
    assert result.sections[0].header._element.xml == original.sections[0].header._element.xml
    assert result.sections[0].footer._element.xml == original.sections[0].footer._element.xml
    assert "不应追加" not in result.element.body.xml


@pytest.mark.parametrize("fills", [None, [], [{"id": "p999", "text": "错误"}],
    [{"id": "p1", "text": "甲"}, {"id": "p1", "text": "乙"}]])
def test_docx_template_rejects_missing_or_invalid_fills(fills):
    _, encoded = word_template()
    with pytest.raises(ValueError):
        markdown_to_docx(title="报告", markdown="正文", template_data=encoded, template_fills=fills)


async def test_docx_template_api_persists_fills_and_downloads(api):
    client, app = api
    _, encoded = word_template()
    response = await client.post("/api/runs", json={
        "question": "按原模板填写报告", "mode": "report", "provider": "mock",
        "template": {"name": "原模板.docx", "text": "## 固定标题\n{{项目}}\n{{结论}}", "template_data": encoded},
    })
    assert response.status_code == 202, response.text
    await asyncio.gather(*list(app.state.tasks))
    run_id = response.json()["id"]
    detail = (await client.get(f"/api/runs/{run_id}")).json()
    assert detail["status"] == "completed", detail
    exported = await client.get(f"/api/runs/{run_id}/report.docx")
    assert exported.status_code == 200, exported.text
    doc = Document(io.BytesIO(exported.content))
    assert "Mock" in doc.paragraphs[1].text
    assert "Mock" in doc.tables[0].cell(1, 1).text
    assert len(doc.tables) == 1 and len(doc.inline_shapes) == 1
