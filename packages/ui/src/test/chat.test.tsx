import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";
import { Sidebar } from "../components/Sidebar";
import {
    readEvents,
    type CatalogueModel,
    type Chat,
    type ChatEvent,
    type ChatMessage,
    type Citation,
    type ModelsInfo,
} from "../lib/api";
import { citeLinks, groupChats, sourceLine } from "../lib/chat";
import { ChatScreen } from "../screens/ChatScreen";

vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => false, invoke: vi.fn() }));

const citation: Citation = {
  number: 1,
  passage_id: "p1",
  file_id: "f1",
  file_name: "lease.pdf",
  heading_path: "Lease agreement > 2.1 Notice period",
  page_start: 3,
  page_end: 3,
  is_ocr: false,
  score: 0.9,
  excerpt: "Either party may end this lease with sixty days written notice.",
};

function message(over: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id: "m2",
    role: "assistant",
    content: "Either party gives **sixty days** notice [1].",
    not_found: false,
    passages_dropped: 0,
    model_id: "qwen",
    created_at: Date.now(),
    citations: [citation],
    ...over,
  };
}

function chat(messages: ChatMessage[], over: Partial<Chat> = {}): Chat {
  return {
    id: "c1",
    title: messages.length ? "How much notice?" : null,
    scope: { type: "all" },
    whole_document: false,
    message_count: messages.length,
    created_at: Date.now(),
    updated_at: Date.now(),
    messages,
    answering: false,
    ...over,
  };
}

const question: ChatMessage = { ...message({ id: "m1", role: "user", content: "How much notice?" }) };

function sse(events: ChatEvent[]): string {
  return events
    .map(({ type, ...data }) => `event: ${type}\ndata: ${JSON.stringify(data)}\n\n`)
    .join("");
}

function chatModel(id: string, name: string, over: Partial<CatalogueModel> = {}): CatalogueModel {
  return {
    id,
    name,
    role: "chat",
    blurb: "",
    format: "gguf",
    size_bytes: 1,
    memory_needed_mb: null,
    fit_label: "runs_well",
    context_length: 8192,
    built_in: false,
    status: "ready",
    downloaded_bytes: 1,
    error: null,
    in_use: false,
    ...over,
  };
}

function modelsInfo(chatModelId: string | null): ModelsInfo {
  const server = { state: "stopped" as const, error: null, model_id: null, engine: null };
  return {
    memory_mb: 16384,
    free_disk_mb: 100000,
    offline_mode: true,
    chat_model_id: chatModelId,
    recommended_chat_model: null,
    runtime: { llama_server: true, mlx: false },
    servers: { chat: server, embedding: server, reranker: server },
    models: [
      chatModel("qwen", "Qwen 3.5 9B"),
      chatModel("qwen-small", "Qwen 3.5 4B"),
      chatModel("huge", "Huge 70B", { fit_label: "too_large" }),
      chatModel("later", "Not downloaded", { status: "available" }),
    ],
  };
}

interface Routes {
  answer: ChatEvent[];
  saved: Chat;
  calls: { method: string; path: string; body: unknown }[];
}

function mockEngine(routes: Omit<Routes, "calls">, firstChatModel: string | null = "qwen"): Routes {
  const state: Routes = { ...routes, calls: [] };
  let asked = false;
  let chatModelId = firstChatModel;
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input)).pathname;
    const method = init?.method ?? "GET";
    state.calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : null });
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
    if (method === "POST" && path === "/v1/chats") return json(chat([]), 201);
    if (path === "/v1/models") return json(modelsInfo(chatModelId));
    if (method === "POST" && path === "/v1/models/servers/chat/restart") return json({ servers: {} }, 202);
    if (method === "POST" && path.endsWith("/use")) {
      const id = path.split("/")[3];
      const confirmed = init?.body ? JSON.parse(String(init.body)).confirm_too_large : false;
      if (id === "huge" && !confirmed)
        return json(
          { detail: { code: "too_large", message: "Huge 70B needs more memory than this computer has." } },
          409,
        );
      chatModelId = id;
      return json({ chat_model_id: id });
    }
    if (method === "POST" && path.endsWith("/messages")) {
      asked = true;
      return new Response(sse(state.answer), { headers: { "Content-Type": "text/event-stream" } });
    }
    if (method === "PATCH") return json({ ...chat([]), ...(init?.body ? JSON.parse(String(init.body)) : {}) });
    if (path === "/v1/chats/c1") return json(asked ? state.saved : chat([]));
    if (path === "/v1/chats") return json({ chats: [] });
    if (path === "/v1/passages/p1/context")
      return json({
        passage_id: "p1",
        file: { id: "f1", name: "lease.pdf", path: "/docs/lease.pdf", page_count: 12, mime_type: null },
        page_start: 3,
        page_end: 3,
        passages: [
          { id: "p0", text: "2. Termination", kind: "text", heading_path: null, page_start: 3, page_end: 3, is_ocr: false, cited: false },
          { id: "p1", text: "Either party may end this lease with sixty days written notice.", kind: "text", heading_path: null, page_start: 3, page_end: 3, is_ocr: false, cited: true },
        ],
      });
    return json({ detail: "not found" }, 404);
  }) as typeof fetch;
  return state;
}

