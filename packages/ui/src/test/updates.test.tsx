import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { UpdateBanner } from "../components/UpdateBanner";
import type { NetworkInfo, Settings, UpdatePermission } from "../lib/api";
import { useUpdater } from "../lib/updates";
import { SettingsScreen } from "../screens/SettingsScreen";

const shell = vi.hoisted(() => ({ invoke: vi.fn() }));
vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => true, invoke: shell.invoke }));

const FEED = "https://updates.example.com/stable/latest.json";
const DOWNLOAD = "https://updates.example.com/stable/0.2.0/Burrow.app.tar.gz";
const NOTICE = {
  purpose: "update_check",
  destination: "Burrow's update server",
  hosts: ["updates.example.com"],
  sends: "The Burrow version you have. Never your files.",
};
const UPDATE = { version: "0.2.0", currentVersion: "0.1.0", notes: "Faster search", downloadUrl: DOWNLOAD };

const SETTINGS: Settings = {
  offline_mode: false,
  share_usage_data: false,
  ocr: true,
  new_chat_scope: "all",
  theme: "system",
  chat_model_id: null,
};
const NETWORK: NetworkInfo = { offline_mode: false, purposes: [], recent: [] };

type Call = { url: string; method: string; body?: string };

/** The engine: the gate answers from `gate`, and allowing update checks flips it. */
function mockEngine(gate: (url: string, allowed: boolean) => UpdatePermission) {
  const calls: Call[] = [];
  let allowed = false;
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input).replace(/^http:\/\/127\.0\.0\.1:\d+/, "");
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? init.body : undefined;
    calls.push({ url, method, body });
    let answer: unknown;
    if (url === "/v1/updates/permission") answer = gate(JSON.parse(body ?? "{}").url, allowed);
    else if (url === "/v1/network/consents/update_check") allowed = true;
    else if (url === "/v1/network") answer = NETWORK;
    return new Response(answer === undefined ? null : JSON.stringify(answer), {
      status: answer === undefined ? 204 : 200,
      headers: { "Content-Type": "application/json" },
    });
  }) as typeof fetch;
  return calls;
}

function Harness({ offline = false }: { offline?: boolean }) {
  const updater = useUpdater(offline, true);
  return (
    <>
      <SettingsScreen settings={{ ...SETTINGS, offline_mode: offline }} version="0.1.0" updater={updater} />
      <UpdateBanner updater={updater} />
    </>
  );
}

function renderApp(offline = false) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <Harness offline={offline} />
    </QueryClientProvider>,
  );
}

const shellCalls = () => shell.invoke.mock.calls.map((c) => c[0]);

beforeEach(() => {
  shell.invoke.mockReset();
  shell.invoke.mockImplementation(async (cmd: string) => {
    if (cmd === "engine_info") return { port: 4000, token: "t" };
    if (cmd === "update_feed") return FEED;
    if (cmd === "update_check") return UPDATE;
    return undefined;
  });
});

const gated = (_url: string, allowed: boolean): UpdatePermission =>
  allowed ? { allowed: true } : { allowed: false, reason: "notice_needed", notice: NOTICE };

describe("automatic updates (M1-23)", () => {
  it("shows the notice before the first check, then offers the update and installs on restart", async () => {
    const calls = mockEngine(gated);
    renderApp();

    const notice = await screen.findByRole("complementary", { name: "Check for updates?" });
    expect(within(notice).getByText(/updates\.example\.com/)).toBeTruthy();
    expect(within(notice).getByText(/Never your files/)).toBeTruthy();
    expect(shellCalls()).not.toContain("update_check"); // nothing fetched before Allow

    fireEvent.click(within(notice).getByRole("button", { name: "Allow update checks" }));
    const card = await screen.findByRole("complementary", { name: "Update ready" });
    expect(within(card).getByText("Burrow 0.2.0 is available")).toBeTruthy();
    expect(within(card).getByText("Faster search")).toBeTruthy();
    expect(shellCalls()).not.toContain("update_install"); // asks before restarting

    fireEvent.click(within(card).getByRole("button", { name: "Restart and update" }));
    await waitFor(() => expect(shellCalls()).toContain("update_install"));
    const asked = calls.filter((c) => c.url === "/v1/updates/permission").map((c) => JSON.parse(c.body!).url);
    expect(asked).toEqual([FEED, FEED, DOWNLOAD]); // the download is checked by the gate too
    expect(calls.some((c) => c.url === "/v1/network/consents/update_check" && c.method === "POST")).toBe(true);
  });

  it("checks nothing while offline mode is on", async () => {
    const calls = mockEngine(() => ({ allowed: false, reason: "offline_mode" }));
    renderApp(true);
    await screen.findByText("Burrow 0.1.0");
    expect(calls.some((c) => c.url === "/v1/updates/permission")).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(await screen.findByText(/Offline mode is on, so Burrow doesn.t check/)).toBeTruthy();
    expect(shellCalls()).not.toContain("update_check");
  });

  it("Not now hides the notice until a check from Settings", async () => {
    mockEngine(gated);
    renderApp();
    const notice = await screen.findByRole("complementary", { name: "Check for updates?" });
    fireEvent.click(within(notice).getByRole("button", { name: "Not now" }));
    expect(screen.queryByRole("complementary", { name: "Check for updates?" })).toBeNull();
    expect(shellCalls()).not.toContain("update_check");

    fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(await screen.findByRole("complementary", { name: "Check for updates?" })).toBeTruthy();
  });

  it("won't download from anywhere but the update server", async () => {
    mockEngine((url) =>
      url === FEED ? { allowed: true } : { allowed: false, reason: "host_not_allowed" },
    );
    renderApp();
    const card = await screen.findByRole("complementary", { name: "Update ready" });
    fireEvent.click(within(card).getByRole("button", { name: "Restart and update" }));
    const failure = await screen.findByRole("alert", { name: "Update problem" });
    expect(within(failure).getByText(/didn.t download it/)).toBeTruthy();
    expect(shellCalls()).not.toContain("update_install");
  });

  it("says when Burrow is up to date", async () => {
    mockEngine(() => ({ allowed: true }));
    shell.invoke.mockImplementation(async (cmd: string) =>
      cmd === "update_feed" ? FEED : cmd === "engine_info" ? { port: 4000, token: "t" } : null,
    );
    renderApp();
    expect(await screen.findByText("Burrow is up to date.")).toBeTruthy();
    expect(screen.queryByRole("complementary")).toBeNull();
  });
});
