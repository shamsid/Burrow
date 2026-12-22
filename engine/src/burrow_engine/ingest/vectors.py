"""The LanceDB passage store from docs/database.md.

One table per embedding model, named ``passages_<model>_<dim>``, holds every
passage once. Collections are a list column used as a filter, so a file in
two collections isn't stored twice. The full-text index on ``text`` is
rebuilt after each import batch so new passages can be found.
"""

from __future__ import annotations

import re
import threading
import warnings
from pathlib import Path

import pyarrow as pa


def table_name(model_id: str, dimension: int) -> str:
    safe = re.sub(r"[^a-z0-9]+", "_", model_id.lower()).strip("_")
    return f"passages_{safe}_{dimension}"


def _schema(dimension: int) -> pa.Schema:
    return pa.schema(
        [
            pa.field("id", pa.string(), nullable=False),
            pa.field("file_id", pa.string(), nullable=False),
            pa.field("collection_ids", pa.list_(pa.string())),
            pa.field("vector", pa.list_(pa.float32(), dimension)),
            pa.field("text", pa.string()),
            pa.field("heading_path", pa.string()),
            pa.field("kind", pa.string()),
            pa.field("page_start", pa.int32()),
            pa.field("doc_date", pa.date32()),
            pa.field("file_type", pa.string()),
            pa.field("acl_key", pa.string()),
        ]
    )


# Columns returned by searches; the rest of a passage's details come from SQLite.
# The score columns are named so LanceDB doesn't warn that it adds them itself.
COLUMNS = ["id", "file_id", "text", "heading_path", "page_start"]
TEXT_COLUMNS = [*COLUMNS, "_score"]
VECTOR_COLUMNS = [*COLUMNS, "_distance"]


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


class VectorStore:
    """Thin wrapper so the rest of the engine never builds LanceDB filters by hand."""

    def __init__(self, folder: Path):
        import lancedb

        folder.mkdir(parents=True, exist_ok=True)
        self._db = lancedb.connect(str(folder))
        self._lock = threading.Lock()

    def _table(self, name: str, dimension: int | None = None, create: bool = False):
        if name in self._names():
            return self._db.open_table(name)
        if not create or dimension is None:
            return None
        return self._db.create_table(name, schema=_schema(dimension))

    def _names(self) -> list[str]:
        result = self._db.list_tables()
        return list(getattr(result, "tables", result))

    def tables(self) -> list[str]:
        return [n for n in self._names() if n.startswith("passages_")]

    def replace_file(self, name: str, dimension: int, file_id: str, rows: list[dict]) -> None:
        """Swap all of one file's passages for new ones."""
        with self._lock:
            table = self._table(name, dimension, create=True)
            table.delete(f"file_id = {_quote(file_id)}")
            if rows:
                table.add(pa.Table.from_pylist(rows, schema=_schema(dimension)))

    def delete_files(self, file_ids: list[str]) -> None:
        if not file_ids:
            return
        where = "file_id IN (" + ", ".join(_quote(f) for f in file_ids) + ")"
        with self._lock:
            for name in self.tables():
                self._db.open_table(name).delete(where)

    def set_collections(self, file_id: str, collection_ids: list[str]) -> None:
        """Rewrite one file's rows with a new collection list (no re-embedding)."""
        where = f"file_id = {_quote(file_id)}"
        with self._lock:
            for name in self.tables():
                table = self._db.open_table(name)
                rows = table.search().where(where).limit(None).to_arrow()
                if rows.num_rows == 0:
                    continue
                index = rows.schema.get_field_index("collection_ids")
                rows = rows.set_column(
                    index,
                    rows.schema.field("collection_ids"),
                    pa.array([collection_ids] * rows.num_rows, type=pa.list_(pa.string())),
                )
                table.delete(where)
                table.add(rows)

    def rebuild_text_index(self, name: str) -> None:
        with self._lock:
            table = self._table(name)
            if table is not None and table.count_rows() > 0:
                # create_fts_index is marked deprecated in LanceDB 0.42, but its
                # replacement doesn't take a text column from the sync API yet.
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", DeprecationWarning)
                    table.create_fts_index("text", replace=True)

    def count(self, name: str, file_id: str | None = None) -> int:
        table = self._table(name)
        if table is None:
            return 0
        return table.count_rows(f"file_id = {_quote(file_id)}" if file_id else None)

    def search_text(
        self, name: str, query: str, limit: int = 5, where: str | None = None
    ) -> list[dict]:
        """BM25 full-text search on ``text`` (M1-06), filtered before ranking."""
        table = self._table(name)
        if table is None:
            return []
        search = table.search(query, query_type="fts")
        if where:
            search = search.where(where, prefilter=True)
        return search.select(TEXT_COLUMNS).limit(limit).to_list()

    def search_vector(
        self, name: str, vector: list[float], limit: int = 5, where: str | None = None
    ) -> list[dict]:
        """Nearest passages by embedding (M1-06), filtered before ranking."""
        table = self._table(name)
        if table is None:
            return []
        search = table.search(vector, vector_column_name="vector")
        if where:
            search = search.where(where, prefilter=True)
        return search.select(VECTOR_COLUMNS).limit(limit).to_list()
