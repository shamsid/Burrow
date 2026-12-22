"""Find the passages that answer a question, following docs/architecture.md.

1. Resolve the scope (M1-05): every file, one collection, or picked files.
   The scope becomes a LanceDB filter applied before ranking, so passages
   outside it are never candidates.
2. Hybrid search (M1-06): BM25 full-text search on the question's words and
   vector search on its embedding, each keeping the top 50, merged by
   reciprocal rank fusion (the same RRF LanceDB uses for hybrid search).
3. Rerank (M1-07): the merged top 50 go to the local reranking server; the
   best 8 above the relevance threshold are kept.
4. Not found (M1-10): when the reranker scores nothing above the threshold,
   the result says so and offers the nearest passages as "possibly related".

Each step degrades instead of failing: with no embedding server the search is
keyword only, and with no reranking server the fused order is used as is.
The result says which of these happened, so the screens can tell the user.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Protocol

from sqlalchemy import text

from burrow_engine.ingest.embedder import Embedder, EmbeddingUnavailable
from burrow_engine.ingest.vectors import VectorStore, table_name

log = logging.getLogger(__name__)

CANDIDATES = 50  # kept from each of keyword and vector search, then after fusion
RESULTS = 8  # passages handed on after reranking
RRF_K = 60  # the usual reciprocal rank fusion constant
# Reranker scores are read as probabilities (0 to 1). Passages below this are
# "not relevant". Not yet tuned on the test set with the real Qwen3 reranker.
MIN_SCORE = 0.25
RELATED = 3  # nearest passages offered when nothing passes the threshold
MAX_FILES_IN_SCOPE = 500


class Reranker(Protocol):
    def rerank(
        self, query: str, passages: list[str], top_n: int | None = None
    ) -> list[tuple[int, float]]: ...


class UnknownScope(LookupError):
    """The scope names a collection or file that doesn't exist."""


@dataclass
class Scope:
    collection_id: str | None = None
    file_ids: list[str] = field(default_factory=list)

    @property
    def kind(self) -> str:
        if self.file_ids:
            return "files"
        return "collection" if self.collection_id else "all"


@dataclass
class Hit:
    passage_id: str
    file_id: str
    file_name: str
    text: str
    heading_path: str | None
    kind: str
    page_start: int | None
    page_end: int | None
    is_ocr: bool
    score: float | None  # reranker relevance, 0 to 1, when the reranker ran
    fused_score: float  # reciprocal rank fusion score
    matched_by: list[str]  # "keyword", "meaning" or both


@dataclass
class SearchResult:
    query: str
    scope: str
    mode: str  # "hybrid", "keyword", "meaning" or "none"
    reranked: bool
    found: bool
    results: list[Hit]
    related: list[Hit]
    notes: list[str]
    took_ms: int

    def as_dict(self) -> dict:
        return asdict(self)


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def keyword_query(question: str) -> str:
    """The question as words for BM25.

    LanceDB's full-text parser treats quotes as phrase queries (which need a
    position index we don't build) and some symbols as operators, so only
    word characters and a few joiners that appear in codes are kept.
    """
    cleaned = re.sub(r"[^\w\s.\-/']", " ", question)
    return " ".join(cleaned.split())


def rrf(rankings: dict[str, list[str]], k: int = RRF_K) -> list[tuple[str, float, list[str]]]:
    """Reciprocal rank fusion: (id, score, which lists had it), best first."""
    scores: dict[str, float] = {}
    sources: dict[str, list[str]] = {}
    for name, ids in rankings.items():
        for rank, pid in enumerate(ids):
            scores[pid] = scores.get(pid, 0.0) + 1.0 / (k + rank + 1)
            sources.setdefault(pid, []).append(name)
    order = sorted(scores, key=lambda pid: scores[pid], reverse=True)
    return [(pid, scores[pid], sources[pid]) for pid in order]


def as_probability(score: float) -> float:
    """Reranker scores as 0 to 1. Raw logits (outside 0 to 1) go through a sigmoid."""
    if 0.0 <= score <= 1.0:
        return score
    return 1.0 / (1.0 + math.exp(-score))


