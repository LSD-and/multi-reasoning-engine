"""上传资料解析：把文件抽取成纯文本，不落盘、不保留原始字节。"""

from __future__ import annotations

import base64
import io
import re
import warnings
import zipfile
from pathlib import Path

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
MAX_IMAGE_PIXELS = 20_000_000
MAX_IMAGE_SIDE = 1600
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_IMAGES = 12
MAX_TOTAL_IMAGE_BYTES = 8 * 1024 * 1024
MAX_DOCX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024

TEXT_SUFFIXES = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl",
    ".log", ".yaml", ".yml", ".xml", ".html", ".htm", ".ini", ".cfg",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".go", ".rs", ".sql",
    ".sh", ".bat", ".ps1", ".toml", ".conf",
}

SUPPORTED_HINT = (
    "支持 .txt / .md / .csv / .json / .log / .yaml / .html / .py 等文本文件，"
    "以及 .pdf / .docx 和 .png / .jpg / .jpeg / .webp / .gif / .bmp 图片"
)


class FileExtractError(ValueError):
    """文件无法解析为可用文本。"""


def _decode(data: bytes) -> str:
    encodings = ["utf-8-sig"]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings.append("utf-16")
    encodings.extend(["utf-8", "gb18030"])
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("utf-8", errors="ignore")


def normalize_text(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - 依赖缺失时的兜底
        raise FileExtractError(
            "服务端未安装 pypdf，暂时无法解析 PDF；请上传文本文件或补装依赖"
        ) from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "") for page in reader.pages[:60]]
    except Exception as exc:  # noqa: BLE001 - 上传文件属于外部输入
        raise FileExtractError(f"PDF 解析失败：{exc}") from exc
    return "\n\n".join(pages)


def _docx_text(data: bytes) -> str:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover - 依赖缺失时的兜底
        raise FileExtractError(
            "服务端未安装 python-docx，暂时无法解析 Word；请上传文本文件或补装依赖"
        ) from exc
    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - 上传文件属于外部输入
        raise FileExtractError(f"Word 文档解析失败：{exc}") from exc

    lines = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                lines.append(" | ".join(cells))
    return "\n".join(lines)


def _prepare_image(name: str, data: bytes) -> tuple[dict, int]:
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:  # pragma: no cover
        raise FileExtractError("服务端未安装 Pillow，暂时无法解析图片") from exc

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in {"PNG", "JPEG", "WEBP", "GIF", "BMP"}:
                    raise FileExtractError(f"不支持的图片格式：{image.format}（{name}）")
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise FileExtractError(f"图片 {name} 超过 2000 万像素限制")
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                image.seek(0)
                image = ImageOps.exif_transpose(image)
                transparent = "A" in image.getbands() or "transparency" in image.info
                image = image.convert("RGBA" if transparent else "RGB")
                image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
                output = io.BytesIO()
                image.save(output, format="PNG" if transparent else "JPEG", **(
                    {} if transparent else {"quality": 85}
                ))
                encoded = output.getvalue()
    except FileExtractError:
        raise
    except Exception as exc:  # noqa: BLE001 - 上传图片属于外部输入
        raise FileExtractError(f"图片 {name} 无法读取：{exc}") from exc

    if len(encoded) > MAX_IMAGE_BYTES:
        raise FileExtractError(f"图片 {name} 转换后超过 2MB 限制")
    mime = "image/png" if transparent else "image/jpeg"
    return {
        "name": name,
        "data_url": f"data:{mime};base64,{base64.b64encode(encoded).decode('ascii')}",
        "description": "",
    }, len(encoded)


def extract_images(filename: str, data: bytes) -> list[dict]:
    """提取最多 12 张图片；大小限额按转换后的二进制计算，超限即报错。

    GIF 使用首帧；PDF 只检查前 60 页，不渲染页面。无图片返回空列表。
    """
    suffix = Path(filename).suffix.lower()
    images = []
    total_bytes = 0

    def append_image(name: str, image_data: bytes) -> None:
        nonlocal total_bytes
        if len(images) >= MAX_IMAGES:
            raise FileExtractError("图片数量超过 12 张限制")
        image, size = _prepare_image(name, image_data)
        if total_bytes + size > MAX_TOTAL_IMAGE_BYTES:
            raise FileExtractError("图片转换后总大小超过 8MB 限制")
        images.append(image)
        total_bytes += size

    if suffix in IMAGE_SUFFIXES:
        append_image(Path(filename).name, data)
    elif suffix == ".docx":
        try:
            import docx
        except ImportError as exc:  # pragma: no cover
            raise FileExtractError("服务端未安装 python-docx，暂时无法提取 Word 图片") from exc
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                entries = archive.infolist()
                if len(entries) > 4096 or sum(entry.file_size for entry in entries) > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise FileExtractError("Word 文档解压后超过 64MB 或 4096 个部件限制")
            document = docx.Document(io.BytesIO(data))
            thumbnails = {
                str(rel.target_part.partname)
                for rel in document.part.package.rels.values()
                if not rel.is_external and rel.reltype.endswith("/metadata/thumbnail")
            }
            for part in document.part.package.parts:
                if part.content_type.startswith("image/") and str(part.partname) not in thumbnails:
                    append_image(Path(str(part.partname)).name, part.blob)
        except FileExtractError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise FileExtractError(f"Word 图片提取失败：{exc}") from exc
    elif suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:  # pragma: no cover
            raise FileExtractError("服务端未安装 pypdf，暂时无法提取 PDF 图片") from exc
        try:
            reader = PdfReader(io.BytesIO(data))
            for page_number, page in enumerate(reader.pages[:60], start=1):
                for image in page.images:
                    append_image(f"page-{page_number}-{image.name}", image.data)
        except FileExtractError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise FileExtractError(f"PDF 图片提取失败：{exc}") from exc
    elif suffix not in TEXT_SUFFIXES and suffix:
        raise FileExtractError(f"暂不支持 {suffix} 文件；{SUPPORTED_HINT}")
    return images


def extract_text(filename: str, data: bytes, max_chars: int) -> tuple[str, bool]:
    """返回 (文本, 是否截断)。无法解析时抛 FileExtractError。"""
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        text = _pdf_text(data)
    elif suffix == ".docx":
        text = _docx_text(data)
    elif suffix in IMAGE_SUFFIXES:
        text = f"[图片：{Path(filename).name}]"
    elif suffix == ".doc":
        raise FileExtractError("暂不支持旧版 .doc，请另存为 .docx 或 PDF 后再上传")
    elif suffix in TEXT_SUFFIXES or not suffix:
        text = _decode(data)
    else:
        raise FileExtractError(f"暂不支持 {suffix} 文件；{SUPPORTED_HINT}")

    text = normalize_text(text)
    truncated = len(text) > max_chars
    return text[:max_chars], truncated
