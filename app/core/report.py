"""报告导出：把 Markdown 报告转换成可下载的 Word 文档。"""

from __future__ import annotations

import io
import re
from datetime import datetime

FONT = "微软雅黑"
MONO_FONT = "Consolas"


def _set_east_asian_font(run, name: str = FONT) -> None:
    from docx.oxml.ns import qn

    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        from docx.oxml import OxmlElement

        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), name)


def _add_inline(paragraph, text: str) -> None:
    """支持 **加粗** 与 `行内代码` 两种简单内联格式。"""
    pattern = re.compile(r"(\*\*.+?\*\*|`[^`]+`)")
    for part in pattern.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            run = paragraph.add_run(part[2:-2])
            run.bold = True
        elif part.startswith("`") and part.endswith("`") and len(part) > 2:
            run = paragraph.add_run(part[1:-1])
            run.font.name = MONO_FONT
        else:
            run = paragraph.add_run(part)
        _set_east_asian_font(run, MONO_FONT if run.font.name == MONO_FONT else FONT)


def _style_document(document) -> None:
    from docx.oxml.ns import qn
    from docx.shared import Pt

    normal = document.styles["Normal"]
    normal.font.name = FONT
    normal.font.size = Pt(10.5)
    normal.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT)

    for level in range(1, 4):
        style = document.styles[f"Heading {level}"]
        style.font.name = FONT
        style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT)


def _is_table_separator(line: str) -> bool:
    cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
    return bool(cells) and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)


def _add_table(document, rows: list[str]) -> None:
    parsed = [
        [cell.strip() for cell in row.strip().strip("|").split("|")]
        for row in rows
    ]
    parsed = [row for row in parsed if not _is_table_separator("|" + "|".join(row) + "|")]
    if not parsed:
        return
    width = max(len(row) for row in parsed)
    table = document.add_table(rows=len(parsed), cols=width)
    table.style = "Light Grid Accent 1"
    for row_index, row in enumerate(parsed):
        for col_index in range(width):
            cell = table.cell(row_index, col_index)
            cell.text = ""
            paragraph = cell.paragraphs[0]
            _add_inline(paragraph, row[col_index] if col_index < len(row) else "")


