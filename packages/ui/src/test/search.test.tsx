import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SearchPanel } from "../components/SearchPanel";
import type { SearchHit, SearchResult } from "../lib/api";
import { excerpt, pageLabel } from "../lib/format";

vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => false, invoke: vi.fn() }));

function hit(over: Partial<SearchHit> = {}): SearchHit {
  return {
    passage_id: "p1",
    file_id: "f1",
    file_name: "lease.pdf",
    text: "Either party may end this lease with sixty days written notice.",
    heading_path: "Lease agreement > 2. Termination",
    kind: "text",
    page_start: 3,
    page_end: 3,
    is_ocr: false,
    score: 0.91,
    fused_score: 0.03,
    matched_by: ["keyword", "meaning"],
    ...over,
  };
}

function result(over: Partial<SearchResult> = {}): SearchResult {
  return {
    query: "notice",
    scope: "all",
    mode: "hybrid",
    reranked: true,
    found: true,
    results: [hit()],
    related: [],
    notes: [],
    took_ms: 40,
    ...over,
  };
}

function mockSearch(body: SearchResult | { status: number; detail: string }) {
  const calls: unknown[] = [];
  globalThis.fetch = vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
    calls.push(JSON.parse(String(init?.body)));
    if ("status" in body) {
      return new Response(JSON.stringify({ detail: body.detail }), { status: body.status });
    }
    return new Response(JSON.stringify(body), { status: 200 });
  }) as typeof fetch;
  return calls;
}

function renderPanel(collectionId: string | null = null, target = "your library") {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <SearchPanel collectionId={collectionId} target={target} />
    </QueryClientProvider>,
  );
}

async function searchFor(words: string) {
  fireEvent.change(screen.getByLabelText("Words or a question"), { target: { value: words } });
  fireEvent.click(screen.getByRole("button", { name: "Search" }));
}

describe("search panel", () => {
  it("shows each passage with its file, page and heading", async () => {
    const calls = mockSearch(result());
    renderPanel("c1", "Leases");
    expect(screen.getByText("Search Leases")).toBeTruthy();
    await searchFor("  notice period ");
    expect(await screen.findByText("lease.pdf")).toBeTruthy();
    expect(screen.getByText("Page 3")).toBeTruthy();
    expect(screen.getByText("Lease agreement > 2. Termination")).toBeTruthy();
    expect(screen.getByText("1 passage")).toBeTruthy();
    expect(calls[0]).toEqual({ query: "notice period", collection_id: "c1", file_ids: [] });
  });

  it("says plainly when nothing answers, and offers what comes closest", async () => {
    const nearest = hit({ file_name: "notes.txt", page_start: null, page_end: null });
    mockSearch(result({ found: false, results: [], related: [nearest] }));
    renderPanel(null, "Leases");
    await searchFor("kitchen wallpaper");
    expect(await screen.findByText(/Nothing in Leases answers this/)).toBeTruthy();
    expect(screen.getByText("notes.txt")).toBeTruthy();
    expect(screen.queryByText(/^Page/)).toBeNull();
  });

  it("explains when a search model isn't running", async () => {
    mockSearch(
      result({
        mode: "keyword",
        reranked: false,
        notes: ["search_model_not_running", "reranker_not_running"],
      }),
    );
    renderPanel();
    await searchFor("INV-2024-0042");
    expect(await screen.findByText(/matched words only/)).toBeTruthy();
    expect(screen.getByText(/results are in search order/)).toBeTruthy();
  });

  it("marks scanned passages and shows engine errors", async () => {
    mockSearch(result({ results: [hit({ is_ocr: true, page_start: 2, page_end: 4 })] }));
    renderPanel();
    await searchFor("deposit");
    expect(await screen.findByText("Scanned")).toBeTruthy();
    expect(screen.getByText("Pages 2 to 4")).toBeTruthy();

    mockSearch({ status: 404, detail: "No such collection" });
    await searchFor("deposit again");
    await waitFor(() => expect(screen.getByRole("alert").textContent).toBe("No such collection"));
  });

  it("doesn't search for blank words", () => {
    const calls = mockSearch(result());
    renderPanel();
    fireEvent.change(screen.getByLabelText("Words or a question"), { target: { value: "   " } });
    expect((screen.getByRole("button", { name: "Search" }) as HTMLButtonElement).disabled).toBe(true);
    expect(calls).toHaveLength(0);
  });
});

describe("search formatting", () => {
  it("labels pages", () => {
    expect(pageLabel(null, null)).toBeNull();
    expect(pageLabel(4, 4)).toBe("Page 4");
    expect(pageLabel(4, null)).toBe("Page 4");
    expect(pageLabel(4, 6)).toBe("Pages 4 to 6");
  });

  it("cuts long passages at a word", () => {
    expect(excerpt("short   text\n here")).toBe("short text here");
    const long = "word ".repeat(100);
    const cut = excerpt(long, 50);
    expect(cut.endsWith("word…")).toBe(true);
    expect(cut.length).toBeLessThanOrEqual(51);
  });
});
