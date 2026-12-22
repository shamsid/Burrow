import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { FirstRun } from "../components/FirstRun";
import type { CatalogueModel, ModelsInfo } from "../lib/api";
import { LibraryScreen } from "../screens/LibraryScreen";

vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => false, invoke: vi.fn() }));

const chatModel: CatalogueModel = {
  id: "qwen-small",
  name: "Qwen 3.5 4B",
  role: "chat",
  blurb: "A small local chat model",
  format: "gguf",
  size_bytes: 3_000_000_000,
  memory_needed_mb: 4096,
  fit_label: "runs_well",
  context_length: 8192,
  built_in: false,
  status: "available",
  downloaded_bytes: 0,
  error: null,
  in_use: false,
};

function models(over: Partial<ModelsInfo> = {}): ModelsInfo {
  const server = { state: "stopped" as const, error: null, model_id: null, engine: null };
  return {
    memory_mb: 16384,
    free_disk_mb: 100000,
    offline_mode: false,
    chat_model_id: null,
    recommended_chat_model: "qwen-small",
    runtime: { llama_server: true, mlx: false },
    servers: { chat: server, embedding: server, reranker: server },
    models: [chatModel],
    ...over,
  };
}

function renderGuide(over: Partial<Parameters<typeof FirstRun>[0]> = {}) {
  const props: Parameters<typeof FirstRun>[0] = {
    models: models(),
    checking: false,
    checkFailed: false,
    modelReady: false,
    fileCount: 0,
    onRetryCheck: vi.fn(),
    onOpenModels: vi.fn(),
    onOpenLibrary: vi.fn(),
    ...over,
  };
  render(<FirstRun {...props} />);
  return props;
}

describe("first-run setup", () => {
  it("checks the computer before offering a model", () => {
    renderGuide({ models: undefined, checking: true });
    expect(screen.getByText("Get your first cited answer.")).toBeTruthy();
    expect(screen.getByText("Checking memory and disk space…")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Choose a model" })).toBeNull();
    expect(screen.getByRole("button", { name: "Add documents" })).toBeTruthy();
  });

  it("offers a working retry when the computer check fails", () => {
    const props = renderGuide({ models: undefined, checkFailed: true });
    expect(screen.getByText("Burrow couldn’t check this computer.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(props.onRetryCheck).toHaveBeenCalledOnce();
  });

  it("leads with the recommended model and lets documents import in parallel", () => {
    const props = renderGuide();
    expect(screen.getByText("16 GB memory · 98 GB free")).toBeTruthy();
    expect(screen.getByText(/Qwen 3.5 4B is recommended · 3 GB download/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Choose a model" }));
    fireEvent.click(screen.getByRole("button", { name: "Add documents" }));
    expect(props.onOpenModels).toHaveBeenCalledOnce();
    expect(props.onOpenLibrary).toHaveBeenCalledOnce();
  });

  it("moves to documents when the model is ready", () => {
    renderGuide({
      modelReady: true,
      models: models({
        chat_model_id: "qwen-small",
        models: [{ ...chatModel, status: "ready", in_use: true }],
      }),
    });
    expect(screen.getByText("Chat model ready")).toBeTruthy();
    expect(screen.getByText("Qwen 3.5 4B runs on this computer.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Choose a model" })).toBeNull();
    expect(screen.getByRole("button", { name: "Add documents" }).className).toContain("btn-primary");
  });

  it("keeps the model step active after documents are added", () => {
    renderGuide({ fileCount: 2 });
    expect(screen.getByText("Documents added")).toBeTruthy();
    expect(screen.getByText("2 files in your library.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Add documents" })).toBeNull();
    expect(screen.getByRole("button", { name: "Choose a model" })).toBeTruthy();
  });
});

describe("first-use library", () => {
  it("puts working file and folder actions inside the empty state", async () => {
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input).replace("http://127.0.0.1:8765", "");
      const body = url.startsWith("/v1/files")
        ? { files: [], total: 0 }
        : { paused: false, active: false, total: 0, done: 0, failed: 0, current: null, waiting_for: null, waiting_files: 0 };
      return new Response(JSON.stringify(body), { headers: { "Content-Type": "application/json" } });
    }) as typeof fetch;
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <LibraryScreen collections={[]} loading={false} />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Add your first documents")).toBeTruthy();
    const addFiles = screen.getByRole("button", { name: "Add files" });
    expect(screen.getByRole("button", { name: "Add folder" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "New collection" })).toBeNull();
    fireEvent.click(addFiles);
    expect(await screen.findByLabelText("File or folder paths, one per line")).toBeTruthy();
  });
});
