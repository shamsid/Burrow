"""Turn a file on disk into a ParsedDocument.

- Markdown and TXT: read here, no models needed.
- Word (.docx): Docling's Word reader, which needs no downloaded models.
- PDF: Docling's layout pipeline when its layout models are in the data
  folder, otherwise the page text layer read with pdfium. Either way, pages
  with no text layer go through OCR (RapidOCR, whose models ship inside the
  package, so OCR works offline) unless OCR is switched off in Settings.

Nothing here touches the network. The engine sets Hugging Face's offline
switches before Docling loads, so a missing model fails loudly instead of
downloading.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path

from burrow_engine.ingest.blocks import Block, Box, ParsedDocument

SUPPORTED = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
}

# A page with fewer readable characters than this is treated as scanned.
MIN_TEXT_CHARS = 20
OCR_SCALE = 2.0  # render at 144 dpi for OCR

StatusCallback = Callable[[str], None]


class ImportFailure(Exception):
    """A file that can't be imported as it is. Retrying won't help until it changes."""


def is_supported(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED


def mime_type(path: Path) -> str | None:
    return SUPPORTED.get(path.suffix.lower())


def parse(
    path: Path,
    *,
    ocr: bool = True,
    docling_models: Path | None = None,
    on_status: StatusCallback | None = None,
) -> ParsedDocument:
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED:
        raise ImportFailure("Burrow can't read this kind of file yet")
    if suffix in (".md", ".markdown"):
        return parse_markdown(_read_text(path))
    if suffix == ".txt":
        return parse_text(_read_text(path))
    if suffix == ".docx":
        return parse_with_docling(path, ocr=False, models=None)
    if docling_models is not None and _has_models(docling_models):
        return parse_with_docling(path, ocr=ocr, models=docling_models)
    return parse_pdf(path, ocr=ocr, on_status=on_status)


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def _has_models(folder: Path) -> bool:
    return folder.is_dir() and any(folder.iterdir())


# Markdown and plain text ----------------------------------------------------

_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^(```|~~~)")
_TABLE_RULE = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def parse_markdown(source: str) -> ParsedDocument:
    blocks: list[Block] = []
    lines = source.splitlines()
    paragraph: list[str] = []
    i = 0

    def flush() -> None:
        if paragraph:
            text = " ".join(s.strip() for s in paragraph).strip()
            if text:
                blocks.append(Block(kind="text", text=text))
            paragraph.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        heading = _HEADING.match(stripped)
        if heading:
            flush()
            blocks.append(Block(kind="heading", text=heading.group(2), level=len(heading.group(1))))
        elif _FENCE.match(stripped):
            flush()
            fence = stripped[:3]
            code = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(fence):
                code.append(lines[i])
                i += 1
            if any(c.strip() for c in code):
                blocks.append(Block(kind="text", text="\n".join(code)))
        elif (
            stripped.startswith("|")
            and i + 1 < len(lines)
            and _TABLE_RULE.match(lines[i + 1].strip())
        ):
            flush()
            rows = [_table_cells(stripped)]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_table_cells(lines[i].strip()))
                i += 1
            blocks.append(Block(kind="table", rows=rows))
            continue
        elif not stripped:
            flush()
        elif re.match(r"^([-*+]|\d+[.)])\s+", stripped):
            # A list item ends the paragraph before it and is kept on its own line.
            flush()
            paragraph.append(stripped)
            flush()
        else:
            paragraph.append(stripped)
        i += 1
    flush()
    title = next((b.text for b in blocks if b.kind == "heading" and b.level == 1), None)
    return ParsedDocument(blocks=_merge_list_items(blocks), title=title, parser="markdown")


def _table_cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _merge_list_items(blocks: list[Block]) -> list[Block]:
    """Keep a run of list items together as one paragraph, one item per line."""
    merged: list[Block] = []
    item = re.compile(r"^([-*+]|\d+[.)])\s+")
    for block in blocks:
        prev = merged[-1] if merged else None
        if (
            block.kind == "text"
            and item.match(block.text)
            and prev is not None
            and prev.kind == "text"
            and item.match(prev.text.splitlines()[-1])
        ):
            prev.text += "\n" + block.text
        else:
            merged.append(block)
    return merged


def parse_text(source: str) -> ParsedDocument:
    paragraphs = re.split(r"\n\s*\n", source.replace("\r\n", "\n"))
    blocks = [
        Block(kind="text", text=" ".join(line.strip() for line in p.splitlines()).strip())
        for p in paragraphs
    ]
    return ParsedDocument(blocks=[b for b in blocks if b.text], parser="text")


# PDF without Docling's layout models ---------------------------------------


def parse_pdf(path: Path, *, ocr: bool, on_status: StatusCallback | None = None) -> ParsedDocument:
    import pypdfium2 as pdfium

    try:
        pdf = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as exc:
        message = str(exc).lower()
        if "password" in message:
            raise ImportFailure("This PDF is locked with a password") from exc
        raise ImportFailure("This PDF looks damaged and can't be opened") from exc

    doc = ParsedDocument(page_count=len(pdf), parser="pdfium")
    meta = pdf.get_metadata_dict(skip_empty=True)
    doc.title = meta.get("Title")
    doc.author = meta.get("Author")
    reader = None
    try:
        for index in range(len(pdf)):
            page = pdf[index]
            number = index + 1
            height = page.get_height()
            textpage = page.get_textpage()
            text = textpage.get_text_bounded()
            if len(text.strip()) >= MIN_TEXT_CHARS:
                for para in _pdf_paragraphs(text):
                    doc.blocks.append(Block(kind="text", text=para, page=number))
                continue
            doc.needs_ocr = True
            if not ocr:
                doc.ocr_skipped_pages += 1
                continue
            if on_status:
                on_status("ocr")
            if reader is None:
                reader = _ocr_reader()
            image = page.render(scale=OCR_SCALE).to_pil()
            doc.blocks.extend(_ocr_blocks(reader, image, number, height))
    finally:
        pdf.close()
    return doc


def _pdf_paragraphs(text: str) -> list[str]:
    """pdfium gives one line per text line; blank lines and short lines end paragraphs."""
    paragraphs, current = [], []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip()
        if not line:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        if current and current[-1].endswith("-") and line[:1].islower():
            current[-1] = current[-1][:-1] + line  # join a word split at a line break
        else:
            current.append(line)
    if current:
        paragraphs.append(" ".join(current))
    return paragraphs


def _ocr_reader():
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from rapidocr import RapidOCR

    return RapidOCR(params={"Global.log_level": "warning"})


def _ocr_blocks(reader, image, page: int, page_height: float) -> list[Block]:
    """OCR one page image and group its lines into paragraphs by the gaps between them."""
    import numpy as np

    result = reader(np.array(image))
    if result is None or not getattr(result, "txts", None):
        return []
    lines = []
    for text, box in zip(result.txts, result.boxes, strict=False):
        xs = [p[0] / OCR_SCALE for p in box]
        ys = [p[1] / OCR_SCALE for p in box]
        box_ = Box(page, float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys)))
        lines.append((text.strip(), box_))
    lines = [(t, b) for t, b in lines if t]
    lines.sort(key=lambda tb: (round(tb[1].t), tb[1].l))
    if not lines:
        return []
    heights = sorted(b.b - b.t for _, b in lines)
    line_height = heights[len(heights) // 2] or 10.0
    blocks: list[Block] = []
    current: list[tuple[str, Box]] = []
    for text, box in lines:
        if current and box.t - current[-1][1].b > line_height * 0.9:
            blocks.append(_ocr_paragraph(current, page))
            current = []
        current.append((text, box))
    if current:
        blocks.append(_ocr_paragraph(current, page))
    return blocks


def _ocr_paragraph(lines: list[tuple[str, Box]], page: int) -> Block:
    return Block(
        kind="text",
        text=" ".join(t for t, _ in lines),
        page=page,
        boxes=[b for _, b in lines],
        is_ocr=True,
    )


# Docling ---------------------------------------------------------------------


def parse_with_docling(path: Path, *, ocr: bool, models: Path | None) -> ParsedDocument:
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    from docling.datamodel.base_models import ConversionStatus, InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling_core.types.doc.document import (
        ListItem,
        SectionHeaderItem,
        TableItem,
        TextItem,
        TitleItem,
    )

    format_options = {}
    if path.suffix.lower() == ".pdf":
        options = PdfPipelineOptions(
            artifacts_path=str(models) if models else None,
            do_ocr=ocr,
            ocr_options=RapidOcrOptions(),
            enable_remote_services=False,
        )
        format_options[InputFormat.PDF] = PdfFormatOption(pipeline_options=options)
    converter = DocumentConverter(format_options=format_options)
    try:
        result = converter.convert(str(path), raises_on_error=False)
    except Exception as exc:  # Docling raises many kinds of errors for bad files
        raise ImportFailure(f"Burrow couldn't read this file ({type(exc).__name__})") from exc
    if result.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
        raise ImportFailure("Burrow couldn't read this file")

    document = result.document
    parsed = ParsedDocument(parser="docling")
    parsed.page_count = len(document.pages) or None
    for item, _level in document.iterate_items():
        page, boxes = _docling_position(document, item)
        if isinstance(item, TitleItem):
            parsed.title = parsed.title or item.text
            parsed.blocks.append(Block(kind="heading", text=item.text, level=1, page=page))
        elif isinstance(item, SectionHeaderItem):
            # Word and PDF section levels start at 1 under the title.
            parsed.blocks.append(
                Block(kind="heading", text=item.text, level=item.level + 1, page=page, boxes=boxes)
            )
        elif isinstance(item, TableItem):
            rows = [[cell.text for cell in row] for row in item.data.grid]
            if rows:
                parsed.blocks.append(Block(kind="table", rows=rows, page=page, boxes=boxes))
        elif isinstance(item, ListItem):
            marker = item.marker or "-"
            parsed.blocks.append(
                Block(kind="text", text=f"{marker} {item.text}", page=page, boxes=boxes)
            )
        elif isinstance(item, TextItem) and item.text.strip():
            parsed.blocks.append(Block(kind="text", text=item.text, page=page, boxes=boxes))
    parsed.blocks = _merge_list_items(parsed.blocks)
    return parsed


def _docling_position(document, item) -> tuple[int | None, list[Box]]:
    boxes = []
    for prov in getattr(item, "prov", None) or []:
        page = document.pages.get(prov.page_no)
        bbox = prov.bbox
        if page is not None and page.size is not None:
            bbox = bbox.to_top_left_origin(page_height=page.size.height)
        boxes.append(Box(prov.page_no, float(bbox.l), float(bbox.t), float(bbox.r), float(bbox.b)))
    return (boxes[0].page if boxes else None), boxes
