import type { FileStatus, FitLabel, ImportCounts } from "./api";

export function gigabytes(bytes: number | null | undefined): string {
  if (!bytes) return "";
  const gb = bytes / 1e9;
  return `${gb >= 10 ? gb.toFixed(0) : gb.toFixed(1).replace(/\.0$/, "")} GB`;
}

/** A file's size the way a file manager shows it: 820 KB, 4.2 MB, 1.1 GB. */
export function fileSize(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "";
  if (bytes < 1000) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1000;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit += 1;
  }
  const shown = value >= 100 || unit === 0 ? value.toFixed(0) : value.toFixed(1).replace(/\.0$/, "");
  return `${shown} ${units[unit]}`;
}

/** "2.4 of 6.6 GB", the design's wording for a partial download. */
export function progressLabel(done: number, total: number): string {
  return `${(done / 1e9).toFixed(1)} of ${gigabytes(total)}`;
}

/** Whole percent; 100 only once every byte is in. */
export function percent(done: number, total: number): number {
  if (total <= 0) return 0;
  if (done >= total) return 100;
  return Math.min(99, Math.round((done * 100) / total));
}

export function memoryLabel(mb: number): string {
  return `${Math.round(mb / 1024)} GB memory`;
}

export function diskLabel(mb: number): string {
  return `${Math.round(mb / 1024)} GB free`;
}

export const FIT: Record<Exclude<FitLabel, null>, { text: string; tone: string; mark: string }> = {
  runs_well: { text: "Runs well", tone: "badge-good", mark: "●" },
  runs_slowly: { text: "Runs slowly", tone: "badge-warn", mark: "◐" },
  too_large: { text: "Too large", tone: "badge-danger", mark: "○" },
};

export const FILE_STATUS: Record<FileStatus, { text: string; tone: string }> = {
  queued: { text: "Queued", tone: "" },
  parsing: { text: "Reading", tone: "" },
  ocr: { text: "Reading scanned pages", tone: "badge-warn" },
  chunking: { text: "Splitting", tone: "" },
  embedding: { text: "Indexing", tone: "" },
  ready: { text: "Ready", tone: "badge-good" },
  failed: { text: "Failed", tone: "badge-danger" },
};

export function addedDate(ms: number, now = new Date()): string {
  const date = new Date(ms);
  const sameDay = date.toDateString() === now.toDateString();
  if (sameDay) return date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  const sameYear = date.getFullYear() === now.getFullYear();
  return date.toLocaleDateString(undefined, {
    day: "numeric",
    month: "short",
    ...(sameYear ? {} : { year: "numeric" }),
  });
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** One line on what happened when files were added. */
export function importSummary(c: ImportCounts): string {
  const parts: string[] = [];
  if (c.queued) parts.push(`Adding ${plural(c.queued, "file", "files")}`);
  if (c.unchanged) parts.push(`${plural(c.unchanged, "file", "files")} already up to date`);
  if (c.already_queued) parts.push(`${plural(c.already_queued, "file", "files")} already in the queue`);
  if (c.unsupported)
    parts.push(`${plural(c.unsupported, "file", "files")} skipped (not PDF, Word, Markdown or TXT)`);
  if (c.missing) parts.push(`${plural(c.missing, "path", "paths")} not found`);
  return parts.length ? parts.join(". ") + "." : "No files found there.";
}

/** "Page 3", "Pages 3 to 4", or null for files without pages. */
export function pageLabel(start: number | null, end: number | null): string | null {
  if (start == null) return null;
  return end != null && end !== start ? `Pages ${start} to ${end}` : `Page ${start}`;
}

/** The start of a passage, cut at a word, for a result list. */
export function excerpt(text: string, max = 280): string {
  const flat = text.replace(/\s+/g, " ").trim();
  if (flat.length <= max) return flat;
  const cut = flat.slice(0, max);
  const space = cut.lastIndexOf(" ");
  return `${(space > max * 0.6 ? cut.slice(0, space) : cut).replace(/[\s.,;:]+$/, "")}…`;
}
