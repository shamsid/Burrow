"""Chats: their store, and answers with citations, following docs/architecture.md.

An answer takes these steps:

1. Scope (M1-05): the chat's scope (all files, a collection, or picked files).
2. Whole document (M1-09): when the chat asks for it and the files fit the
   model next to the question, every passage of those files is sent in order.
   When they don't fit, the answer says so and searches instead.
3. Search (M1-06, M1-07): the passages that answer the question, from
   ``search.SearchService``.
4. Weak match: when nothing passes the relevance threshold, the nearest
   passages still go to the chat model, which says when they don't answer the
   question, and the answer carries a note to check it. Only when search finds
   no passage at all is the answer the fixed "not found" reply (M1-10), without
   asking the model.
4b. First passages: each of the top files' first passage goes in too, because
   facts about a whole document (who sent it, its date, whose account it is)
   are usually on its first page and rarely match the question's words.
5. Fit (M1-11): ``prompt.build`` drops the lowest passages that don't fit and
   counts them for the warning.
6. Stream (M1-16): the model's words go to the screen as they arrive, and the
   Stop button ends the answer, keeping what was written.
7. Check citations (M1-08): markers that name no source are removed, the rest
   renumbered, and the message stores passage ids, not copies of their text.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Iterator

from sqlalchemy import text

from burrow_engine.chat.citations import renumber, strip_thinking
from burrow_engine.chat.prompt import ContextTooSmall, build
from burrow_engine.ids import now_ms, uuid7
from burrow_engine.models.chat import THOUGHT_ONLY, ChatModel, ChatUnavailable
from burrow_engine.search.service import Hit, Scope, SearchService

log = logging.getLogger(__name__)

NOT_FOUND_ANSWER = "I couldn't find this in your documents, so I won't guess."
WHOLE_DOCUMENT_MAX_FILES = 10
TITLE_LENGTH = 60
CONTEXT_PASSAGES = 2  # passages shown either side of a cited one in files without pages
LEAD_FILES = 3  # files whose first passage is added to a searched answer


class UnknownChat(LookupError):
    """No chat has this id."""


class ChatBusy(RuntimeError):
    """The chat is already writing an answer."""


class UnknownPassage(LookupError):
    """No passage has this id (its file may have been removed)."""


def scope_from_json(value: dict) -> Scope:
    kind = value.get("type", "all")
    if kind == "collection":
        return Scope(collection_id=str(value["id"]))
    if kind == "files":
        return Scope(file_ids=[str(i) for i in value.get("ids") or []])
    return Scope()


def scope_to_json(scope: Scope) -> dict:
    if scope.file_ids:
        return {"type": "files", "ids": scope.file_ids}
    if scope.collection_id:
        return {"type": "collection", "id": scope.collection_id}
    return {"type": "all"}


def make_title(question: str) -> str:
    flat = " ".join(question.split())
    if len(flat) <= TITLE_LENGTH:
        return flat
    cut = flat[:TITLE_LENGTH].rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:?") + "…"


class ChatService:
    def __init__(
        self,
        db,
        search: SearchService,
        chat_model: Callable[[], ChatModel],
        unavailable: tuple[type[Exception], ...] = (ChatUnavailable,),
    ):
        self.db = db
        self.search = search
        self.chat_model = chat_model
        # Errors that mean "no chat model right now" (the server manager's too).
        self.unavailable = (ChatUnavailable, *unavailable)
        self._active: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    # Store -------------------------------------------------------------------

    def create(self, scope: Scope, whole_document: bool = False) -> dict:
        self.search.check_scope(scope)
        chat_id, now = uuid7(), now_ms()
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO chats (id, title, scope, whole_document, created_at, updated_at)"
                    " VALUES (:id, NULL, :scope, :whole, :now, :now)"
                ),
                {
                    "id": chat_id,
                    "scope": json.dumps(scope_to_json(scope)),
                    "whole": int(whole_document),
                    "now": now,
                },
            )
        return self.get(chat_id)

    def list(self, limit: int = 200) -> list[dict]:
        with self.db.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.chat_id = c.id)"
                    " AS message_count FROM chats c ORDER BY c.updated_at DESC LIMIT :limit"
                ),
                {"limit": limit},
            ).mappings()
            return [self._chat_dict(r) for r in rows]

    def get(self, chat_id: str) -> dict:
        row = self._chat_row(chat_id)
        chat = self._chat_dict(row)
        chat["messages"] = self._messages(chat_id)
        chat["answering"] = chat_id in self._active
        return chat

    def update(
        self,
        chat_id: str,
        title: str | None = None,
        scope: Scope | None = None,
        whole_document: bool | None = None,
    ) -> dict:
        self._chat_row(chat_id)
        changes: dict = {}
        if title is not None:
            changes["title"] = title.strip() or None
        if scope is not None:
            self.search.check_scope(scope)
            changes["scope"] = json.dumps(scope_to_json(scope))
        if whole_document is not None:
            changes["whole_document"] = int(whole_document)
        if changes:
            sets = ", ".join(f"{key} = :{key}" for key in changes)
            with self.db.begin() as conn:
                conn.execute(
                    text(f"UPDATE chats SET {sets}, updated_at = :now WHERE id = :id"),
                    {**changes, "now": now_ms(), "id": chat_id},
                )
        return self.get(chat_id)

    def delete(self, chat_id: str) -> None:
        self._chat_row(chat_id)
        self.stop(chat_id)
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "DELETE FROM message_citations WHERE message_id IN"
                    " (SELECT id FROM messages WHERE chat_id = :id)"
                ),
                {"id": chat_id},
            )
            conn.execute(text("DELETE FROM messages WHERE chat_id = :id"), {"id": chat_id})
            conn.execute(text("DELETE FROM chats WHERE id = :id"), {"id": chat_id})

    def stop(self, chat_id: str) -> bool:
        """End the answer being written in this chat, keeping what was written."""
        event = self._active.get(chat_id)
        if event is None:
            return False
        event.set()
        return True

    # Answers -----------------------------------------------------------------

    def ask(self, chat_id: str, question: str) -> Iterator[dict]:
        """Events for one answer: status, sources, token, then done or error.

        Checks run here, before the first event, so the route can refuse with
        a plain HTTP error; the answer itself runs as the events are read.
        """
        row = self._chat_row(chat_id)
        scope = scope_from_json(json.loads(row["scope"]))
        self.search.check_scope(scope)
        with self._lock:
            if chat_id in self._active:
                raise ChatBusy(chat_id)
            stop = threading.Event()
            self._active[chat_id] = stop
        return self._answer(row, scope, question.strip(), stop)

    def _answer(self, chat, scope: Scope, question: str, stop: threading.Event) -> Iterator[dict]:
        chat_id = chat["id"]
        started = time.monotonic()
        try:
            history = self._history(chat_id)
            yield {"type": "status", "state": "searching"}
            notes: list[str] = []
            too_long: list[str] = []

            candidates: list[Hit] | None = None
            mode = "search"
            if chat["whole_document"]:
                candidates, note = self._whole_document(scope)
                if note:
                    notes.append(note)
                if candidates is not None:
                    mode = "whole_document"
            if candidates is None:
                result = self.search.search(question, scope)
                notes += result.notes
                candidates = self._searched(result, notes)
                if not candidates:
                    yield self._not_found(chat, question, result.related, notes)
                    return

            yield {"type": "status", "state": "starting_model"}
            try:
                model = self.chat_model()
                try:
                    prompt = build(model, question, candidates, history)
                except ContextTooSmall:
                    if mode != "whole_document":
                        raise
                    prompt = None
                if mode == "whole_document" and (prompt is None or prompt.dropped):
                    # M1-09: too long to send whole, so search instead and say so.
                    too_long = sorted({h.file_name for h in candidates})
                    notes.append("whole_document_too_long")
                    mode = "search"
                    result = self.search.search(question, scope)
                    notes += result.notes
                    candidates = self._searched(result, notes)
                    if not candidates:
                        yield self._not_found(
                            chat, question, result.related, notes, too_long=too_long
                        )
                        return
                    prompt = build(model, question, candidates, history)
            except self.unavailable as exc:
                log.warning("Chat %s: chat model not available: %s", chat_id, exc)
                yield {"type": "error", "code": "chat_model_not_running", "message": str(exc)}
                return
            except ContextTooSmall:
                yield {
                    "type": "error",
                    "code": "context_too_small",
                    "message": "The chosen model can't read this much at once. "
                    "Pick a model that reads more, or ask a shorter question.",
                }
                return

            self._save_user(chat, question)
            kept = prompt.kept
            yield {
                "type": "sources",
                "mode": mode,
                "passages": len(kept),
                "files": len({h.file_id for h in kept}),
                "passages_dropped": prompt.dropped,
                "notes": notes,
                "too_long_files": too_long,
            }

            raw, sent, pieces = "", "", 0
            first_token_ms: int | None = None
            stopped, cut_off, finished = False, False, False
            reason = ""
            pieces_in = model.stream(prompt.messages, prompt.max_tokens)
            try:
                for piece in pieces_in:
                    if stop.is_set():
                        stopped = True
                        break
                    raw += piece
                    pieces += 1
                    visible = strip_thinking(raw)
                    if len(visible) > len(sent):
                        if first_token_ms is None:
                            first_token_ms = int((time.monotonic() - started) * 1000)
                        yield {"type": "token", "text": visible[len(sent) :]}
                        sent = visible
                finished = True
            except ChatUnavailable as exc:
                log.warning("chat stream ended early: %s", exc)
                cut_off = True
                reason = str(exc)
            finally:
                # Closing the request tells the server to stop writing.
                close = getattr(pieces_in, "close", None)
                if close:
                    close()
                # Runs also when the screen goes away mid-answer: keep what was written.
                stopped = stopped or not (finished or cut_off)
                content, order = renumber(strip_thinking(raw), len(kept))
                content = content.strip()
                message = None
                if content:
                    message = self._save_answer(
                        chat_id,
                        content=content,
                        cited=[kept[n - 1] for n in order],
                        model_id=model.model_id,
                        passages_dropped=prompt.dropped,
                        tokens_in=prompt.tokens_in,
                        tokens_out=pieces,
                        latency_ms=first_token_ms,
                    )

            if message is None:
                if stopped:
                    code, text_ = "stopped", "Stopped before any words were written."
                elif cut_off:
                    code = "chat_model_not_running"
                    text_ = f"The chat model stopped before answering. {reason}"
                elif raw.strip():
                    # An unclosed <think> block: thoughts in the text itself.
                    code = "no_answer"
                    text_ = f"The chat model wrote no answer: {THOUGHT_ONLY}."
                else:
                    code = "no_answer"
                    text_ = "The chat model finished without writing anything. Try again."
                log.warning("Chat %s: no answer (%s). %s", chat_id, code, text_.strip())
                yield {"type": "error", "code": code, "message": text_.strip()}
                return
            if stopped:
                notes.append("stopped")
            if cut_off:
                notes.append("cut_off")
            log.info(
                "Chat %s answered with %s: %s, %d passages sent (%d left out), %d tokens in,"
                " first words after %s ms, done in %d ms%s",
                chat_id,
                model.model_id,
                mode,
                len(kept),
                prompt.dropped,
                prompt.tokens_in,
                first_token_ms,
                int((time.monotonic() - started) * 1000),
                f" ({', '.join(notes)})" if notes else "",
            )
            message.update(notes=notes, too_long_files=too_long, mode=mode)
            yield {
                "type": "done",
                "message": message,
                "chat": self._chat_dict(self._chat_row(chat_id)),
            }
        finally:
            with self._lock:
                self._active.pop(chat_id, None)

    def _not_found(
        self, chat, question: str, related: list[Hit], notes: list[str], too_long=()
    ) -> dict:
        log.info("Chat %s: nothing in the documents matched, so the model wasn't asked", chat["id"])
        self._save_user(chat, question)
        message = self._save_answer(
            chat["id"], content=NOT_FOUND_ANSWER, cited=related, not_found=True
        )
        message.update(notes=notes, too_long_files=list(too_long), mode="search")
        return {
            "type": "done",
            "message": message,
            "chat": self._chat_dict(self._chat_row(chat["id"])),
        }

    def _searched(self, result, notes: list[str]) -> list[Hit]:
        """The passages to answer from: the search results, or the nearest ones.

        Questions about a document as a whole ("what is the bank name?") often
        score low against every passage, so when nothing passes the threshold
        the nearest passages still go to the model, which is told to say when
        they don't answer. The note asks the reader to check the answer.
        """
        hits = result.results
        if not hits and result.related:
            hits = result.related
            notes.append("weak_match")
        return self._with_first_passages(hits) if hits else []

    def _with_first_passages(self, hits: list[Hit]) -> list[Hit]:
        """Each top file's first passage, placed just after that file's best passage."""
        files = list(dict.fromkeys(h.file_id for h in hits))[:LEAD_FILES]
        if not files:
            return hits
        with self.db.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT p.id, p.file_id, p.text, p.heading_path, p.kind, p.page_start,"
                    " p.page_end, p.is_ocr, f.display_name, f.path FROM passages p"
                    " JOIN files f ON f.id = p.file_id"
                    " WHERE p.file_id IN (SELECT value FROM json_each(:ids))"
                    " AND p.ordinal = (SELECT MIN(q.ordinal) FROM passages q"
                    " WHERE q.file_id = p.file_id)"
                ),
                {"ids": json.dumps(files)},
            ).mappings()
            first = {r["file_id"]: _hit(r) for r in rows}
        have = {h.passage_id for h in hits}
        out: list[Hit] = []
        for h in hits:
            out.append(h)
            lead = first.pop(h.file_id, None)
            if lead is not None and lead.passage_id not in have:
                out.append(lead)
        return out

    def _whole_document(self, scope: Scope) -> tuple[list[Hit] | None, str | None]:
        """Every passage of the scope's files in reading order, or None with a reason."""
        with self.db.connect() as conn:
            if scope.file_ids:
                ids = scope.file_ids
            elif scope.collection_id:
                ids = [
                    r[0]
                    for r in conn.execute(
                        text(
                            "SELECT cf.file_id FROM collection_files cf JOIN files f"
                            " ON f.id = cf.file_id WHERE cf.collection_id = :c"
                            " AND f.status = 'ready'"
                        ),
                        {"c": scope.collection_id},
                    )
                ]
            else:
                ids = [
                    r[0] for r in conn.execute(text("SELECT id FROM files WHERE status = 'ready'"))
                ]
            if not ids:
                return None, None
            if len(ids) > WHOLE_DOCUMENT_MAX_FILES:
                return None, "whole_document_too_many_files"
            rows = conn.execute(
                text(
                    "SELECT p.id, p.file_id, p.text, p.heading_path, p.kind, p.page_start,"
                    " p.page_end, p.is_ocr, f.display_name, f.path FROM passages p"
                    " JOIN files f ON f.id = p.file_id"
                    " WHERE p.file_id IN (SELECT value FROM json_each(:ids))"
                    " ORDER BY f.display_name, f.path, p.ordinal"
                ),
                {"ids": json.dumps(ids)},
            ).mappings()
            hits = [_hit(r) for r in rows]
        return (hits or None), None

    # Rows ----------------------------------------------------------------------

    def _chat_row(self, chat_id: str):
        with self.db.connect() as conn:
            row = (
                conn.execute(
                    text(
                        "SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.chat_id = c.id)"
                        " AS message_count FROM chats c WHERE c.id = :id"
                    ),
                    {"id": chat_id},
                )
                .mappings()
                .first()
            )
        if row is None:
            raise UnknownChat(chat_id)
        return row

    def _chat_dict(self, row) -> dict:
        return {
            "id": row["id"],
            "title": row["title"],
            "scope": json.loads(row["scope"]),
            "whole_document": bool(row["whole_document"]),
            "message_count": row["message_count"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _history(self, chat_id: str) -> list[dict]:
        """Earlier questions and answers; not-found replies add nothing for the model."""
        with self.db.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT role, content FROM messages WHERE chat_id = :id"
                    " AND role IN ('user','assistant') AND not_found = 0"
                    " ORDER BY created_at, rowid"
                ),
                {"id": chat_id},
            )
            return [{"role": r.role, "content": r.content} for r in rows]

    def _save_user(self, chat, question: str) -> None:
        now = now_ms()
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO messages (id, chat_id, role, content, created_at)"
                    " VALUES (:id, :chat, 'user', :content, :now)"
                ),
                {"id": uuid7(), "chat": chat["id"], "content": question, "now": now},
            )
            conn.execute(
                text(
                    "UPDATE chats SET updated_at = :now, title = COALESCE(title, :title)"
                    " WHERE id = :id"
                ),
                {"now": now, "title": make_title(question), "id": chat["id"]},
            )

    def _save_answer(
        self,
        chat_id: str,
        content: str,
        cited: list[Hit],
        not_found: bool = False,
        model_id: str | None = None,
        passages_dropped: int = 0,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
        latency_ms: int | None = None,
    ) -> dict:
        message_id, now = uuid7(), now_ms()
        with self.db.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO messages (id, chat_id, role, content, model_id, not_found,"
                    " passages_dropped, tokens_in, tokens_out, latency_ms, created_at)"
                    " VALUES (:id, :chat, 'assistant', :content, :model, :nf, :dropped,"
                    " :tin, :tout, :lat, :now)"
                ),
                {
                    "id": message_id,
                    "chat": chat_id,
                    "content": content,
                    "model": model_id,
                    "nf": int(not_found),
                    "dropped": passages_dropped,
                    "tin": tokens_in,
                    "tout": tokens_out,
                    "lat": latency_ms,
                    "now": now,
                },
            )
            # Passages removed since the search started are left out, not cited.
            for number, hit in enumerate(cited, start=1):
                conn.execute(
                    text(
                        "INSERT INTO message_citations"
                        " (message_id, number, passage_id, file_id, page, rerank_score)"
                        " SELECT :m, :n, id, file_id, page_start, :score FROM passages"
                        " WHERE id = :p"
                    ),
                    {"m": message_id, "n": number, "p": hit.passage_id, "score": hit.score},
                )
            conn.execute(
                text("UPDATE chats SET updated_at = :now WHERE id = :id"),
                {"now": now, "id": chat_id},
            )
        return next(m for m in self._messages(chat_id) if m["id"] == message_id)

    def _messages(self, chat_id: str) -> list[dict]:
        with self.db.connect() as conn:
            messages = [
                {
                    "id": r["id"],
                    "role": r["role"],
                    "content": r["content"],
                    "not_found": bool(r["not_found"]),
                    "passages_dropped": r["passages_dropped"],
                    "model_id": r["model_id"],
                    "created_at": r["created_at"],
                    "citations": [],
                }
                for r in conn.execute(
                    text(
                        "SELECT * FROM messages WHERE chat_id = :id"
                        " AND role IN ('user','assistant') ORDER BY created_at, rowid"
                    ),
                    {"id": chat_id},
                ).mappings()
            ]
            by_id = {m["id"]: m for m in messages}
            for r in conn.execute(
                text(
                    "SELECT c.message_id, c.number, c.rerank_score, p.id AS passage_id,"
                    " p.file_id, p.text, p.heading_path, p.page_start, p.page_end, p.is_ocr,"
                    " f.display_name, f.path FROM message_citations c"
                    " JOIN messages m ON m.id = c.message_id"
                    " JOIN passages p ON p.id = c.passage_id JOIN files f ON f.id = p.file_id"
                    " WHERE m.chat_id = :id ORDER BY c.message_id, c.number"
                ),
                {"id": chat_id},
            ).mappings():
                by_id[r["message_id"]]["citations"].append(
                    {
                        "number": r["number"],
                        "passage_id": r["passage_id"],
                        "file_id": r["file_id"],
                        "file_name": _file_name(r),
                        "heading_path": r["heading_path"],
                        "page_start": r["page_start"],
                        "page_end": r["page_end"],
                        "is_ocr": bool(r["is_ocr"]),
                        "score": r["rerank_score"],
                        "excerpt": r["text"][:280],
                    }
                )
        return messages

    # Source viewer (M1-08) -------------------------------------------------------

    def passage_context(self, passage_id: str) -> dict:
        """The cited passage with the text around it: its page(s), or nearby passages."""
        with self.db.connect() as conn:
            cited = (
                conn.execute(
                    text(
                        "SELECT p.*, f.display_name, f.path, f.page_count, f.mime_type"
                        " FROM passages p JOIN files f ON f.id = p.file_id WHERE p.id = :id"
                    ),
                    {"id": passage_id},
                )
                .mappings()
                .first()
            )
            if cited is None:
                raise UnknownPassage(passage_id)
            if cited["page_start"] is not None:
                first = cited["page_start"]
                last = cited["page_end"] if cited["page_end"] is not None else first
                rows = conn.execute(
                    text(
                        "SELECT * FROM passages WHERE file_id = :f AND page_start IS NOT NULL"
                        " AND page_start <= :last AND COALESCE(page_end, page_start) >= :first"
                        " ORDER BY ordinal"
                    ),
                    {"f": cited["file_id"], "first": first, "last": last},
                ).mappings()
            else:
                rows = conn.execute(
                    text(
                        "SELECT * FROM passages WHERE file_id = :f"
                        " AND ordinal BETWEEN :lo AND :hi ORDER BY ordinal"
                    ),
                    {
                        "f": cited["file_id"],
                        "lo": cited["ordinal"] - CONTEXT_PASSAGES,
                        "hi": cited["ordinal"] + CONTEXT_PASSAGES,
                    },
                ).mappings()
            passages = [
                {
                    "id": r["id"],
                    "text": r["text"],
                    "kind": r["kind"],
                    "heading_path": r["heading_path"],
                    "page_start": r["page_start"],
                    "page_end": r["page_end"],
                    "is_ocr": bool(r["is_ocr"]),
                    "cited": r["id"] == passage_id,
                }
                for r in rows
            ]
        return {
            "passage_id": passage_id,
            "file": {
                "id": cited["file_id"],
                "name": _file_name(cited),
                "path": cited["path"],
                "page_count": cited["page_count"],
                "mime_type": cited["mime_type"],
            },
            "page_start": cited["page_start"],
            "page_end": cited["page_end"],
            "passages": passages,
        }


def _file_name(row) -> str:
    return row["display_name"] or re.split(r"[\\/]", row["path"])[-1]


def _hit(r) -> Hit:
    return Hit(
        passage_id=r["id"],
        file_id=r["file_id"],
        file_name=_file_name(r),
        text=r["text"],
        heading_path=r["heading_path"],
        kind=r["kind"],
        page_start=r["page_start"],
        page_end=r["page_end"],
        is_ocr=bool(r["is_ocr"]),
        score=None,
        fused_score=0.0,
        matched_by=[],
    )