function Harness({ hasChatModel = true }: { hasChatModel?: boolean }) {
  const [chatId, setChatId] = useState<string | null>(null);
  return (
    <ChatScreen
      chatId={chatId}
      onChatId={setChatId}
      collections={[{ id: "k1", name: "Leases", description: null, file_count: 2, created_at: 0, updated_at: 0 }]}
      fileCount={4}
      hasChatModel={hasChatModel}
      onOpenModels={vi.fn()}
      onOpenLibrary={vi.fn()}
    />
  );
}

function renderChat(hasChatModel = true) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <Harness hasChatModel={hasChatModel} />
    </QueryClientProvider>,
  );
}

function askQuestion(text: string) {
  fireEvent.change(screen.getByLabelText("Your question"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Ask" }));
}

const sources = (over = {}): ChatEvent => ({
  type: "sources",
  mode: "search",
  passages: 3,
  files: 2,
  passages_dropped: 0,
  notes: [],
  too_long_files: [],
  ...over,
});

describe("chat helpers", () => {
  it("turns markers into citation links, but not inside code", () => {
    expect(citeLinks("Due [1][2]. See `a[1]` and [x](y).")).toBe(
      "Due [1](#cite-1)[2](#cite-2). See `a[1]` and [x](y).",
    );
    expect(citeLinks("```\nlist[0] [1]\n```\nafter [3]")).toBe("```\nlist[0] [1]\n```\nafter [3](#cite-3)");
  });

  it("labels sources and groups chats by day", () => {
    expect(sourceLine(citation)).toBe("Page 3 · 2.1 Notice period");
    const now = new Date(2026, 11, 18, 12);
    const groups = groupChats(
      [
        { ...chat([]), id: "a", updated_at: now.getTime() - 1000 },
        { ...chat([]), id: "b", updated_at: now.getTime() - 3 * 86_400_000 },
      ],
      now,
    );
    expect(groups.map((g) => [g.label, g.chats.map((c) => c.id)])).toEqual([
      ["Today", ["a"]],
      ["Earlier", ["b"]],
    ]);
  });

  it("reads events split across chunks", async () => {
    const text = sse([{ type: "token", text: "Hello" }, { type: "token", text: " there" }]);
    const bytes = new TextEncoder().encode(text);
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(bytes.slice(0, 7));
        controller.enqueue(bytes.slice(7, 40));
        controller.enqueue(bytes.slice(40));
        controller.close();
      },
    });
    const seen: ChatEvent[] = [];
    await readEvents(body, (e) => seen.push(e));
    expect(seen).toEqual([
      { type: "token", text: "Hello" },
      { type: "token", text: " there" },
    ]);
  });
});

