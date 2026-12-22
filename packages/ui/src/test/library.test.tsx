import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { LibraryScreen } from "../screens/LibraryScreen";
import type { Collection, ImportStatus, LibraryFile } from "../lib/api";
import { importSummary } from "../lib/format";

vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => false, invoke: vi.fn() }));

type Call = { url: string; method: string; body: unknown };

function mockEngine(routes: (url: string, method: string) => unknown) {
  const calls: Call[] = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input).replace("http://127.0.0.1:8765", "");
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
    const body = routes(url, method);
    return new Response(body === undefined ? null : JSON.stringify(body), {
      status: body === undefined ? 204 : 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  return calls;
}

const LEASES: Collection = {
  id: "c1",
  name: "Leases",
  description: null,
  file_count: 2,
  created_at: 0,
  updated_at: 0,
};

const IDLE: ImportStatus = {
  paused: false,
  active: false,
  total: 0,
  done: 0,
  failed: 0,
  current: null,
  waiting_for: null,
  waiting_files: 0,
};

function file(over: Partial<LibraryFile>): LibraryFile {
  return {
    id: "f1",
    path: "/docs/lease.pdf",
    display_name: "lease.pdf",
    mime_type: "application/pdf",
    size_bytes: 1000,
    status: "ready",
    error_step: null,
    error_message: null,
    page_count: 4,
    needs_ocr: false,
    title: null,
    created_at: Date.now(),
    indexed_at: Date.now(),
    collection_ids: ["c1"],
    ...over,
  };
}

function renderLibrary(collections: Collection[] = [LEASES]) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <LibraryScreen collections={collections} loading={false} />
    </QueryClientProvider>,
  );
}

