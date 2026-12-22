/**
 * Answers take the shape of what they hold: one fact reads large, records come
 * as a table with figures lined up on the right, steps and points as lists.
 * The model is asked for that shape (engine chat prompt); these helpers draw it.
 */

export type AnswerShape = "fact" | "table" | "list" | "prose";

const CITE = /\[\d{1,3}\]/g;

/** What kind of answer this is, from its Markdown. */
export function answerShape(markdown: string): AnswerShape {
  const text = markdown.trim();
  if (/^\s*\|.*\|\s*$/m.test(text) && /^\s*\|?\s*:?-{3,}/m.test(text)) return "table";
  if (/^\s*(?:[-*+]|\d+[.)])\s+/m.test(text)) return "list";
  const plain = text.replace(CITE, "").trim();
  if (plain && !plain.includes("\n") && !plain.includes("```") && plain.length <= 160) return "fact";
  return "prose";
}

// Amounts, counts and percentages, with an optional currency and sign:
// "$1,204.50", "(45.00)", "-12", "₹ 3,400 CR", "12.5%", "1,200 USD".
const NUMERIC =
  /^\(?[-+\u2212]?\s*(?:[$€£₹¥]|[A-Z]{3}\s)?\s*\d[\d,.\s]*(?:%|\s?(?:CR|DR|Cr|Dr|[A-Z]{3}))?\)?$/;

export function isNumericCell(text: string): boolean {
  const t = text.replace(CITE, "").trim();
  return t.length > 0 && t.length <= 32 && NUMERIC.test(t);
}

/** The parts of an HTML syntax tree these helpers read. */
interface HastNode {
  type: string;
  tagName?: string;
  value?: string;
  properties?: Record<string, unknown>;
  children?: HastNode[];
}

export function nodeText(node: HastNode): string {
  if (node.type === "text") return node.value ?? "";
  return (node.children ?? []).map(nodeText).join("");
}

function elements(node: HastNode, tag: string): HastNode[] {
  return (node.children ?? []).filter((c) => c.type === "element" && c.tagName === tag);
}

function rows(table: HastNode): HastNode[][] {
  const sections = [...elements(table, "thead"), ...elements(table, "tbody")];
  return sections.flatMap((s) => elements(s, "tr")).map((tr) => (tr.children ?? []).filter((c) => c.type === "element"));
}

function addClass(node: HastNode, name: string) {
  const props = (node.properties ??= {});
  const current = props.className;
  const list = Array.isArray(current) ? current : current ? [String(current)] : [];
  props.className = [...list, name];
}

/**
 * A rehype plugin: in each table, mark the columns whose body cells are all
 * figures, so they align right in tabular numerals.
 */
export function rehypeNumericColumns() {
  return (tree: HastNode) => {
    const visit = (node: HastNode) => {
      if (node.type === "element" && node.tagName === "table") {
        const [head = [], ...body] = rows(node);
        const columns = Math.max(head.length, ...body.map((r) => r.length));
        for (let col = 0; col < columns; col++) {
          const cells = body.map((r) => r[col]).filter(Boolean);
          const filled = cells.filter((c) => nodeText(c).trim());
          if (filled.length === 0 || !filled.every((c) => isNumericCell(nodeText(c)))) continue;
          for (const cell of [head[col], ...cells]) if (cell) addClass(cell, "num");
        }
      }
      node.children?.forEach(visit);
    };
    visit(tree);
  };
}

/** A table's rows as tab-separated text, to paste into a spreadsheet. */
export function tableToTsv(table: HastNode): string {
  return rows(table)
    .map((cells) => cells.map((c) => nodeText(c).replace(CITE, "").replace(/\s+/g, " ").trim()).join("\t"))
    .join("\n");
}

/** How many records a table holds, not counting its header. */
export function bodyRowCount(table: HastNode): number {
  return elements(table, "tbody").flatMap((s) => elements(s, "tr")).length;
}

/** "PDF", "DOCX", "MD", from a file name. */
export function fileKind(name: string): string | null {
  const ext = name.split(".").pop();
  return ext && ext !== name ? ext.toUpperCase() : null;
}
