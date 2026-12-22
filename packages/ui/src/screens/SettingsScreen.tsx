import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, type NetworkInfo, type Settings } from "../lib/api";
import { Modal } from "../components/Modal";
import { NavigationToggle, type ScreenNavigationProps } from "../components/NavigationToggle";
import { Switch } from "../components/Switch";
import { addedDate } from "../lib/format";
import type { Updater } from "../lib/updates";

type SettingChange = { key: keyof Settings; value: Settings[keyof Settings] };

const THEMES: { value: Settings["theme"]; label: string }[] = [
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
  { value: "system", label: "Match system" },
];

const SCOPES: { value: Settings["new_chat_scope"]; label: string }[] = [
  { value: "all", label: "All files" },
  { value: "last_collection", label: "Last used collection" },
];

export function SettingsScreen({
  settings,
  version,
  updater,
  navigationOpen,
  onOpenNavigation,
}: {
  settings: Settings;
  version: string;
  updater?: Updater;
} & ScreenNavigationProps) {
  const qc = useQueryClient();
  const [problem, setProblem] = useState<string | null>(null);
  const [confirmOffline, setConfirmOffline] = useState(false);
  const save = useMutation({
    mutationFn: (v: SettingChange) => api.putSetting(v.key, v.value),
    onMutate: async ({ key, value }) => {
      setProblem(null);
      await qc.cancelQueries({ queryKey: ["settings"] });
      const previous = qc.getQueryData<{ settings: Settings }>(["settings"]);
      qc.setQueryData<{ settings: Settings }>(["settings"], (old) =>
        old ? { settings: { ...old.settings, [key]: value } } : old,
      );
      return { previous };
    },
    onError: (err, _change, context) => {
      // A toggle that couldn't be saved snaps back, and says why.
      if (context?.previous) qc.setQueryData(["settings"], context.previous);
      setProblem(`${err.message || "That setting couldn’t be saved."} Your previous setting is still in place.`);
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ["settings"] }),
  });
  const set = <K extends keyof Settings>(key: K, value: Settings[K]) =>
    save.mutate({ key, value });

  return (
    <main className="main">
      <header className="page-header">
        <NavigationToggle navigationOpen={navigationOpen} onOpenNavigation={onOpenNavigation} />
        <h1>Settings</h1>
      </header>

      <div className="page-body stack" style={{ gap: 24 }}>
        {problem && (
          <div className="notice notice-danger" role="alert">
            <span className="grow">{problem}</span>
            <button type="button" className="btn btn-sm btn-quiet" onClick={() => setProblem(null)}>
              Dismiss
            </button>
          </div>
        )}
        <div className="page-toolbar">
          <div>
            <h2>Privacy and preferences</h2>
            <p>Burrow keeps your files, questions and answers on this computer. These choices decide the rest.</p>
          </div>
        </div>

        <section className="card settings-section" aria-labelledby="privacy">
          <header>
            <h2 id="privacy">Privacy</h2>
            <p>What may leave this computer, and when Burrow asks first.</p>
          </header>
          <div className="setting-row">
            <div className="grow">
              <strong>Offline mode</strong>
              <div className="meta">
                {settings.offline_mode
                  ? "On. Nothing leaves this computer."
                  : "Off. You choose which connections Burrow may make."}
              </div>
            </div>
            <Switch label="Offline mode" checked={settings.offline_mode}
              onChange={(v) => {
                if (v) set("offline_mode", true);
                else setConfirmOffline(true);
              }} />
          </div>
          <div className="setting-row">
            <div className="grow">
              <strong>Share usage data</strong>
              <div className="meta">
                Off unless you turn it on. Never includes file names, text, questions or answers.
              </div>
            </div>
            <Switch label="Share usage data" checked={settings.share_usage_data}
              onChange={(v) => set("share_usage_data", v)} />
          </div>
          <div className="setting-row">
            <div className="grow">
              <WhatCanLeave offline={settings.offline_mode} />
            </div>
          </div>
        </section>

        <section className="card settings-section" aria-labelledby="documents">
          <header>
            <h2 id="documents">Documents and answers</h2>
            <p>How Burrow reads your files and where new chats look.</p>
          </header>
          <div className="setting-row">
            <div className="grow">
              <strong>Read scanned pages (OCR)</strong>
              <div className="meta">Slower to index, but scans and photos become searchable.</div>
            </div>
            <Switch label="Read scanned pages" checked={settings.ocr} onChange={(v) => set("ocr", v)} />
          </div>
          <fieldset className="setting-row" style={{ border: 0, margin: 0 }}>
            <legend className="sr-only">New chats search</legend>
            <div className="grow" aria-hidden="true">
              <strong>New chats search</strong>
              <div className="meta">You can change this in any chat.</div>
            </div>
            <div className="choices">
              {SCOPES.map((s) => (
                <label key={s.value} className="chip">
                  <input type="radio" name="scope" checked={settings.new_chat_scope === s.value}
                    onChange={() => set("new_chat_scope", s.value)} />
                  {s.label}
                </label>
              ))}
            </div>
          </fieldset>
        </section>

        <section className="card settings-section" aria-labelledby="appearance">
          <header>
            <h2 id="appearance">Appearance and app</h2>
            <p>How Burrow looks, and which version you have.</p>
          </header>
          <fieldset className="setting-row" style={{ border: 0, margin: 0 }}>
            <legend className="sr-only">Theme</legend>
            <div className="grow" aria-hidden="true">
              <strong>Theme</strong>
            </div>
            <div className="choices">
              {THEMES.map((t) => (
                <label key={t.value} className="chip">
                  <input type="radio" name="theme" checked={settings.theme === t.value}
                    onChange={() => set("theme", t.value)} />
                  {t.label}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="setting-row">
            <div className="grow">
              <Updates version={version} updater={updater} />
            </div>
          </div>
        </section>
      </div>

      {confirmOffline && (
        <Modal labelledBy="offline-off-title" onClose={() => setConfirmOffline(false)}>
          <h2 id="offline-off-title" className="display headline-md">
            Turn off offline mode?
          </h2>
          <p style={{ margin: 0 }}>
            Burrow still asks before it connects anywhere new, and never sends your files, their
            text, your questions or answers.
          </p>
          <OfflineConsequences />
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={() => setConfirmOffline(false)}>
              Keep offline mode on
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                set("offline_mode", false);
                setConfirmOffline(false);
              }}
            >
              Turn off offline mode
            </button>
          </div>
        </Modal>
      )}
    </main>
  );
}

