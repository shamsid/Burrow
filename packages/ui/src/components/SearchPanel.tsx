import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { api, ApiError, type SearchHit, type SearchResult } from "../lib/api";
import { excerpt, pageLabel } from "../lib/format";

interface SearchPanelProps {
  /** The collection in view, or null to search every file. */
  collectionId: string | null;
  /** "Leases" or "your library", for the label and the not-found line. */
  target: string;
}

const NOTES: Record<SearchResult["notes"][number], string> = {
  search_model_not_running:
    "The search model isn't running, so this matched words only. " +
    "Start it on the Models screen for search by meaning.",
  reranker_not_running:
    "The ranking model isn't running, so results are in search order. " +
    "Start it on the Models screen for the best passage first.",
};

/** Search the library's passages (M1-06, M1-07) and show where each one is. */
export function SearchPanel({ collectionId, target }: SearchPanelProps) {
  const [query, setQuery] = useState("");
  const run = useMutation({
    mutationFn: (q: string) => api.search(q, { collectionId }),
  });
  const result = run.data;

  return (
    <section className="card stack" aria-labelledby="search-heading">
      <h2 id="search-heading" className="label" style={{ margin: 0 }}>
        Search {target}
      </h2>
      <form
        className="row"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          if (query.trim()) run.mutate(query.trim());
        }}
      >
        <label htmlFor="library-search" className="sr-only" style={{ position: "absolute", left: -9999 }}>
          Words or a question
        </label>
        <input
          id="library-search"
          className="input grow"
          type="search"
          placeholder="Words, a name, a code or a question"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button type="submit" className="btn" disabled={!query.trim() || run.isPending}>
          {run.isPending ? "Searching…" : "Search"}
        </button>
      </form>

      {run.error && (
        <div className="notice notice-danger" role="alert">
          {run.error instanceof ApiError ? run.error.message : "Search didn't work. Try again."}
        </div>
      )}

      {result && !run.isPending && (
        <div className="stack" role="status" aria-live="polite">
          {result.notes.map((note) => (
            <div key={note} className="notice notice-info">
              {NOTES[note]}
            </div>
          ))}
          {result.found ? (
            <>
              <p className="meta" style={{ margin: 0 }}>
                {result.results.length === 1 ? "1 passage" : `${result.results.length} passages`}
              </p>
              <ResultList hits={result.results} />
            </>
          ) : result.related.length > 0 ? (
            <>
              <p style={{ margin: 0 }}>Nothing in {target} answers this. These passages come closest:</p>
              <ResultList hits={result.related} />
            </>
          ) : (
            <p style={{ margin: 0 }}>Nothing in {target} matches this.</p>
          )}
        </div>
      )}
    </section>
  );
}

function ResultList({ hits }: { hits: SearchHit[] }) {
  return (
    <ol className="search-results">
      {hits.map((hit) => {
        const page = pageLabel(hit.page_start, hit.page_end);
        return (
          <li key={hit.passage_id} className="search-result">
            <div className="row" style={{ gap: 8 }}>
              <strong className="grow">{hit.file_name}</strong>
              {page && <span className="meta">{page}</span>}
              {hit.is_ocr && <span className="badge badge-warn">Scanned</span>}
            </div>
            {hit.heading_path && <p className="meta search-heading">{hit.heading_path}</p>}
            <p className="search-text">{excerpt(hit.text)}</p>
          </li>
        );
      })}
    </ol>
  );
}
