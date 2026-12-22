"""Split a parsed document into passages (M1-04).

The document is split along its own structure first: each heading starts a
section and every passage keeps its heading path. Inside a section,
paragraphs are packed up to the size limit (512 tokens by default); a
paragraph that is too long is split at sentence ends, and the overlap with
the previous passage is made of whole sentences, so no passage starts in the
middle of a sentence. A table is one passage with its header; a large table
is split by rows with the header repeated.

Token counts are an estimate (words and punctuation marks) until the chat
model's own tokenizer is wired in for the fit-to-context step (M1-11).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from burrow_engine.ingest.blocks import Block, Box, ParsedDocument

_TOKEN = re.compile(r"\w+|[^\w\s]")
_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"”’)\]]*\s+(?=[\"“‘(\[]?[A-Z0-9])")
HEADING_SEPARATOR = " > "


def count_tokens(text: str) -> int:
    return len(_TOKEN.findall(text))


@dataclass
class Chunk:
    ordinal: int
    kind: str
    text: str
    token_count: int
    heading_path: str
    page_start: int | None
    page_end: int | None
    boxes: list[Box] = field(default_factory=list)
    is_ocr: bool = False

    @property
    def embed_text(self) -> str:
        """What the embedding model sees: the heading path helps matching."""
        return f"{self.heading_path}\n\n{self.text}" if self.heading_path else self.text


@dataclass
class _Piece:
    text: str
    tokens: int
    page: int | None
    boxes: list[Box]
    is_ocr: bool
    starts_paragraph: bool


def chunk_document(doc: ParsedDocument, size: int = 512, overlap: int = 64) -> list[Chunk]:
    if size < 32:
        raise ValueError("Chunk size must be at least 32 tokens")
    overlap = max(0, min(overlap, size // 2))
    chunks: list[Chunk] = []
    headings: list[tuple[int, str]] = []
    section: list[Block] = []

    def path() -> str:
        return HEADING_SEPARATOR.join(text for _, text in headings)

    def flush_section() -> None:
        if section:
            chunks.extend(_pack(section, path(), size, overlap))
            section.clear()

    for block in doc.blocks:
        if block.kind == "heading":
            flush_section()
            level = max(1, block.level)
            headings[:] = [(lvl, text) for lvl, text in headings if lvl < level]
            headings.append((level, block.text.strip()))
        elif block.kind == "table":
            flush_section()
            chunks.extend(_table_chunks(block, path(), size))
        elif block.text.strip():
            section.append(block)
    flush_section()

    for ordinal, chunk in enumerate(chunks):
        chunk.ordinal = ordinal
    return chunks


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text) if s.strip()]


def _pieces(blocks: list[Block], size: int) -> list[_Piece]:
    """Paragraphs, or sentences when a paragraph is longer than the limit."""
    pieces = []
    for block in blocks:
        text = block.text.strip()
        tokens = count_tokens(text)
        parts = [text] if tokens <= size else _sentences(text)
        for i, part in enumerate(parts):
            part_tokens = count_tokens(part)
            if part_tokens > size:
                # One sentence longer than a whole passage: split by words as a last resort.
                words = part.split()
                step = max(1, int(len(words) * size / part_tokens))
                for j in range(0, len(words), step):
                    piece = " ".join(words[j : j + step])
                    pieces.append(
                        _Piece(
                            piece,
                            count_tokens(piece),
                            block.page,
                            block.boxes,
                            block.is_ocr,
                            i == 0 and j == 0,
                        )
                    )
                continue
            pieces.append(_Piece(part, part_tokens, block.page, block.boxes, block.is_ocr, i == 0))
    return pieces


def _pack(blocks: list[Block], heading_path: str, size: int, overlap: int) -> list[Chunk]:
    pieces = _pieces(blocks, size)
    chunks: list[Chunk] = []
    current: list[_Piece] = []
    total = 0
    for piece in pieces:
        if current and total + piece.tokens > size:
            chunks.append(_make_chunk(current, heading_path))
            current = _overlap_tail(current, overlap, size - piece.tokens)
            total = sum(p.tokens for p in current)
        current.append(piece)
        total += piece.tokens
    if current:
        chunks.append(_make_chunk(current, heading_path))
    return chunks


def _overlap_tail(previous: list[_Piece], overlap: int, room: int) -> list[_Piece]:
    """Whole sentences from the end of the last passage, up to the overlap size."""
    budget = min(overlap, room)
    if budget <= 0:
        return []
    sentences: list[_Piece] = []
    for piece in reversed(previous):
        for sentence in reversed(_sentences(piece.text)):
            tokens = count_tokens(sentence)
            if sum(s.tokens for s in sentences) + tokens > budget:
                return sentences
            sentences.insert(
                0, _Piece(sentence, tokens, piece.page, piece.boxes, piece.is_ocr, False)
            )
    return sentences


def _make_chunk(pieces: list[_Piece], heading_path: str) -> Chunk:
    text = ""
    for piece in pieces:
        if not text:
            text = piece.text
        elif piece.starts_paragraph:
            text += "\n\n" + piece.text
        else:
            text += " " + piece.text
    pages = [p.page for p in pieces if p.page is not None]
    boxes: list[Box] = []
    for piece in pieces:
        for box in piece.boxes:
            if box not in boxes:
                boxes.append(box)
    return Chunk(
        ordinal=0,
        kind="text",
        text=text,
        token_count=count_tokens(text),
        heading_path=heading_path,
        page_start=min(pages) if pages else None,
        page_end=max(pages) if pages else None,
        boxes=boxes,
        is_ocr=any(p.is_ocr for p in pieces),
    )


def _table_chunks(block: Block, heading_path: str, size: int) -> list[Chunk]:
    rows = [r for r in block.rows if any(c.strip() for c in r)]
    if not rows:
        return []
    header, body = rows[0], rows[1:]

    def render(table_rows: list[list[str]]) -> str:
        lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
        lines += ["| " + " | ".join(r) + " |" for r in table_rows]
        return "\n".join(lines)

    groups: list[list[list[str]]] = []
    current: list[list[str]] = []
    for row in body:
        if current and count_tokens(render(current + [row])) > size:
            groups.append(current)
            current = []
        current.append(row)
    groups.append(current)
    return [
        Chunk(
            ordinal=0,
            kind="table",
            text=render(group),
            token_count=count_tokens(render(group)),
            heading_path=heading_path,
            page_start=block.page,
            page_end=block.page,
            boxes=list(block.boxes),
            is_ocr=block.is_ocr,
        )
        for group in groups
    ]
