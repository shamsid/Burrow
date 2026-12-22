import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { Sidebar } from "../components/Sidebar";
import type { ChatHit, ChatSummary, NetworkInfo, Settings } from "../lib/api";
import { deleteSummary } from "../screens/LibraryScreen";
import { SettingsScreen } from "../screens/SettingsScreen";

vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => false, invoke: vi.fn() }));

type Call = { url: string; method: string };

function mockEngine(routes: (url: string, method: string) => unknown) {
  const calls: Call[] = [];
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input).replace("http://127.0.0.1:8765", "");
    const method = init?.method ?? "GET";
    calls.push({ url, method });
    const body = routes(url, method);
    return new Response(body === undefined ? null : JSON.stringify(body), {
      status: body === undefined ? 204 : 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  return calls;
}

function withQueries(ui: ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>);
}

const now = Date.now();
const summary = (id: string, title: string): ChatSummary => ({
  id,
  title,
  scope: { type: "all" },
  whole_document: false,
  message_count: 2,
  created_at: now,
  updated_at: now,
});

const HIT: ChatHit = {
  ...summary("c2", "Deposit refund"),
  match: {
    message_id: "m4",
    role: "assistant",
    hits: 1,
    snippet: [
      { text: "…the landlord returns the ", match: false },
      { text: "deposit", match: true },
      { text: " within 30 days [1]", match: false },
    ],
  },
};

function renderSidebar(onOpenChat = vi.fn()) {
  withQueries(
    <Sidebar
      active="chats"
      collections={[]}
      offline
      onNavigate={vi.fn()}
      chats={[summary("c1", "Notice periods"), summary("c2", "Deposit refund")]}
      activeChatId={null}
      onOpenChat={onOpenChat}
      onNewChat={vi.fn()}
    />,
  );
  return onOpenChat;
}

describe("chat history search (M1-17)", () => {
  it("finds chats by their words and opens one", async () => {
    const calls = mockEngine((url) =>
      url.startsWith("/v1/chats?q=") ? { chats: url.endsWith("deposit") ? [HIT] : [] } : undefined,
    );
    const onOpenChat = renderSidebar();
    fireEvent.change(screen.getByRole("searchbox", { name: "Search chats" }), {
      target: { value: "deposit" },
    });
    const hit = await screen.findByRole("button", { name: /Deposit refund/ });
    expect(within(hit).getByText("deposit").tagName).toBe("MARK");
    expect(screen.queryByText("Notice periods")).toBeNull(); // the list gives way to results
    expect(calls.map((c) => c.url)).toEqual(["/v1/chats?q=deposit"]); // typed once, searched once
    fireEvent.click(hit);
    expect(onOpenChat).toHaveBeenCalledWith("c2");
  });

  it("says when nothing matches, and Escape brings the list back", async () => {
    mockEngine((url) => (url.startsWith("/v1/chats?q=") ? { chats: [] } : undefined));
    renderSidebar();
    const box = screen.getByRole("searchbox", { name: "Search chats" });
    fireEvent.change(box, { target: { value: "zebra" } });
    expect(await screen.findByText("No chats match your search.")).toBeTruthy();
    fireEvent.keyDown(box, { key: "Escape" });
    expect(screen.getByText("Notice periods")).toBeTruthy();
  });

  it("offers a working retry when search fails", async () => {
    let attempts = 0;
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input).replace("http://127.0.0.1:8765", "");
      if (url.startsWith("/v1/chats?q=")) {
        attempts += 1;
        if (attempts === 1) return new Response(null, { status: 500 });
        return new Response(JSON.stringify({ chats: [HIT] }), {
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(null, { status: 204 });
    }) as typeof fetch;
    renderSidebar();
    fireEvent.change(screen.getByRole("searchbox", { name: "Search chats" }), {
      target: { value: "deposit" },
    });
    expect(await screen.findByText("Search didn’t work.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("button", { name: /Deposit refund/ })).toBeTruthy();
    expect(attempts).toBe(2);
  });
});

const SETTINGS: Settings = {
  offline_mode: false,
  share_usage_data: false,
  ocr: true,
  new_chat_scope: "all",
  theme: "system",
  chat_model_id: null,
};

function network(allowed: boolean): NetworkInfo {
  return {
    offline_mode: false,
    purposes: [
      {
        id: "model_download",
        label: "Model downloads",
        destination: "Hugging Face",
        hosts: ["huggingface.co", "hf.co"],
        sends: "The name of the model file. Never your files.",
        allowed_since: allowed ? now : null,
      },
    ],
    recent: allowed
      ? [{ purpose: "model_download", host: "huggingface.co", allowed: true, at: now }]
      : [],
  };
}

describe("what can leave this computer (M1-19)", () => {
  it("lists where Burrow connects, what it sends, and lets you stop allowing it", async () => {
    let allowed = true;
    const calls = mockEngine((url, method) => {
      if (url === "/v1/network") return network(allowed);
      if (url === "/v1/network/consents/model_download" && method === "DELETE") {
        allowed = false;
        return undefined;
      }
      return undefined;
    });
    withQueries(<SettingsScreen settings={SETTINGS} version="0.1.0" />);
    const list = await screen.findByRole("list", { name: "Where Burrow can connect" });
    expect(within(list).getByText(/Model downloads: Hugging Face/)).toBeTruthy();
    expect(within(list).getByText(/Never your files/)).toBeTruthy();
    expect(within(list).getByText(/^Allowed on /)).toBeTruthy();
    expect(screen.getByText("huggingface.co")).toBeTruthy(); // recent connections

    fireEvent.click(within(list).getByRole("button", { name: "Stop allowing" }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "DELETE" && c.url.endsWith("/model_download"))).toBe(
        true,
      ),
    );
    expect(await screen.findByText("Burrow shows the notice first.")).toBeTruthy();
  });

  it("says downloads are blocked while offline mode is on", async () => {
    mockEngine((url) => (url === "/v1/network" ? { ...network(false), offline_mode: true } : undefined));
    withQueries(<SettingsScreen settings={{ ...SETTINGS, offline_mode: true }} version="0.1.0" />);
    expect(await screen.findByText("Blocked while offline mode is on.")).toBeTruthy();
    expect(screen.getByText("Nothing has tried to leave this computer.")).toBeTruthy();
  });

  it("does not mistake a failed connection-settings load for an empty list", async () => {
    let attempts = 0;
    globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input).replace("http://127.0.0.1:8765", "");
      if (url === "/v1/network") {
        attempts += 1;
        if (attempts === 1) return new Response(null, { status: 500 });
        return new Response(JSON.stringify(network(true)), {
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(null, { status: 204 });
    }) as typeof fetch;
    withQueries(<SettingsScreen settings={SETTINGS} version="0.1.0" />);
    expect(await screen.findByText("Burrow couldn’t load connection settings.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("list", { name: "Where Burrow can connect" })).toBeTruthy();
    expect(attempts).toBe(2);
  });
});

describe("deleting a collection (M1-20)", () => {
  it("says how many files and chats go", () => {
    expect(deleteSummary(3)).toBe("This removes its 3 files and the chats that used them from Burrow.");
    expect(deleteSummary(3, { files: 2, files_kept: 1, chats: 4 })).toBe(
      "This removes 2 files with their searchable text and previews and 4 chats that searched or quoted them from Burrow. 1 file stays because another collection holds it.",
    );
    expect(deleteSummary(1, { files: 1, files_kept: 0, chats: 0 })).toBe(
      "This removes 1 file with its searchable text and previews and no chats from Burrow.",
    );
  });
});
