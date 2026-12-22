import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { CatalogueModel, ModelsInfo, ServerState } from "../lib/api";
import { percent, progressLabel } from "../lib/format";
import { ModelsScreen } from "../screens/ModelsScreen";

vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => false, invoke: vi.fn() }));

type Call = { url: string; method: string; body: unknown };
type Reply = { status: number; body: unknown } | unknown;

function mockEngine(routes: (url: string, method: string) => Reply) {
  const calls: Call[] = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input).replace("http://127.0.0.1:8765", "");
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
    const reply = routes(url, method) as { status?: number; body?: unknown } | undefined;
    const status = reply && typeof reply === "object" && "status" in reply ? reply.status! : undefined;
    const body = status ? reply!.body : reply;
    return new Response(body === undefined ? null : JSON.stringify(body), {
      status: status ?? (body === undefined ? 204 : 200),
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  return calls;
}

const STOPPED: ServerState = { state: "stopped", error: null, model_id: null, engine: null };

function chatModel(over: Partial<CatalogueModel>): CatalogueModel {
  return {
    id: "qwen3.5-9b",
    name: "Qwen 3.5 9B",
    role: "chat",
    blurb: "Balanced quality and speed for long contracts and reports.",
    format: "gguf",
    size_bytes: 6_600_000_000,
    memory_needed_mb: 8600,
    fit_label: "runs_well",
    context_length: 16384,
    built_in: false,
    status: "available",
    downloaded_bytes: 0,
    error: null,
    in_use: false,
    ...over,
  };
}

const EMBED = chatModel({
  id: "qwen3-embedding-0.6b",
  name: "Qwen3-Embedding-0.6B",
  role: "embedding",
  blurb: "Finds passages by meaning. Runs offline.",
  built_in: true,
  size_bytes: 639_150_592,
  status: "ready",
});

function info(models: CatalogueModel[], over: Partial<ModelsInfo> = {}): ModelsInfo {
  return {
    memory_mb: 16384,
    free_disk_mb: 205 * 1024,
    offline_mode: false,
    chat_model_id: null,
    recommended_chat_model: "qwen3.5-9b",
    runtime: { llama_server: true, mlx: false },
    servers: { embedding: { ...STOPPED, state: "running" }, reranker: STOPPED, chat: STOPPED },
    models,
    ...over,
  };
}

function renderModels(data: () => ModelsInfo, extra?: (url: string, method: string) => Reply) {
  const calls = mockEngine((url, method) => {
    const r = extra?.(url, method);
    if (r !== undefined) return r;
    if (url === "/v1/models" && method === "GET") return data();
    if (url === "/v1/system")
      return {
        hardware: {
          memory_mb: 16384, chip: "Apple M2", free_disk_mb: 205 * 1024,
          os: "Darwin", arch: "arm64", engine: "mlx",
        },
        recommended_chat_model: "qwen3.5-9b",
      };
    return undefined;
  });
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <ModelsScreen />
    </QueryClientProvider>,
  );
  return calls;
}

