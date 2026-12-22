import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api, ApiError, type Citation } from "../lib/api";
import { pageLabel } from "../lib/format";

interface SourceViewerProps {
  citations: Citation[];
  index: number;
  onIndex: (index: number) => void;
  onClose: () => void;
  onShowInLibrary: () => void;
}

/** The cited passage in place, highlighted, with the text around it (M1-08). */
export function SourceViewer({ citations, index, onIndex, onClose, onShowInLibrary }: SourceViewerProps) {
  const citation = citations[index];
  const context = useQuery({
    queryKey: ["passage", citation.passage_id],
    queryFn: () => api.passageContext(citation.passage_id),
  });
  const cited = useRef<HTMLElement>(null);

  useEffect(() => {
    cited.current?.scrollIntoView?.({ block: "center" });
  }, [context.data]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const data = context.data;
  const page = pageLabel(citation.page_start, citation.page_end);
  const pages = data?.file.page_count;
  const where = [
    page && (pages ? `${page} of ${pages}` : page),
    `Source ${index + 1} of ${citations.length}`,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <aside className="viewer" aria-label="Source">
      <header className="viewer-header">
        <div className="grow" style={{ minWidth: 0 }}>
          <div className="file-name">{citation.file_name}</div>
          <div className="meta">{where}</div>
        </div>
        <button
          type="button"
          className="btn btn-sm"
          aria-label="Previous source"
          disabled={index === 0}
          onClick={() => onIndex(index - 1)}
        >
          ‹
        </button>
        <button
          type="button"
          className="btn btn-sm"
          aria-label="Next source"
          disabled={index === citations.length - 1}
          onClick={() => onIndex(index + 1)}
        >
          ›
        </button>
        <button type="button" className="btn btn-sm btn-quiet" aria-label="Close source" onClick={onClose}>
          ✕
        </button>
      </header>

      <div className="viewer-page">
        {context.isPending && <p className="meta">Opening the source…</p>}
        {context.error && (
          <div className="notice notice-danger" role="alert">
            <span className="grow">
              {context.error instanceof ApiError
                ? context.error.message
                : "This source couldn't be opened."}
            </span>
            <button type="button" className="btn btn-sm" onClick={() => void context.refetch()}>
              Try again
            </button>
          </div>
        )}
        {data?.passages.map((p) => (
          <section key={p.id} className="viewer-passage" ref={p.cited ? cited : undefined}>
            {p.cited ? <mark>{p.text}</mark> : p.text}
          </section>
        ))}
        {citation.is_ocr && (
          <p className="meta">
            This page was scanned, so Burrow read the text from its image. It may contain mistakes.
          </p>
        )}
      </div>

      <footer className="viewer-footer">
        <button type="button" className="btn btn-sm" onClick={onShowInLibrary}>
          Show in Library
        </button>
      </footer>
    </aside>
  );
}
