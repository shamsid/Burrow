import { createContext, useContext, useId, useMemo, useState } from "react";
import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { answerShape, bodyRowCount, rehypeNumericColumns, tableToTsv } from "../lib/answerShape";
import type { Citation } from "../lib/api";
import { citeLinks, sourceLine } from "../lib/chat";
import { Icon } from "./Icons";

interface AnswerProps {
  content: string;
  citations: Citation[];
  /** The source open in the viewer, to ring its markers. */
  openPassageId: string | null;
  onOpenSource: (citation: Citation) => void;
}

type CiteState = Omit<AnswerProps, "content">;

// Markdown components must keep their identity between renders, or every
// marker button would be replaced (and lose focus) when the viewer opens.
const CiteContext = createContext<CiteState>({
  citations: [],
  openPassageId: null,
  onOpenSource: () => {},
});

function Link({ href, children }: { href?: string; children?: React.ReactNode }) {
  const { citations, openPassageId, onOpenSource } = useContext(CiteContext);
  const match = href?.match(/^#cite-(\d+)$/);
  const citation = match ? citations.find((c) => c.number === Number(match[1])) : undefined;
  if (citation) {
    return (
      <button
        type="button"
        className="cite"
        aria-label={`Source ${citation.number}: ${citation.file_name}`}
        aria-pressed={citation.passage_id === openPassageId}
        onClick={() => onOpenSource(citation)}
      >
        {citation.number}
      </button>
    );
  }
  if (match) return <span className="cite cite-pending">{match[1]}</span>;
  // Links in an answer aren't followed: Burrow works offline.
  return (
    <span className="answer-link" title={href}>
      {children}
    </span>
  );
}

type TableNode = Parameters<typeof tableToTsv>[0];

/** A table in its own scrolling card, with its row count and a copy button. */
function AnswerTable({ node, children }: { node?: unknown; children?: React.ReactNode }) {
  const [copied, setCopied] = useState(false);
  const table = node as TableNode | undefined;
  const count = table ? bodyRowCount(table) : 0;
  const copy = async () => {
    if (!table) return;
    try {
      await navigator.clipboard.writeText(tableToTsv(table));
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="answer-table">
      <div className="answer-table-scroll">
        <table>{children}</table>
      </div>
      <div className="answer-table-foot">
        <span className="meta mono">
          {count} {count === 1 ? "row" : "rows"}
        </span>
        <button type="button" className="btn btn-quiet btn-sm" onClick={() => void copy()}>
          {copied ? "Copied" : "Copy table"}
        </button>
      </div>
    </div>
  );
}

const COMPONENTS: Components = {
  a: ({ href, children }) => <Link href={href}>{children}</Link>,
  img: ({ alt }) => <span>{alt}</span>,
  table: ({ node, children }) => <AnswerTable node={node}>{children}</AnswerTable>,
};

const REHYPE = [rehypeNumericColumns];

/** An answer in Markdown, each [n] a button that opens its source (M1-08, M1-16). */
export function Answer({ content, citations, openPassageId, onOpenSource }: AnswerProps) {
  const state = useMemo(
    () => ({ citations, openPassageId, onOpenSource }),
    [citations, openPassageId, onOpenSource],
  );
  const shape = answerShape(content);
  return (
    <CiteContext.Provider value={state}>
      {/* Only facts get a shape-specific class. `answer-table` belongs to the
          table card below; putting it here would box the prose and table together. */}
      <div className={shape === "fact" ? "answer answer-fact" : "answer"} data-shape={shape}>
        <Markdown remarkPlugins={[remarkGfm]} rehypePlugins={REHYPE} skipHtml components={COMPONENTS}>
          {citeLinks(content)}
        </Markdown>
      </div>
    </CiteContext.Provider>
  );
}

interface SourceListProps {
  citations: Citation[];
  openPassageId: string | null;
  onOpenSource: (citation: Citation) => void;
  label?: string;
  /** A line beside the heading, like how many passages the answer drew on. */
  note?: string | null;
}

/** The answer's sources as cards: number, file, page and section. The heading folds them away. */
export function SourceList({
  citations,
  openPassageId,
  onOpenSource,
  label = "Sources",
  note,
}: SourceListProps) {
  const [open, setOpen] = useState(true);
  const listId = useId();
  if (citations.length === 0) return null;
  const ocr = citations.filter((c) => c.is_ocr).length;
  // How the sources were read, as in "4 scanned · 3 text"; otherwise how many the answer drew on.
  const side = ocr > 0 ? `${ocr} scanned · ${citations.length - ocr} text` : note;
  return (
    <section className="sources" aria-label={label}>
      <div className="sources-head">
        <button
          type="button"
          className="sources-toggle"
          aria-expanded={open}
          aria-controls={listId}
          onClick={() => setOpen((o) => !o)}
        >
          <Icon name="article" size={16} />
          <span>
            {label} ({citations.length})
          </span>
          <Icon name={open ? "expandLess" : "expandMore"} size={16} />
        </button>
        {side && <span className="meta">{side}</span>}
      </div>
      <ol id={listId} hidden={!open}>
        {citations.map((c) => (
          <li key={c.number}>
            <button
              type="button"
              className="source-row"
              aria-pressed={c.passage_id === openPassageId}
              onClick={() => onOpenSource(c)}
            >
              <span className="source-number" aria-hidden="true">
                {c.number}
              </span>
              <span className="grow">
                <strong>{c.file_name}</strong>
                <span className="meta">{sourceLine(c)}</span>
              </span>
              {c.is_ocr && <span className="badge badge-warn source-badge">Scanned</span>}
            </button>
          </li>
        ))}
      </ol>
    </section>
  );
}