describe("Models screen", () => {
  it("shows this computer and the recommended model, and starts a download", async () => {
    const calls = renderModels(() => info([chatModel({}), EMBED]), (url, method) =>
      method === "POST" && url.endsWith("/download") ? { queued: ["qwen3.5-9b"] } : undefined,
    );
    expect(await screen.findByText("Apple M2")).toBeTruthy();
    expect(screen.getByText("Engine: MLX")).toBeTruthy();
    const computer = screen.getByRole("group", { name: "This computer" });
    expect(within(computer).getByText("Download one below to start asking")).toBeTruthy();
    expect(await screen.findByText("Recommended")).toBeTruthy();
    expect(screen.getByText("Start with Qwen 3.5 9B")).toBeTruthy();
    expect(screen.getByText("● Runs well".slice(2))).toBeTruthy();
    expect(screen.getByText("Running")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Download recommended model" }));
    await waitFor(() =>
      expect(calls.some((c) => c.url === "/v1/models/qwen3.5-9b/download")).toBe(true),
    );
    const post = calls.find((c) => c.url === "/v1/models/qwen3.5-9b/download")!;
    expect(post.body).toEqual({ confirm_too_large: false });
  });

  it("shows where a download goes and what it sends before the first one (M1-19)", async () => {
    let allowed = false;
    const calls = renderModels(() => info([chatModel({}), EMBED]), (url, method) => {
      if (method === "POST" && url === "/v1/network/consents/model_download") {
        allowed = true;
        return undefined;
      }
      if (method === "POST" && url.endsWith("/download")) {
        return allowed
          ? { queued: ["qwen3.5-9b"] }
          : {
              status: 409,
              body: {
                detail: {
                  code: "notice_needed",
                  message: "Downloading connects to Hugging Face.",
                  purpose: "model_download",
                  destination: "Hugging Face",
                  hosts: ["huggingface.co", "hf.co"],
                  sends: "The name of the model file. Never your files.",
                },
              },
            };
      }
      return undefined;
    });
    fireEvent.click(await screen.findByRole("button", { name: "Download Qwen 3.5 9B" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Download from Hugging Face?")).toBeTruthy();
    expect(within(dialog).getByText(/huggingface\.co and hf\.co/)).toBeTruthy();
    expect(within(dialog).getByText(/Never your files/)).toBeTruthy();
    // Nothing was allowed or downloaded yet.
    expect(calls.filter((c) => c.url.endsWith("/download"))).toHaveLength(1);
    expect(calls.some((c) => c.url.startsWith("/v1/network"))).toBe(false);

    fireEvent.click(within(dialog).getByRole("button", { name: "Allow and download" }));
    await waitFor(() => expect(calls.filter((c) => c.url.endsWith("/download"))).toHaveLength(2));
    const order = calls.map((c) => c.url).filter((u) => u.includes("download") || u.includes("network"));
    expect(order).toEqual([
      "/v1/models/qwen3.5-9b/download",
      "/v1/network/consents/model_download",
      "/v1/models/qwen3.5-9b/download",
    ]);
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("asks nothing and downloads nothing when the notice is cancelled", async () => {
    const calls = renderModels(() => info([chatModel({}), EMBED]), (url, method) =>
      method === "POST" && url.endsWith("/download")
        ? {
            status: 409,
            body: {
              detail: {
                code: "notice_needed",
                message: "Downloading connects to Hugging Face.",
                purpose: "model_download",
                destination: "Hugging Face",
                hosts: ["huggingface.co"],
                sends: "The model's name.",
              },
            },
          }
        : undefined,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Download Qwen 3.5 9B" }));
    const dialog = await screen.findByRole("alertdialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(calls.some((c) => c.url.startsWith("/v1/network"))).toBe(false);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows download progress with a Pause button", async () => {
    const calls = renderModels(() =>
      info([chatModel({ status: "downloading", downloaded_bytes: 3_828_000_000 })]),
    );
    expect(await screen.findByText("Downloading · 58%")).toBeTruthy();
    const bar = screen.getByRole("progressbar", { name: "Qwen 3.5 9B download" });
    expect(bar.getAttribute("aria-valuenow")).toBe("58");
    fireEvent.click(screen.getByRole("button", { name: "Pause Qwen 3.5 9B" }));
    await waitFor(() =>
      expect(calls.some((c) => c.url === "/v1/models/qwen3.5-9b/pause" && c.method === "POST")).toBe(
        true,
      ),
    );
  });

  it("shows a lost connection like the design, with Retry", async () => {
    const calls = renderModels(() =>
      info([
        chatModel({
          status: "waiting",
          downloaded_bytes: 2_400_000_000,
          error: "No internet connection. It continues from here when you're back online.",
        }),
      ]),
    );
    expect(await screen.findByText("Download paused at 2.4 of 6.6 GB")).toBeTruthy();
    expect(screen.getByText(/continues from here when you're back online/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/v1/models/retry")).toBe(true));
  });

  it("asks before downloading a model that's too large", async () => {
    const big = chatModel({ fit_label: "too_large", memory_needed_mb: 20000 });
    const calls = renderModels(() => info([big]), (url, method) =>
      method === "POST" && url.endsWith("/download") ? { queued: [big.id] } : undefined,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Download Qwen 3.5 9B" }));
    expect(screen.getByRole("button", { name: "Download Qwen 3.5 9B" }).textContent).toBe(
      "Try anyway…",
    );
    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getByText(/too large for this computer/)).toBeTruthy();
    expect(within(dialog).getByText(/about 20 GB of memory, and this computer has 16 GB/)).toBeTruthy();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    fireEvent.click(within(dialog).getByRole("button", { name: "Download anyway" }));
    await waitFor(() => {
      const post = calls.find((c) => c.url.endsWith("/download"));
      expect(post?.body).toEqual({ confirm_too_large: true });
    });
  });

  it("offers Use for a ready model and Remove for the one in use", async () => {
    const calls = renderModels(
      () =>
        info(
          [
            chatModel({ status: "ready", in_use: true }),
            chatModel({ id: "qwen3.5-4b", name: "Qwen 3.5 4B", status: "ready", size_bytes: 3e9 }),
          ],
          { chat_model_id: "qwen3.5-9b" },
        ),
      (url, method) =>
        method === "POST" && url.endsWith("/use") ? { chat_model_id: "qwen3.5-4b" } : undefined,
    );
    expect(await screen.findByText("In use")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Use Qwen 3.5 4B" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/v1/models/qwen3.5-4b/use")).toBe(true));
    fireEvent.click(screen.getByRole("button", { name: "Remove Qwen 3.5 9B" }));
    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getByText(/Your chats and documents stay/)).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove model" }));
    await waitFor(() =>
      expect(calls.some((c) => c.url === "/v1/models/qwen3.5-9b" && c.method === "DELETE")).toBe(true),
    );
  });

  it("explains offline mode and turns it off on request", async () => {
    const calls = renderModels(() => info([chatModel({})], { offline_mode: true }), (_url, method) =>
      method === "PUT" ? { key: "offline_mode", value: false } : undefined,
    );
    expect(await screen.findByText("Offline mode is on")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Turn off offline mode" }));
    await waitFor(() => {
      const put = calls.find((c) => c.url === "/v1/settings/offline_mode");
      expect(put?.body).toEqual({ value: false });
    });
  });

  it("shows the engine's reason when a download is refused", async () => {
    renderModels(() => info([chatModel({})]), (_url, method) =>
      method === "POST"
        ? {
            status: 409,
            body: { detail: { code: "offline_mode", message: "Offline mode is on. Turn it off to download models." } },
          }
        : undefined,
    );
    fireEvent.click(await screen.findByRole("button", { name: "Download Qwen 3.5 9B" }));
    expect(await screen.findByText("Offline mode is on. Turn it off to download models.")).toBeTruthy();
  });

  it("shows a crashed model with Restart and a smaller model", async () => {
    const calls = renderModels(
      () =>
        info(
          [
            chatModel({ status: "ready", in_use: true }),
            chatModel({ id: "qwen3.5-4b", name: "Qwen 3.5 4B", status: "ready", size_bytes: 3e9 }),
          ],
          {
            chat_model_id: "qwen3.5-9b",
            servers: {
              embedding: STOPPED,
              reranker: STOPPED,
              chat: { state: "crashed", error: "x", model_id: "qwen3.5-9b", engine: "llama.cpp" },
            },
          },
        ),
      (_url, method) => (method === "POST" ? { servers: {}, chat_model_id: "qwen3.5-4b" } : undefined),
    );
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Qwen 3.5 9B stopped unexpectedly")).toBeTruthy();
    expect(within(alert).getByText(/Your chats and documents are safe/)).toBeTruthy();
    fireEvent.click(within(alert).getByRole("button", { name: "Restart model" }));
    await waitFor(() =>
      expect(calls.some((c) => c.url === "/v1/models/servers/chat/restart")).toBe(true),
    );
    fireEvent.click(within(alert).getByRole("button", { name: "Use a smaller model" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/v1/models/qwen3.5-4b/use")).toBe(true));
  });

  it("formats partial downloads like the design", () => {
    expect(progressLabel(2_400_000_000, 6_600_000_000)).toBe("2.4 of 6.6 GB");
    expect(percent(3_828_000_000, 6_600_000_000)).toBe(58);
    expect(percent(5, 0)).toBe(0);
  });
});