describe("Library import", () => {
  it("shows progress for the batch and pauses it", async () => {
    let status: ImportStatus = {
      ...IDLE,
      active: true,
      total: 5,
      done: 2,
      current: { file_id: "f3", name: "scan.pdf", status: "ocr" },
    };
    const calls = mockEngine((url, method) => {
      if (url === "/v1/imports" && method === "GET") return status;
      if (url === "/v1/imports/pause") {
        status = { ...status, paused: true };
        return status;
      }
      if (url.startsWith("/v1/files")) return { files: [file({})], total: 1 };
      return {};
    });
    renderLibrary();

    const card = await screen.findByRole("region", { name: "Import progress" });
    expect(within(card).getByText("Indexing 2 of 5 files")).toBeTruthy();
    expect(within(card).getByText("Reading scanned pages: scan.pdf")).toBeTruthy();
    expect(within(card).getByRole("progressbar").getAttribute("aria-valuenow")).toBe("40");

    fireEvent.click(within(card).getByRole("button", { name: "Pause" }));
    expect(await within(card).findByRole("button", { name: "Resume" })).toBeTruthy();
    expect(calls.some((c) => c.url === "/v1/imports/pause" && c.method === "POST")).toBe(true);
  });

  it("says when files wait for the search model", async () => {
    mockEngine((url) => {
      if (url === "/v1/imports")
        return { ...IDLE, active: true, total: 3, waiting_for: "embedding_model", waiting_files: 3 };
      if (url.startsWith("/v1/files")) return { files: [], total: 3 };
      return {};
    });
    renderLibrary();
    expect(await screen.findByText(/3 files are read and waiting for the search model/)).toBeTruthy();
  });

  it("lists files with their status and retries a failed one", async () => {
    const calls = mockEngine((url) => {
      if (url === "/v1/imports") return IDLE;
      if (url.startsWith("/v1/files?") || url === "/v1/files")
        return {
          files: [
            file({}),
            file({
              id: "f2",
              display_name: "locked.pdf",
              status: "failed",
              error_message: "This PDF is locked with a password",
              page_count: null,
            }),
          ],
          total: 2,
        };
      if (url === "/v1/files/f2/retry") return { file_id: "f2" };
      return {};
    });
    renderLibrary();

    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(within(rows[1]).getByText("lease.pdf")).toBeTruthy();
    expect(within(rows[1]).getByText("Ready")).toBeTruthy();
    expect(within(rows[2]).getByText("Failed")).toBeTruthy();
    expect(within(rows[2]).getByText("This PDF is locked with a password")).toBeTruthy();
    expect(within(rows[1]).getByText("1 KB")).toBeTruthy();

    const summary = screen.getByRole("group", { name: "Library summary" });
    expect(within(summary).getByText("2 in your library · 1 need attention")).toBeTruthy();
    expect(within(summary).getByText("4")).toBeTruthy(); // searchable pages
    expect(within(summary).getByText("2 KB")).toBeTruthy();

    fireEvent.click(within(rows[2]).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/v1/files/f2/retry")).toBe(true));
  });

  it("filters files by collection", async () => {
    const calls = mockEngine((url) => {
      if (url === "/v1/imports") return IDLE;
      if (url.startsWith("/v1/files")) return { files: [file({})], total: 1 };
      return {};
    });
    renderLibrary();
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Leases" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/v1/files?collection_id=c1")).toBe(true));
    expect(screen.getByRole("button", { name: "Leases" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("adds typed paths in a browser, into the collection in view", async () => {
    const calls = mockEngine((url, method) => {
      if (url === "/v1/imports" && method === "POST")
        return { queued: 2, unchanged: 1, already_queued: 0, unsupported: 1, missing: 0 };
      if (url === "/v1/imports") return IDLE;
      if (url.startsWith("/v1/files")) return { files: [file({})], total: 1 };
      return {};
    });
    renderLibrary();
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Leases" }));
    fireEvent.click(screen.getByRole("button", { name: "Add folder" }));

    fireEvent.change(screen.getByLabelText("File or folder paths, one per line"), {
      target: { value: "/docs/leases\n  /docs/notes.md \n" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));

    expect(
      await screen.findByText("Adding 2 files. 1 file already up to date. 1 file skipped (not PDF, Word, Markdown or TXT)."),
    ).toBeTruthy();
    const post = calls.find((c) => c.url === "/v1/imports" && c.method === "POST");
    expect(post?.body).toEqual({ paths: ["/docs/leases", "/docs/notes.md"], collection_id: "c1" });
  });

  it("opens the path field from Browse files and puts the cursor in it", async () => {
    mockEngine((url) => {
      if (url === "/v1/imports") return IDLE;
      if (url.startsWith("/v1/files")) return { files: [file({})], total: 1 };
      return {};
    });
    renderLibrary();
    await screen.findByRole("table");
    fireEvent.click(screen.getByRole("button", { name: "Browse files" }));
    const field = screen.getByLabelText("File or folder paths, one per line");
    await waitFor(() => expect(document.activeElement).toBe(field));
  });

  it("shows the reason when the engine refuses the paths", async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input).replace("http://127.0.0.1:8765", "");
      if (url === "/v1/imports" && init?.method === "POST")
        return new Response(JSON.stringify({ detail: "That collection no longer exists" }), { status: 404 });
      if (url === "/v1/imports") return new Response(JSON.stringify(IDLE));
      return new Response(JSON.stringify({ files: [], total: 0 }));
    }) as typeof fetch;
    renderLibrary([]);
    fireEvent.click(await screen.findByRole("button", { name: "Add files" }));
    fireEvent.change(screen.getByLabelText("File or folder paths, one per line"), {
      target: { value: "/docs" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText("That collection no longer exists")).toBeTruthy();
  });
});

describe("importSummary", () => {
  it("says when nothing was found", () => {
    expect(importSummary({ queued: 0, unchanged: 0, already_queued: 0, unsupported: 0, missing: 0 })).toBe(
      "No files found there.",
    );
    expect(importSummary({ queued: 1, unchanged: 0, already_queued: 0, unsupported: 0, missing: 2 })).toBe(
      "Adding 1 file. 2 paths not found.",
    );
  });
});
