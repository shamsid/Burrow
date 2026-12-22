"""Chat history search (M1-17): find words across every saved chat.

Every question and answer is kept in the ``messages_fts`` full-text index (see
the triggers in ``0001_initial.sql``), together with its chat's title. A search
matches each word the person typed, as a word or the start of one, and returns
each matching chat once, best match first, with a short snippet of the best
message and the matched words marked.
"""

from __future__ import annotations

import json
import re

from sqlalchemy import text

MAX_WORDS = 12
DEFAULT_LIMIT = 50
SNIPPET_WORDS = 16

# Sentinels that snippet() puts around matched words. Control characters, so
# they can't be confused with anything in a question or an answer.
_OPEN, _CLOSE = "\x02", "\x03"
_WORD = re.compile(r"\w+", re.UNICODE)


def fts_query(query: str) -> str | None:
    """The FTS5 query for what was typed: every word, each as a prefix.

    Each word is quoted, so FTS5 operators and punctuation in the box are
    taken as plain text. Returns None when nothing searchable was typed.
    """
    words = _WORD.findall(query)[:MAX_WORDS]
    if not words:
        return None
    return " ".join(f'"{w}"*' for w in words)


def snippet_parts(snippet: str) -> list[dict]:
    """Split a marked snippet into ``{"text", "match"}`` parts for the screen."""
    parts: list[dict] = []
    for piece in re.split(f"({_OPEN}.*?{_CLOSE})", snippet):
        if not piece:
            continue
        if piece.startswith(_OPEN) and piece.endswith(_CLOSE):
            parts.append({"text": piece[1:-1], "match": True})
        else:
            parts.append({"text": piece.replace(_OPEN, "").replace(_CLOSE, ""), "match": False})
    return parts


def search_chats(db, query: str, limit: int = DEFAULT_LIMIT) -> list[dict]:
    match = fts_query(query)
    if match is None:
        return []
    with db.connect() as conn:
        rows = (
            conn.execute(
                text(
                    "WITH hits AS ("
                    "  SELECT m.chat_id, m.id AS message_id, m.role,"
                    "   snippet(messages_fts, -1, :open, :close, '…', :words) AS snippet,"
                    "   bm25(messages_fts) AS rank"
                    "  FROM messages_fts JOIN messages m ON m.id = messages_fts.message_id"
                    "  WHERE messages_fts MATCH :match"
                    "), best AS ("
                    "  SELECT *, ROW_NUMBER() OVER ("
                    "   PARTITION BY chat_id ORDER BY rank, message_id) AS n,"
                    "   COUNT(*) OVER (PARTITION BY chat_id) AS hits"
                    "  FROM hits"
                    ")"
                    " SELECT c.id, c.title, c.scope, c.whole_document, c.created_at,"
                    "  c.updated_at, b.message_id, b.role, b.snippet, b.hits,"
                    "  (SELECT COUNT(*) FROM messages x WHERE x.chat_id = c.id) AS message_count"
                    " FROM best b JOIN chats c ON c.id = b.chat_id"
                    " WHERE b.n = 1 ORDER BY b.rank, c.updated_at DESC LIMIT :limit"
                ),
                {
                    "match": match,
                    "open": _OPEN,
                    "close": _CLOSE,
                    "words": SNIPPET_WORDS,
                    "limit": limit,
                },
            )
            .mappings()
            .all()
        )
    return [
        {
            "id": r["id"],
            "title": r["title"],
            "scope": json.loads(r["scope"]),
            "whole_document": bool(r["whole_document"]),
            "message_count": r["message_count"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "match": {
                "message_id": r["message_id"],
                "role": r["role"],
                "hits": r["hits"],
                "snippet": snippet_parts(r["snippet"]),
            },
        }
        for r in rows
    ]