describe("chat screen", () => {
  it("asks, shows the answer with citations, and opens the source on its page", async () => {
    const engine = mockEngine({
      answer: [
        { type: "status", state: "searching" },
        sources(),
        { type: "token", text: "Either party gives " },
        { type: "token", text: "**sixty days** notice [1]." },
        { type: "done", message: message(), chat: chat([question, message()]) },
      ],
      saved: chat([question, message()]),
    });
    renderChat();
    expect(screen.getByText("What would you like to know?")).toBeTruthy();
    expect(screen.getByText("Searching all files · 4 files")).toBeTruthy();
    askQuestion("How much notice?");

    const cite = await screen.findByRole("button", { name: "Source 1: lease.pdf" });
    expect(screen.getByText("sixty days").tagName).toBe("STRONG");
    expect(screen.getByText("· Qwen 3.5 9B")).toBeTruthy();
    expect(screen.getByText("Answered from 3 passages in 2 files")).toBeTruthy();
    expect(screen.getByText("Page 3 · 2.1 Notice period")).toBeTruthy();

    // The sources fold away under their heading, and open again.
    const toggle = screen.getByRole("button", { name: "Sources (1)" });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByText("Page 3 · 2.1 Notice period").closest("ol")?.hidden).toBe(true);
    fireEvent.click(toggle);
    expect(screen.getByText("Page 3 · 2.1 Notice period").closest("ol")?.hidden).toBe(false);
    expect(engine.calls.find((c) => c.path === "/v1/chats")?.body).toEqual({
      scope: { type: "all" },
      whole_document: false,
    });
    expect(engine.calls.find((c) => c.path.endsWith("/messages"))?.body).toEqual({
      content: "How much notice?",
    });

    fireEvent.click(cite);
    const viewer = await screen.findByRole("complementary", { name: "Source" });
    expect(await within(viewer).findByText("Page 3 of 12 · Source 1 of 1")).toBeTruthy();
    const mark = await within(viewer).findByText(/sixty days written notice/);
    expect(mark.tagName).toBe("MARK");
    expect(cite.getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(within(viewer).getByRole("button", { name: "Close source" }));
    expect(screen.queryByRole("complementary", { name: "Source" })).toBeNull();
  });

  it("says when passages were left out or a document was too long", async () => {
    const saved = message({ passages_dropped: 3 });
    mockEngine({
      answer: [
        sources({ passages: 5, passages_dropped: 3, notes: ["whole_document_too_long"], too_long_files: ["Annual report.pdf"] }),
        { type: "token", text: "Answer [1]." },
        {
          type: "done",
          message: { ...saved, notes: ["whole_document_too_long"], too_long_files: ["Annual report.pdf"] },
          chat: chat([question, saved]),
        },
      ],
      saved: chat([question, saved]),
    });
    renderChat();
    askQuestion("Summarise it");
    expect(
      await screen.findByText(
        "3 of 8 passages were left out. They didn't fit the model. Narrow the scope, or pick a model that reads more at once.",
      ),
    ).toBeTruthy();
    expect(
      screen.getByText(
        "Annual report.pdf is too long to send whole. Burrow used the most relevant passages instead.",
      ),
    ).toBeTruthy();
  });

  it("shows not found with possibly related passages", async () => {
    const notFound = message({
      not_found: true,
      content: "I couldn't find this in your documents, so I won't guess.",
    });
    mockEngine({
      answer: [{ type: "done", message: notFound, chat: chat([question, notFound]) }],
      saved: chat([question, notFound], { scope: { type: "collection", id: "k1" } }),
    });
    renderChat();
    askQuestion("What colour is the wallpaper?");
    expect(await screen.findByText("Answer not found")).toBeTruthy();
    expect(screen.getByRole("region", { name: "Possibly related" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Search all files instead" })).toBeTruthy();
  });

  it("explains a chat model that isn't running", async () => {
    mockEngine({
      answer: [
        { type: "status", state: "searching" },
        { type: "status", state: "starting_model" },
        { type: "error", code: "chat_model_not_running", message: "No chat model is downloaded yet." },
      ],
      saved: chat([]),
    });
    renderChat();
    askQuestion("How much notice?");
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("No chat model is downloaded yet.")).toBeTruthy();
    expect(within(alert).getByRole("button", { name: "Open Models" })).toBeTruthy();
    expect(screen.getByText("How much notice?")).toBeTruthy();
  });

  it("can't ask without a chat model", async () => {
    const engine = mockEngine({ answer: [], saved: chat([]) }, null);
    renderChat(false);
    await waitFor(() => expect(engine.calls.some((c) => c.path === "/v1/models")).toBe(true));
    fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "Hi" } });
    expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText(/Download a chat model to start asking/)).toBeTruthy();
  });

  it("can ask once the engine has picked a chat model the settings don't know yet", async () => {
    mockEngine({ answer: [], saved: chat([]) });
    renderChat(false);
    fireEvent.change(screen.getByLabelText("Your question"), { target: { value: "Hi" } });
    await waitFor(() =>
      expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(false),
    );
    expect(screen.queryByText(/Download a chat model to start asking/)).toBeNull();
  });

  it("sends a new chat's scope and whole-document choice", async () => {
    const engine = mockEngine({ answer: [], saved: chat([]) });
    renderChat();
    fireEvent.change(screen.getByRole("combobox", { name: "Scope" }), { target: { value: "c:k1" } });
    fireEvent.click(screen.getByRole("switch", { name: "Whole document" }));
    expect(screen.getByText("Searching Leases")).toBeTruthy();
    askQuestion("Summarise");
    await waitFor(() =>
      expect(engine.calls.find((c) => c.path === "/v1/chats")?.body).toEqual({
        scope: { type: "collection", id: "k1" },
        whole_document: true,
      }),
    );
  });
});

