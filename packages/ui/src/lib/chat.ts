import type { ChatScope, ChatSummary, Citation, Collection } from "./api";
import { pageLabel } from "./format";

/**
 * Turn [n] markers into links the Markdown renderer hands to the citation
 * button. Markers inside code stay as written.
 */
export function citeLinks(markdown: string): string {
  return markdown
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/)
    .map((part, i) => (i % 2 ? part : part.replace(/\[(\d{1,3})\](?!\()/g, "[$1](#cite-$1)")))
    .join("");
}

/** "Page 14 · 2.1 Notice period", for a source row. */
export function sourceLine(c: Citation): string {
  const heading = c.heading_path?.split(" > ").pop();
  return [pageLabel(c.page_start, c.page_end), heading].filter(Boolean).join(" · ");
}

/** "Answered from 3 passages in 2 files". */
export function fromLine(passages: number, files: number): string {
  const p = `${passages} ${passages === 1 ? "passage" : "passages"}`;
  const f = `${files} ${files === 1 ? "file" : "files"}`;
  return `Answered from ${p} in ${f}`;
}

export function scopeLabel(scope: ChatScope, collections: Collection[]): string {
  if (scope.type === "collection")
    return collections.find((c) => c.id === scope.id)?.name ?? "A removed collection";
  if (scope.type === "files")
    return scope.ids.length === 1 ? "1 picked file" : `${scope.ids.length} picked files`;
  return "All files";
}

export function sameScope(a: ChatScope, b: ChatScope): boolean {
  return JSON.stringify(a) === JSON.stringify(b);
}

/** The sidebar's groups, newest first: Today, then Earlier. */
export function groupChats(
  chats: ChatSummary[],
  now = new Date(),
): { label: string; chats: ChatSummary[] }[] {
  const today = chats.filter((c) => new Date(c.updated_at).toDateString() === now.toDateString());
  const earlier = chats.filter((c) => !today.includes(c));
  return [
    { label: "Today", chats: today },
    { label: "Earlier", chats: earlier },
  ].filter((g) => g.chats.length > 0);
}

export function chatTitle(chat: Pick<ChatSummary, "title">): string {
  return chat.title || "New chat";
}
