import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../App";

vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => false, invoke: vi.fn() }));

const SETTINGS = {
  offline_mode: true,
  share_usage_data: false,
  ocr: true,
  new_chat_scope: "all",
  theme: "system",
  chat_model_id: null,
};

function renderApp() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <App />
    </QueryClientProvider>,
  );
}

describe("narrow app adaptation", () => {
  beforeEach(() => {
    vi.stubGlobal("matchMedia", vi.fn((query: string) => ({
      matches: true,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })));
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input).replace("http://127.0.0.1:8765", "");
      const body = url === "/v1/settings"
        ? { settings: SETTINGS }
        : url === "/v1/collections"
          ? { collections: [] }
          : url === "/v1/chats"
            ? { chats: [] }
            : url === "/v1/models"
              ? { models: [], servers: {}, memory_mb: 16384, free_disk_mb: 100000 }
              : {};
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.removeItem("burrow.chatGrouping");
  });

  it("keeps the closed drawer inert and restores focus after Escape", async () => {
    renderApp();
    const toggle = await screen.findByRole("button", { name: "Open navigation" });
    const nav = document.getElementById("main-navigation") as HTMLElement;
    expect(nav.hasAttribute("inert")).toBe(true);
    expect(nav.getAttribute("aria-hidden")).toBe("true");

    fireEvent.click(toggle);
    const close = await screen.findByRole("button", { name: "Close navigation" });
    await waitFor(() => expect(document.activeElement).toBe(close));
    expect(nav.hasAttribute("inert")).toBe(false);
    expect(nav.getAttribute("aria-modal")).toBe("true");

    fireEvent.keyDown(document, { key: "Escape" });
    await waitFor(() => expect(nav.hasAttribute("inert")).toBe(true));
    expect(document.activeElement).toBe(toggle);
  });

  it("closes the drawer after navigation and focuses the new screen's toggle", async () => {
    renderApp();
    fireEvent.click(await screen.findByRole("button", { name: "Open navigation" }));
    fireEvent.click(await screen.findByRole("button", { name: "Library" }));

    expect(await screen.findByRole("heading", { name: "Library", level: 1 })).toBeTruthy();
    const nav = document.getElementById("main-navigation") as HTMLElement;
    await waitFor(() => expect(nav.hasAttribute("inert")).toBe(true));
    const toggle = screen.getByRole("button", { name: "Open navigation" });
    await waitFor(() => expect(document.activeElement).toBe(toggle));
  });

  it("discloses composer options without changing the desktop contract", async () => {
    renderApp();
    await screen.findByText("Get your first cited answer.");
    const toggle = screen.getByRole("button", { name: "Options" });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(document.querySelector(".composer-full")?.classList.contains("options-open")).toBe(false);

    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(document.querySelector(".composer-full")?.classList.contains("options-open")).toBe(true);
    expect(screen.getByRole("combobox", { name: "Scope" })).toBeTruthy();

    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
  });
});