describe("chat layout and model", () => {
  it("keeps the question box below the conversation, not over it", async () => {
    mockEngine({
      answer: [
        { type: "status", state: "searching" },
        sources(),
        { type: "token", text: "Either party gives notice [1]." },
        { type: "done", message: message(), chat: chat([question, message()]) },
      ],
      saved: chat([question, message()]),
    });
    renderChat();
    askQuestion("How much notice?");
    await screen.findByRole("button", { name: "Source 1: lease.pdf" });
    const conversation = screen.getByTestId("conversation");
    expect(within(conversation).getByText("How much notice?")).toBeTruthy();
    expect(conversation.contains(screen.getByLabelText("Your question"))).toBe(false);
  });

  it("shows the chat model and switches it, keeping the conversation", async () => {
    const engine = mockEngine({
      answer: [
        sources(),
        { type: "token", text: "Either party gives notice [1]." },
        { type: "done", message: message(), chat: chat([question, message()]) },
      ],
      saved: chat([question, message()]),
    });
    renderChat();
    const picker = await screen.findByRole("button", { name: "Chat model: Qwen 3.5 9B" });
    fireEvent.click(picker);
    const menu = screen.getByRole("listbox", { name: "Chat models" });
    const names = within(menu).getAllByRole("option").map((o) => o.textContent);
    expect(names).toEqual(["Qwen 3.5 9B", "Qwen 3.5 4B", "Huge 70B", "Get more models…"]);
    expect(within(menu).getByRole("option", { name: "Qwen 3.5 9B" }).getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(menu, { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();

    askQuestion("How much notice?");
    await screen.findByText("Answered from 3 passages in 2 files");

    fireEvent.click(screen.getByRole("button", { name: "Chat model: Qwen 3.5 9B" }));
    fireEvent.click(screen.getByRole("option", { name: "Qwen 3.5 4B" }));
    expect(await screen.findByText("Switched to Qwen 3.5 4B. New answers use this model.")).toBeTruthy();
    expect(engine.calls.some((c) => c.path === "/v1/models/qwen-small/use" && c.method === "POST")).toBe(true);
    expect(engine.calls.some((c) => c.path === "/v1/models/servers/chat/restart")).toBe(true);
    // The earlier question and answer stay, and the chat isn't started again.
    expect(within(screen.getByTestId("conversation")).getByText("How much notice?")).toBeTruthy();
    expect(screen.getByText("· Qwen 3.5 9B")).toBeTruthy();
    expect(screen.getByText("Answered from 3 passages in 2 files")).toBeTruthy();
    expect(engine.calls.filter((c) => c.path === "/v1/chats" && c.method === "POST")).toHaveLength(1);
    expect(await screen.findByRole("button", { name: "Chat model: Qwen 3.5 4B" })).toBeTruthy();
  });

  it("asks before switching to a model that's too large", async () => {
    const engine = mockEngine({ answer: [], saved: chat([]) });
    renderChat();
    fireEvent.click(await screen.findByRole("button", { name: "Chat model: Qwen 3.5 9B" }));
    fireEvent.click(screen.getByRole("option", { name: "Huge 70B" }));
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("Huge 70B needs more memory than this computer has.")).toBeTruthy();
    fireEvent.click(within(alert).getByRole("button", { name: "Use it anyway" }));
    await waitFor(() =>
      expect(
        engine.calls.some(
          (c) => c.path === "/v1/models/huge/use" && (c.body as { confirm_too_large: boolean }).confirm_too_large,
        ),
      ).toBe(true),
    );
  });
});

describe("sidebar chats", () => {
  it("lists chats under Today and opens one", () => {
    const onOpenChat = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Sidebar
          active="chats"
          collections={[]}
          offline
          onNavigate={vi.fn()}
          chats={[{ ...chat([]), id: "c9", title: "Notice periods" }]}
          activeChatId="c9"
          onOpenChat={onOpenChat}
          onNewChat={vi.fn()}
        />
      </QueryClientProvider>,
    );
    expect(screen.getByText("Today")).toBeTruthy();
    const item = screen.getByRole("button", { name: "Notice periods" });
    expect(item.getAttribute("aria-current")).toBe("page");
    fireEvent.click(item);
    expect(onOpenChat).toHaveBeenCalledWith("c9");
  });
});
