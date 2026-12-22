import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";
import { gigabytes } from "../lib/format";

vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => false, invoke: vi.fn() }));

type Handler = (url: string, init?: RequestInit) => unknown;

function mockEngine(handler: Handler) {
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input).replace("http://127.0.0.1:8765", "");
    const body = handler(url, init);
    return new Response(body === undefined ? null : JSON.stringify(body), {
      status: body === undefined ? 204 : 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
}

function renderApp() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <App />
    </QueryClientProvider>,
  );
}

const SETTINGS = {
  offline_mode: true,
  share_usage_data: false,
  ocr: true,
  new_chat_scope: "all",
  theme: "system",
  chat_model_id: null,
};

describe("App shell", () => {
  beforeEach(() => {
    mockEngine((url) => {
      if (url === "/v1/settings") return { settings: SETTINGS };
      if (url === "/v1/collections") return { collections: [] };
      return {};
    });
  });

  it("shows the sidebar, the offline card and the new-chat state", async () => {
    renderApp();
    expect(await screen.findByRole("navigation", { name: "Main" })).toBeTruthy();
    expect(await screen.findByText("Offline mode on")).toBeTruthy();
    expect(screen.getByText("Get your first cited answer.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Ask" }).hasAttribute("disabled")).toBe(true);
  });

  it("sends the bearer token to the engine", async () => {
    renderApp();
    await screen.findByText("Offline mode on");
    const call = vi.mocked(globalThis.fetch).mock.calls[0];
    expect((call[1]?.headers as Record<string, string>).Authorization).toBe("Bearer dev-token");
  });

  it("shows the empty library", async () => {
    renderApp();
    fireEvent.click(await screen.findByRole("button", { name: "Library" }));
    expect(await screen.findByText("Add your first documents")).toBeTruthy();
  });

  it("applies the theme setting to the root element", async () => {
    renderApp();
    await waitFor(() => expect(document.documentElement.dataset.theme).toBe("system"));
  });
});

describe("format", () => {
  it("rounds download sizes like the design", () => {
    expect(gigabytes(6_600_000_000)).toBe("6.6 GB");
    expect(gigabytes(3_000_000_000)).toBe("3 GB");
    expect(gigabytes(null)).toBe("");
  });
});