/** Which previously allowed connections wake up when offline mode turns off (nothing is silent). */
function OfflineConsequences() {
  const network = useQuery({ queryKey: ["network", true], queryFn: api.network });
  const allowed = network.data?.purposes.filter((p) => p.allowed_since) ?? [];
  if (network.isPending) return <p className="meta" style={{ margin: 0 }}>Checking what you’ve allowed…</p>;
  if (network.isError) {
    return (
      <div className="notice notice-danger" role="alert" style={{ margin: 0 }}>
        <span className="grow">Burrow couldn&rsquo;t check which connections you&rsquo;ve allowed.</span>
        <button type="button" className="btn btn-sm" onClick={() => void network.refetch()}>
          Try again
        </button>
      </div>
    );
  }
  if (allowed.length === 0) {
    return (
      <p className="meta" style={{ margin: 0 }}>
        You haven’t allowed any connections yet, so nothing changes right away.
      </p>
    );
  }
  return (
    <div className="notice" style={{ margin: 0 }}>
      <div className="stack" style={{ gap: 4 }}>
        <strong>These connections you allowed become active again:</strong>
        <ul style={{ margin: 0, paddingInlineStart: 20 }}>
          {allowed.map((p) => (
            <li key={p.id}>
              {p.label} — {p.destination} ({p.hosts.join(", ")}). Sends: {p.sends}
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

/** M1-23: the version, whether it's current, and a way to check now. */
function Updates({ version, updater }: { version: string; updater?: Updater }) {
  const state = updater?.state ?? { kind: "unavailable" as const };
  if (!updater || state.kind === "unavailable") {
    return <div className="meta">Burrow {version}</div>;
  }
  const status: Record<string, string> = {
    idle: "",
    checking: "Checking for updates\u2026",
    offline: "Offline mode is on, so Burrow doesn\u2019t check for updates.",
    notice: "Burrow asks before its first update check.",
    current: "Burrow is up to date.",
  };
  let line = status[state.kind] ?? "";
  if (state.kind === "available") line = `Burrow ${state.info.version} is available.`;
  if (state.kind === "installing") line = `Downloading Burrow ${state.info.version}\u2026`;
  if (state.kind === "error") line = `Burrow couldn\u2019t update: ${state.message}`;
  return (
    <div className="row">
      <div className="grow">
        <strong>Burrow {version}</strong>
        <div className="meta" role="status">
          {line}
        </div>
      </div>
      {state.kind === "available" ? (
        <button type="button" className="btn btn-sm btn-primary" onClick={() => void updater.install()}>
          Restart and update
        </button>
      ) : (
        <button
          type="button"
          className="btn btn-sm"
          disabled={state.kind === "checking" || state.kind === "installing"}
          onClick={() => void updater.check(true)}
        >
          Check for updates
        </button>
      )}
    </div>
  );
}

/** M1-19: everywhere Burrow can connect to, what it sends, and what tried lately. */
function WhatCanLeave({ offline }: { offline: boolean }) {
  const qc = useQueryClient();
  const network = useQuery({ queryKey: ["network", offline], queryFn: api.network });
  const stop = useMutation({
    mutationFn: (purpose: string) => api.stopNetwork(purpose),
    onSettled: () => qc.invalidateQueries({ queryKey: ["network"] }),
  });
  const info: NetworkInfo | undefined = network.data;

  return (
    <div className="stack" style={{ gap: 8 }}>
      <div>
        <strong>What can leave this computer</strong>
        <div className="meta">
          Your files, their text, your questions and answers never leave. Burrow shows a notice
          before it first connects anywhere, naming where and what it sends.
        </div>
      </div>
      {network.isError && (
        <div className="notice notice-danger" role="alert">
          <span className="grow">Burrow couldn&rsquo;t load connection settings.</span>
          <button type="button" className="btn btn-sm" onClick={() => void network.refetch()}>
            Try again
          </button>
        </div>
      )}
      {stop.error && (
        <div className="notice notice-danger" role="alert">
          Burrow couldn&rsquo;t stop that connection. Try again.
        </div>
      )}
      {info && (
        <ul className="leave-list" aria-label="Where Burrow can connect">
          {info.purposes.map((p) => (
            <li key={p.id} className="row">
              <div className="grow">
                <div>
                  {p.label}: {p.destination}{" "}
                  <span className="meta">({p.hosts.join(", ")})</span>
                </div>
                <div className="meta">Sends: {p.sends}</div>
                <div className="meta">
                  {offline
                    ? "Blocked while offline mode is on."
                    : p.allowed_since
                      ? `Allowed on ${addedDate(p.allowed_since)}.`
                      : "Burrow shows the notice first."}
                </div>
              </div>
              {p.allowed_since && (
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={stop.isPending}
                  onClick={() => stop.mutate(p.id)}
                >
                  Stop allowing
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {info && (
        <details>
          <summary className="meta">Recent connections</summary>
          {info.recent.length === 0 ? (
            <div className="meta">Nothing has tried to leave this computer.</div>
          ) : (
            <ul className="leave-list" aria-label="Recent connections">
              {info.recent.map((r, i) => (
                <li key={`${r.at}-${i}`} className="row meta">
                  <span className="grow">{r.host}</span>
                  <span>{r.allowed ? "Allowed" : "Blocked"}</span>
                  <span>{addedDate(r.at)}</span>
                </li>
              ))}
            </ul>
          )}
        </details>
      )}
    </div>
  );
}