class SearchService:
    def __init__(
        self,
        db,
        vectors: VectorStore,
        embedder: Callable[[], Embedder | None],
        reranker: Callable[[], Reranker | None],
        min_score: float = MIN_SCORE,
    ):
        self.db = db
        self.vectors = vectors
        self.embedder = embedder
        self.reranker = reranker
        self.min_score = min_score

    def search(self, query: str, scope: Scope | None = None, limit: int = RESULTS) -> SearchResult:
        started = time.monotonic()
        scope = scope or Scope()
        query = query.strip()
        notes: list[str] = []
        where = self._where(scope)

        # Embed the question first: the vector size names the table to search.
        vector = None
        embedder = self.embedder()
        if embedder is None:
            notes.append("search_model_not_running")
        else:
            try:
                vector = embedder.embed([query])[0]
            except EmbeddingUnavailable as exc:
                log.warning("query embedding failed: %s", exc)
                notes.append("search_model_not_running")
        table = self._table(embedder, vector)

        rankings: dict[str, list[str]] = {}
        if table is not None:
            words = keyword_query(query)
            if words:
                found = self._safe(self.vectors.search_text, table, words, where)
                if found is not None:
                    rankings["keyword"] = [r["id"] for r in found]
            if vector is not None:
                found = self._safe(self.vectors.search_vector, table, vector, where)
                if found is not None:
                    rankings["meaning"] = [r["id"] for r in found]
        mode = {
            frozenset({"keyword", "meaning"}): "hybrid",
            frozenset({"keyword"}): "keyword",
            frozenset({"meaning"}): "meaning",
        }.get(frozenset(rankings), "none")

        fused = rrf(rankings)[:CANDIDATES]
        hits = self._hydrate(fused)

        reranked = False
        if hits:
            reranker = self.reranker()
            if reranker is None:
                notes.append("reranker_not_running")
            else:
                try:
                    order = reranker.rerank(query, [_rerank_text(h) for h in hits])
                except Exception as exc:  # noqa: BLE001 - a broken reranker must not break search
                    log.warning("reranking failed: %s", exc)
                    notes.append("reranker_not_running")
                else:
                    reranked = True
                    for index, score in order:
                        hits[index].score = round(as_probability(score), 4)
                    hits.sort(key=lambda h: h.score if h.score is not None else -1.0, reverse=True)

        if reranked:
            results = [h for h in hits if (h.score or 0.0) >= self.min_score][:limit]
            related = [] if results else hits[:RELATED]
        else:
            results, related = hits[:limit], []

        took_ms = int((time.monotonic() - started) * 1000)
        log.info(
            "Searched %s: %s%s, %d passages found, %d ms%s",
            scope.kind,
            mode,
            ", reranked" if reranked else "",
            len(results),
            took_ms,
            f" ({', '.join(notes)})" if notes else "",
        )
        return SearchResult(
            query=query,
            scope=scope.kind,
            mode=mode,
            reranked=reranked,
            found=bool(results),
            results=results,
            related=related,
            notes=notes,
            took_ms=took_ms,
        )

    def check_scope(self, scope: Scope) -> None:
        """Raise UnknownScope when the scope names a file or collection that's gone."""
        self._where(scope)

    # Steps -----------------------------------------------------------------

    def _where(self, scope: Scope) -> str | None:
        """The scope as a LanceDB filter, after checking it names real things."""
        with self.db.connect() as conn:
            if scope.file_ids:
                ids = list(dict.fromkeys(scope.file_ids))
                if len(ids) > MAX_FILES_IN_SCOPE:
                    raise ValueError(f"Pick at most {MAX_FILES_IN_SCOPE} files")
                known = {
                    r.id
                    for r in conn.execute(
                        text(
                            "SELECT id FROM files WHERE id IN (SELECT value FROM json_each(:ids))"
                        ),
                        {"ids": _json_list(ids)},
                    )
                }
                if len(known) != len(ids):
                    raise UnknownScope("file")
                return "file_id IN (" + ", ".join(_quote(i) for i in ids) + ")"
            if scope.collection_id:
                exists = conn.execute(
                    text("SELECT 1 FROM collections WHERE id = :c"), {"c": scope.collection_id}
                ).first()
                if not exists:
                    raise UnknownScope("collection")
                return f"array_has(collection_ids, {_quote(scope.collection_id)})"
        return None

    def _table(self, embedder: Embedder | None, vector: list[float] | None) -> str | None:
        """The passages table to search.

        With the search model running it's that model's table. Without it,
        keyword search still works on the table the library was indexed into.
        """
        tables = self.vectors.tables()
        if embedder is not None and vector is not None:
            name = table_name(embedder.model_id, len(vector))
            return name if name in tables else None
        if not tables:
            return None
        if embedder is not None:
            # The model is known but didn't answer: its table, if it has one.
            prefix = table_name(embedder.model_id, 0).rsplit("_", 1)[0] + "_"
            mine = [t for t in tables if t.startswith(prefix)]
            if mine:
                return mine[0]
        return max(tables, key=lambda t: self.vectors.count(t))

    def _safe(self, fn, table: str, query, where: str | None) -> list[dict] | None:
        try:
            return fn(table, query, limit=CANDIDATES, where=where)
        except Exception as exc:  # noqa: BLE001 - e.g. no full-text index yet
            log.warning("%s failed on %s: %s", fn.__name__, table, exc)
            return None

    def _hydrate(self, fused: list[tuple[str, float, list[str]]]) -> list[Hit]:
        """Passage and file details from SQLite, in fused order.

        A passage LanceDB still has but SQLite doesn't (a file removed a moment
        ago) is dropped, so a result always points at something that exists.
        """
        if not fused:
            return []
        ids = [pid for pid, _, _ in fused]
        with self.db.connect() as conn:
            found = {
                r.id: r
                for r in conn.execute(
                    text(
                        "SELECT p.id, p.file_id, p.text, p.heading_path, p.kind, p.page_start,"
                        " p.page_end, p.is_ocr, f.display_name, f.path FROM passages p"
                        " JOIN files f ON f.id = p.file_id"
                        " WHERE p.id IN (SELECT value FROM json_each(:ids))"
                    ),
                    {"ids": _json_list(ids)},
                )
            }
        hits = []
        for pid, fused_score, sources in fused:
            r = found.get(pid)
            if r is None:
                continue
            hits.append(
                Hit(
                    passage_id=r.id,
                    file_id=r.file_id,
                    file_name=r.display_name or re.split(r"[\\/]", r.path)[-1],
                    text=r.text,
                    heading_path=r.heading_path,
                    kind=r.kind,
                    page_start=r.page_start,
                    page_end=r.page_end,
                    is_ocr=bool(r.is_ocr),
                    score=None,
                    fused_score=round(fused_score, 6),
                    matched_by=sources,
                )
            )
        return hits


def _rerank_text(hit: Hit) -> str:
    return f"{hit.heading_path}\n{hit.text}" if hit.heading_path else hit.text


def _json_list(values: list[str]) -> str:
    return json.dumps(values)