def _add_markdown_body(document, markdown: str, skip_title: str | None) -> None:
    from docx.shared import Pt

    lines = (markdown or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    index = 0
    skipped_title = False

    while index < len(lines):
        line = lines[index].rstrip()
        stripped = line.strip()

        if stripped.startswith("```"):
            code: list[str] = []
            index += 1
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code.append(lines[index].rstrip())
                index += 1
            index += 1
            paragraph = document.add_paragraph()
            run = paragraph.add_run("\n".join(code))
            run.font.name = MONO_FONT
            run.font.size = Pt(9)
            _set_east_asian_font(run, MONO_FONT)
            continue

        if stripped.startswith("|") and stripped.endswith("|"):
            rows: list[str] = []
            while index < len(lines):
                candidate = lines[index].strip()
                if not (candidate.startswith("|") and candidate.endswith("|")):
                    break
                rows.append(candidate)
                index += 1
            _add_table(document, rows)
            continue

        if not stripped:
            index += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading:
            level = min(len(heading.group(1)), 3)
            text = heading.group(2).strip()
            if level == 1 and not skipped_title:
                skipped_title = True
                if skip_title and text == skip_title.strip("# ").strip():
                    index += 1
                    continue
            paragraph = document.add_heading(level=level)
            _add_inline(paragraph, text)
            index += 1
            continue

        if stripped.startswith(("- ", "* ")):
            paragraph = document.add_paragraph(style="List Bullet")
            _add_inline(paragraph, stripped[2:].strip())
            index += 1
            continue

        numbered = re.match(r"^\d+[.、)]\s+(.*)$", stripped)
        if numbered:
            paragraph = document.add_paragraph()
            _add_inline(paragraph, stripped)
            index += 1
            continue

        if stripped.startswith(">"):
            paragraph = document.add_paragraph()
            paragraph.paragraph_format.left_indent = Pt(18)
            run = paragraph.add_run(stripped.lstrip("> ").strip())
            run.italic = True
            _set_east_asian_font(run)
            index += 1
            continue

        if re.fullmatch(r"-{3,}|\*{3,}", stripped):
            index += 1
            continue

        paragraph = document.add_paragraph()
        _add_inline(paragraph, stripped)
        index += 1


def template_slots(template_data: str) -> list[dict]:
    """使用正文 XML 顺序定位段落，包含嵌套表格中的段落。"""
    import base64
    from docx import Document
    from docx.text.paragraph import Paragraph

    document = Document(io.BytesIO(base64.b64decode(template_data, validate=True)))
    slots = []
    for index, element in enumerate(document.element.body.xpath(".//w:p")):
        paragraph = Paragraph(element, document)
        slots.append({
            "id": f"p{index}", "text": paragraph.text,
            "style": paragraph.style.name if paragraph.style else "",
            "in_table": bool(element.xpath("ancestor::w:tc")),
        })
    return slots


def validate_template_fills(slots: list[dict], fills: object) -> list[dict]:
    if not isinstance(fills, list) or not fills:
        raise ValueError("Word 模板缺少原位填充结果，请重新生成报告")
    allowed = {slot["id"] for slot in slots}
    seen = set()
    for item in fills:
        if (not isinstance(item, dict) or not isinstance(item.get("id"), str)
                or item["id"] not in allowed or item["id"] in seen
                or not isinstance(item.get("text"), str)):
            raise ValueError("Word 模板填充位置或内容无效")
        seen.add(item["id"])
    return fills


def _fill_template(document, fills: list[dict]) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    paragraphs = document.element.body.xpath(".//w:p")
    for item in fills:
        element = paragraphs[int(item["id"][1:])]
        # 仅更新文字节点，保留 run 属性、表格、图片和域代码。
        nodes = element.xpath("./w:r/w:t")
        text = item["text"]
        if not nodes:
            runs = element.xpath("./w:r[not(w:drawing) and not(w:fldChar) and not(w:instrText)]")
            run = runs[0] if runs else OxmlElement("w:r")
            if not runs:
                element.append(run)
            node = OxmlElement("w:t")
            run.append(node)
            nodes = [node]
        offset = 0
        for index, node in enumerate(nodes):
            length = len(node.text or "")
            node.text = text[offset:] if index == len(nodes) - 1 else text[offset:offset + length]
            node.set(qn("xml:space"), "preserve")
            parts = node.text.split("\n")
            node.text = parts[0]
            previous = node
            for part in parts[1:]:
                br = OxmlElement("w:br")
                previous.addnext(br)
                following = OxmlElement("w:t")
                following.text = part
                following.set(qn("xml:space"), "preserve")
                br.addnext(following)
                previous = following
            offset += length


def markdown_to_docx(
    *,
    title: str,
    markdown: str,
    template_name: str | None = None,
    completeness: int = 0,
    sections: list[dict] | None = None,
    missing: list[str] | None = None,
    images: list[dict] | None = None,
    template_data: str | None = None,
    template_fills: list[dict] | None = None,
) -> bytes:
    """基于原始模板生成 Word，保留模板中的段落、表格、图片和样式。"""
    from docx import Document
    from docx.shared import Pt, RGBColor

    if template_data:
        import base64

        raw = base64.b64decode(template_data, validate=True)
        document = Document(io.BytesIO(raw))
        fills = validate_template_fills(template_slots(template_data), template_fills)
        _fill_template(document, fills)
    else:
        document = Document()
        _style_document(document)

    if not template_data:
        document.add_heading(title or "报告", level=0)

        meta = [f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}"]
        if template_name:
            meta.append(f"模板：{template_name}")
        meta.append(f"完整度：{completeness}%")
        meta_paragraph = document.add_paragraph()
        run = meta_paragraph.add_run(" ｜ ".join(meta))
        run.font.size = Pt(9)
        run.font.color.rgb = RGBColor(0x66, 0x66, 0x66)
        _set_east_asian_font(run)

    if sections and not template_data:
        document.add_heading("章节完整性", level=1)
        table = document.add_table(rows=1, cols=3)
        table.style = "Light Grid Accent 1"
        headers = ["章节", "状态", "说明"]
        for index, header in enumerate(headers):
            cell = table.rows[0].cells[index]
            cell.text = header
        status_label = {"filled": "已填充", "partial": "部分", "missing": "缺失"}
        for item in sections:
            cells = table.add_row().cells
            cells[0].text = str(item.get("name") or "")
            cells[1].text = status_label.get(str(item.get("status")), "部分")
            cells[2].text = str(item.get("note") or "")

    if missing and not template_data:
        document.add_heading("待补充", level=1)
        for item in missing:
            paragraph = document.add_paragraph(style="List Bullet")
            _add_inline(paragraph, str(item))

    if not template_data:
        document.add_paragraph()
        _add_markdown_body(document, markdown, title or "报告")

    if images and not template_data:
        import base64
        from PIL import Image
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Inches

        document.add_heading("图片资料", level=1)
        section = document.sections[0]
        max_width = (section.page_width - section.left_margin - section.right_margin) / 914400
        for index, image in enumerate(images, 1):
            raw = base64.b64decode(image["data_url"].split(",", 1)[1], validate=True)
            with Image.open(io.BytesIO(raw)) as picture:
                width, height = picture.size
            scale = min(max_width / width, 5.5 / height)
            paragraph = document.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            paragraph.add_run().add_picture(io.BytesIO(raw), width=Inches(width * scale), height=Inches(height * scale))
            caption = document.add_paragraph()
            caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _add_inline(caption, f"图 {index}：{image['name']}")
            if image.get("description"):
                _add_inline(document.add_paragraph(), image["description"])

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
