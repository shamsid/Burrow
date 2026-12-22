"""The parsed form of a document that every parser produces and the chunker reads."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Box:
    """Where a span sits on a page, in PDF points from the page's top-left corner."""

    page: int
    l: float  # left; the names match Docling's bounding boxes
    t: float
    r: float
    b: float


@dataclass
class Block:
    """One heading, paragraph or table, in reading order."""

    kind: str  # heading, text, table
    text: str = ""
    level: int = 0  # headings only: 1 is the top level
    page: int | None = None
    boxes: list[Box] = field(default_factory=list)
    is_ocr: bool = False
    rows: list[list[str]] = field(default_factory=list)  # tables: first row is the header


@dataclass
class ParsedDocument:
    blocks: list[Block] = field(default_factory=list)
    page_count: int | None = None
    needs_ocr: bool = False
    ocr_skipped_pages: int = 0  # pages with no text that were left unread (OCR off)
    title: str | None = None
    author: str | None = None
    parser: str = ""

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(asdict(self)), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> ParsedDocument:
        raw = json.loads(path.read_text(encoding="utf-8"))
        blocks = [
            Block(**{**b, "boxes": [Box(**x) for x in b.get("boxes", [])]})
            for b in raw.pop("blocks")
        ]
        return cls(blocks=blocks, **raw)
